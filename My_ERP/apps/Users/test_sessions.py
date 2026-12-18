import threading
from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import close_old_connections, connection
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase, TransactionTestCase
from django.urls import reverse
from rest_framework.test import APIClient
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.tokens import AccessToken

from apps.Users.models import UserOnboarding, UserSession
from apps.Users.permissions import BUNDLES, PERMISSION_TARGETS
from apps.Users.session import (
    advance_session_epoch,
    current_session_epoch,
    issue_access_token,
)
from apps.Users.tests import (
    claims,
    exchange,
    firebase_tokens,
    make_officer,
    make_user,
)


def bearer(token):
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")
    return client


def active_account(uid):
    user = make_user()
    user.username = uid
    user.email = f"{uid}@example.com"
    user.is_active = True
    user.save()
    return user


def signed_in(user):
    with firebase_tokens({user.username: claims(user.username, user.email)}):
        return exchange(user.username)


class SessionPolicyTests(TestCase):
    def test_configuration_keeps_short_access_tokens_and_no_refresh_flow(self):
        from django.conf import settings

        self.assertIsNone(getattr(settings, "SIMPLE_JWT", None))
        self.assertEqual(api_settings.ACCESS_TOKEN_LIFETIME, timedelta(minutes=5))
        self.assertFalse(api_settings.ROTATE_REFRESH_TOKENS)
        self.assertFalse(api_settings.BLACKLIST_AFTER_ROTATION)
        self.assertNotIn("rest_framework_simplejwt.token_blacklist", settings.INSTALLED_APPS)
        self.assertEqual(
            settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"],
            ("apps.Users.session.NexaJWTAuthentication",),
        )
        with self.assertRaises(Exception):
            reverse("token_refresh")

    def test_firebase_exchange_returns_the_current_epoch_and_no_refresh_token(self):
        import inspect

        from apps.Users.backends import FirebaseAuthBackend

        self.assertIn("check_revoked=True", inspect.getsource(FirebaseAuthBackend.authenticate))
        user = active_account("uid-epoch")
        response = signed_in(user)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "active")
        self.assertEqual(response.data["email"], user.email)
        self.assertNotIn("refresh", response.data)
        token = AccessToken(response.data["access"])
        self.assertEqual(token["session_epoch"], 0)
        self.assertEqual(int(token["user_id"]), user.pk)
        self.assertEqual(token["exp"] - token["iat"], 300)
        self.assertNotIn("permissions", token.payload)
        self.assertFalse(UserSession.objects.filter(user=user).exists())
        self.assertEqual(bearer(response.data["access"]).get("/api/users/me/").status_code, 200)

    def test_inactive_pending_and_suspended_exchanges_issue_no_access_token(self):
        pending = signed_in(active_account("uid-will-be-replaced"))
        self.assertEqual(pending.status_code, 200)
        fresh = exchange
        with firebase_tokens({"uid-pending": claims("uid-pending", "pending@example.com")}):
            pending = fresh("uid-pending")
        self.assertEqual(pending.status_code, 403)
        self.assertEqual(pending.data["status"], "pending_approval")
        self.assertNotIn("access", pending.data)
        self.assertNotIn("refresh", pending.data)

        inactive = active_account("uid-inactive")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        UserOnboarding.objects.create(
            user=inactive,
            state=UserOnboarding.State.SUSPENDED,
            email_verified=True,
        )
        response = signed_in(inactive)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "inactive")
        self.assertNotIn("access", response.data)

    def test_epoch_claim_must_be_a_matching_non_negative_integer(self):
        user = active_account("uid-claims")
        current = issue_access_token(user)
        self.assertEqual(bearer(current).get("/api/users/me/").status_code, 200)

        missing = AccessToken.for_user(user)
        self.assertEqual(bearer(str(missing)).get("/api/users/me/").status_code, 401)
        for bad in ("0", True, -1, 1.5):
            token = AccessToken.for_user(user)
            token["session_epoch"] = bad
            self.assertEqual(bearer(str(token)).get("/api/users/me/").status_code, 401, bad)

        advance_session_epoch(user)
        self.assertEqual(bearer(current).get("/api/users/me/").status_code, 401)
        renewed = issue_access_token(user)
        self.assertEqual(AccessToken(renewed)["session_epoch"], 1)
        self.assertEqual(bearer(renewed).get("/api/users/me/").status_code, 200)

        user.is_active = False
        user.save(update_fields=["is_active"])
        self.assertEqual(bearer(renewed).get("/api/users/me/").status_code, 401)

    def test_expired_and_tampered_tokens_fail(self):
        user = active_account("uid-expiry")
        expired = AccessToken(issue_access_token(user))
        expired.set_exp(lifetime=timedelta(seconds=-30))
        self.assertEqual(bearer(str(expired)).get("/api/users/me/").status_code, 401)
        raw = issue_access_token(user)
        broken = raw[:-1] + ("A" if raw[-1] != "A" else "B")
        self.assertEqual(bearer(broken).get("/api/users/protected/").status_code, 401)

    def test_suspension_rejects_the_current_token_and_reactivation_does_not_restore_an_old_epoch(self):
        officer = make_officer("change_useronboarding", "revoke_user_sessions")
        account = active_account("uid-suspend")
        UserOnboarding.objects.create(
            user=account,
            state=UserOnboarding.State.ACTIVE,
            email_verified=True,
        )
        before = {
            "is_active": True,
            "is_staff": account.is_staff,
            "is_superuser": account.is_superuser,
            "groups": set(account.groups.values_list("pk", flat=True)),
            "permissions": set(account.user_permissions.values_list("pk", flat=True)),
        }
        old = issue_access_token(account)
        officer_client = APIClient()
        officer_client.force_authenticate(user=officer)
        suspended = officer_client.post(f"/api/users/accounts/{account.pk}/suspend/", {}, format="json")
        self.assertEqual(suspended.status_code, 200)
        self.assertEqual(bearer(old).get("/api/users/me/").status_code, 401)
        denied = signed_in(account)
        self.assertEqual(denied.status_code, 403)
        self.assertNotIn("access", denied.data)

        revoked = officer_client.post(
            f"/api/users/accounts/{account.pk}/sessions/revoke/",
            {"session_epoch": 0, "is_superuser": True, "user_id": officer.pk},
            format="json",
        )
        self.assertEqual(revoked.status_code, 204)
        self.assertEqual(current_session_epoch(account.pk), 1)
        reactivated = officer_client.post(
            f"/api/users/accounts/{account.pk}/reactivate/",
            {},
            format="json",
        )
        self.assertEqual(reactivated.status_code, 200)
        account.refresh_from_db()
        self.assertTrue(account.is_active)
        self.assertEqual(account.onboarding.state, UserOnboarding.State.ACTIVE)
        self.assertEqual(bearer(old).get("/api/users/me/").status_code, 401)
        renewed = signed_in(account)
        self.assertEqual(renewed.status_code, 200)
        self.assertEqual(AccessToken(renewed.data["access"])["session_epoch"], 1)
        self.assertEqual(bearer(renewed.data["access"]).get("/api/users/me/").status_code, 200)
        self.assertEqual(account.is_staff, before["is_staff"])
        self.assertEqual(account.is_superuser, before["is_superuser"])
        self.assertEqual(set(account.groups.values_list("pk", flat=True)), before["groups"])
        self.assertEqual(set(account.user_permissions.values_list("pk", flat=True)), before["permissions"])

    def test_logout_advances_only_the_caller_and_leaves_the_account_unchanged(self):
        user = active_account("uid-logout")
        UserOnboarding.objects.create(
            user=user,
            state=UserOnboarding.State.ACTIVE,
            email_verified=True,
        )
        group = Group.objects.get(name="ledger")
        user.groups.add(group)
        first = issue_access_token(user)
        self.assertEqual(bearer(first).post("/api/users/sessions/logout/", {}, format="json").status_code, 204)
        self.assertEqual(current_session_epoch(user.pk), 1)
        self.assertEqual(bearer(first).get("/api/users/me/").status_code, 401)
        self.assertEqual(bearer(first).post("/api/users/sessions/logout/", {}, format="json").status_code, 401)
        self.assertEqual(current_session_epoch(user.pk), 1)
        second = issue_access_token(user)
        self.assertEqual(AccessToken(second)["session_epoch"], 1)
        self.assertEqual(bearer(second).post("/api/users/sessions/logout/", {"session_epoch": 0}, format="json").status_code, 204)
        self.assertEqual(current_session_epoch(user.pk), 2)
        self.assertEqual(APIClient().post("/api/users/sessions/logout/", {}, format="json").status_code, 401)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(user.onboarding.state, UserOnboarding.State.ACTIVE)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["ledger"])
        self.assertEqual(user.user_permissions.count(), 0)

    def test_group_changes_apply_to_the_existing_token(self):
        user = active_account("uid-group")
        token = issue_access_token(user)
        self.assertNotIn("Finance.post_journal", bearer(token).get("/api/users/me/").data["permissions"])
        user.groups.add(Group.objects.get(name="ledger"))
        self.assertIn("Finance.post_journal", bearer(token).get("/api/users/me/").data["permissions"])

    def test_revoke_permission_is_staff_only_and_outside_the_business_bundles(self):
        for labels in BUNDLES.values():
            self.assertNotIn("Users.revoke_user_sessions", labels)
        self.assertNotIn("Users.revoke_user_sessions", PERMISSION_TARGETS)
        permission = Permission.objects.get(codename="revoke_user_sessions")
        self.assertFalse(permission.group_set.exists())
        with self.assertRaises(CommandError):
            call_command(
                "grant_access",
                email="nobody@example.com",
                username="nobody",
                permission="Users.revoke_user_sessions",
            )

        target = active_account("uid-target")
        old = issue_access_token(target)
        ordinary = active_account("uid-ordinary")
        self.assertEqual(
            bearer(issue_access_token(ordinary)).post(
                f"/api/users/accounts/{target.pk}/sessions/revoke/",
                {},
                format="json",
            ).status_code,
            403,
        )
        staff = make_officer()
        self.assertEqual(
            bearer(issue_access_token(staff)).post(
                f"/api/users/accounts/{target.pk}/sessions/revoke/",
                {},
                format="json",
            ).status_code,
            403,
        )
        inactive = make_officer("revoke_user_sessions")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        inactive_client = APIClient()
        inactive_client.force_authenticate(user=inactive)
        self.assertEqual(
            inactive_client.post(
                f"/api/users/accounts/{target.pk}/sessions/revoke/",
                {},
                format="json",
            ).status_code,
            403,
        )
        self.assertEqual(current_session_epoch(target.pk), 0)
        admin = make_officer("revoke_user_sessions")
        admin_token = issue_access_token(admin)
        missing = bearer(admin_token).post(
            "/api/users/accounts/999999/sessions/revoke/",
            {},
            format="json",
        )
        self.assertEqual(missing.status_code, 404)
        flags = (target.is_active, target.is_staff, target.is_superuser)
        groups = set(target.groups.values_list("pk", flat=True))
        direct = set(target.user_permissions.values_list("pk", flat=True))
        revoked = bearer(admin_token).post(
            f"/api/users/accounts/{target.pk}/sessions/revoke/",
            {"is_staff": True, "is_superuser": True, "session_epoch": 4, "email": admin.email},
            format="json",
        )
        self.assertEqual(revoked.status_code, 204)
        self.assertEqual(current_session_epoch(target.pk), 1)
        self.assertEqual(bearer(old).get("/api/users/me/").status_code, 401)
        target.refresh_from_db()
        self.assertEqual((target.is_active, target.is_staff, target.is_superuser), flags)
        self.assertEqual(set(target.groups.values_list("pk", flat=True)), groups)
        self.assertEqual(set(target.user_permissions.values_list("pk", flat=True)), direct)
        self.assertFalse(UserOnboarding.objects.filter(user=target).exists())

        self_token = issue_access_token(admin)
        self.assertEqual(
            bearer(self_token).post(
                f"/api/users/accounts/{admin.pk}/sessions/revoke/",
                {},
                format="json",
            ).status_code,
            204,
        )
        self.assertEqual(bearer(self_token).get("/api/users/me/").status_code, 401)
        admin.refresh_from_db()
        self.assertTrue(admin.is_active)
        self.assertTrue(admin.is_staff)

        output = StringIO()
        holder = make_officer()
        call_command(
            "grant_session_admin",
            email=holder.email,
            username=holder.username,
            stdout=output,
        )
        self.assertIn("granted Users.revoke_user_sessions", output.getvalue())
        self.assertEqual(holder.user_permissions.filter(codename="revoke_user_sessions").count(), 1)
        holder.refresh_from_db()
        self.assertFalse(holder.is_superuser)
        self.assertEqual(holder.groups.count(), 0)
        again = StringIO()
        call_command(
            "grant_session_admin",
            email=holder.email,
            username=holder.username,
            stdout=again,
        )
        self.assertIn("already granted", again.getvalue())
        plain = make_user()
        with self.assertRaises(CommandError):
            call_command("grant_session_admin", email=plain.email, username=plain.username)
        with self.assertRaises(CommandError):
            call_command("grant_session_admin", email="*@example.com", username=admin.username)

    def test_has_perm_still_fails_closed_without_a_listed_permission(self):
        user = active_account("uid-closed")
        response = bearer(issue_access_token(user)).get("/api/users/accounts/")
        self.assertEqual(response.status_code, 403)


class SessionConcurrencyTests(TransactionTestCase):
    serialized_rollback = True

    def test_concurrent_increments_create_one_row_and_lose_none(self):
        MigrationExecutor(connection).migrate([("Users", "0006_session_policy")])
        user = make_user()
        errors = []
        barrier = threading.Barrier(8)

        def worker():
            close_old_connections()
            try:
                barrier.wait(timeout=15)
                advance_session_epoch(user)
            except Exception as exc:
                errors.append(repr(exc))
            finally:
                close_old_connections()

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(errors, [])
        self.assertEqual(UserSession.objects.filter(user=user).count(), 1)
        self.assertEqual(current_session_epoch(user.pk), 8)

    def test_a_token_issued_beside_a_revocation_is_not_accepted_once_the_revocation_commits(self):
        MigrationExecutor(connection).migrate([("Users", "0006_session_policy")])
        user = make_user()
        for _ in range(12):
            barrier = threading.Barrier(2)
            holder = {}
            errors = []

            def issue():
                close_old_connections()
                try:
                    barrier.wait(timeout=15)
                    holder["token"] = issue_access_token(user)
                except Exception as exc:
                    errors.append(repr(exc))
                finally:
                    close_old_connections()

            def revoke():
                close_old_connections()
                try:
                    barrier.wait(timeout=15)
                    advance_session_epoch(user)
                except Exception as exc:
                    errors.append(repr(exc))
                finally:
                    close_old_connections()

            threads = [threading.Thread(target=issue), threading.Thread(target=revoke)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
            self.assertEqual(errors, [])
            claim = AccessToken(holder["token"])["session_epoch"]
            stored = current_session_epoch(user.pk)
            self.assertLessEqual(claim, stored)
            status_code = bearer(holder["token"]).get("/api/users/me/").status_code
            self.assertEqual(status_code, 200 if claim == stored else 401)


class SessionMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def test_0006_reverse_drops_only_the_session_table(self):
        MigrationExecutor(connection).migrate([("Users", "0006_session_policy")])
        migration = MigrationLoader(connection, replace_migrations=False).get_migration(
            "Users", "0006_session_policy"
        )
        self.assertIn(("Users", "0005_role_management"), list(migration.dependencies))
        self.assertEqual(
            [operation.__class__.__name__ for operation in migration.operations],
            ["CreateModel", "AddConstraint"],
        )
        user = make_user()
        UserSession.objects.create(user=user, session_epoch=3)
        labels = {
            name: set(Group.objects.get(name=name).permissions.values_list("pk", flat=True))
            for name in BUNDLES
        }
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([("Users", "0005_role_management")])
            self.assertNotIn(UserSession._meta.db_table, set(connection.introspection.table_names()))
            self.assertTrue(User.objects.filter(pk=user.pk).exists())
            for name, permission_ids in labels.items():
                self.assertEqual(
                    set(Group.objects.get(name=name).permissions.values_list("pk", flat=True)),
                    permission_ids,
                )
        finally:
            MigrationExecutor(connection).migrate([("Users", "0006_session_policy")])
        self.assertIn(UserSession._meta.db_table, set(connection.introspection.table_names()))
        for name, permission_ids in labels.items():
            self.assertEqual(
                set(Group.objects.get(name=name).permissions.values_list("pk", flat=True)),
                permission_ids,
            )
