from datetime import timedelta

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase, TransactionTestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.Users.models import (
    REASON_OK,
    REASON_SELF,
    REASON_UNVERIFIED_EMAIL,
    AccountInvitation,
    AccountLifecycleEvent,
    UserOnboarding,
)
from apps.Users.tests import (
    assert_no_tokens,
    claims,
    exchange,
    firebase_tokens,
    grant,
    make_invitation,
    make_officer,
    make_user,
    users_permission,
)


def auth_permission(codename):
    return Permission.objects.get(content_type__app_label="auth", codename=codename)


def grant_direct(user, permission):
    user.user_permissions.add(permission)
    return User.objects.get(pk=user.pk)


def account_with_onboarding(*, active=True, state=UserOnboarding.State.ACTIVE, verified=True, email=None):
    user = make_user()
    if email:
        user.email = email
    user.is_active = active
    user.save(update_fields=["email", "is_active"])
    UserOnboarding.objects.create(user=user, state=state, email_verified=verified)
    return User.objects.select_related("onboarding").get(pk=user.pk)


class IdentityAndAccountApiTests(TestCase):
    def test_me_reads_the_authenticated_user_only(self):
        user = make_user()
        user = grant(user, "Finance.view_journalentry")
        group_name = "ledger-readers"
        from django.contrib.auth.models import Group
        group = Group.objects.create(name=group_name)
        user.groups.add(group)
        UserOnboarding.objects.create(
            user=user,
            state=UserOnboarding.State.ACTIVE,
            email_verified=True,
        )
        other = make_user()
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get(f"/api/users/me/?id={other.pk}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["id"], user.pk)
        self.assertEqual(response.data["email"], user.email)
        self.assertTrue(response.data["is_active"])
        self.assertEqual(response.data["onboarding_status"], "active")
        self.assertIs(response.data["email_verified"], True)
        self.assertEqual(response.data["groups"], [group_name])
        self.assertIn("Finance.view_journalentry", response.data["permissions"])
        self.assertNotIn("Finance.post_journal", response.data["permissions"])
        self.assertNotIn("password", response.data)
        self.assertNotIn("username", response.data)

    def test_me_without_onboarding_leaves_status_empty(self):
        user = make_user()
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.get("/api/users/me/")
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.data["onboarding_status"])
        self.assertIsNone(response.data["email_verified"])
        self.assertFalse(UserOnboarding.objects.filter(user=user).exists())

    def test_anonymous_me_is_rejected(self):
        response = APIClient().get("/api/users/me/")
        self.assertEqual(response.status_code, 401)

    def test_account_list_requires_view_user_and_filters(self):
        visible = account_with_onboarding(
            email="listed@example.com",
            active=True,
            state=UserOnboarding.State.ACTIVE,
            verified=True,
        )
        hidden = account_with_onboarding(
            email="other@example.com",
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=False,
        )
        ordinary = make_user()
        staff = make_officer()
        viewer = grant_direct(make_user(), auth_permission("view_user"))
        client = APIClient()
        client.force_authenticate(user=ordinary)
        self.assertEqual(client.get("/api/users/accounts/").status_code, 403)
        client.force_authenticate(user=staff)
        self.assertEqual(client.get("/api/users/accounts/").status_code, 403)
        client.force_authenticate(user=viewer)
        response = client.get("/api/users/accounts/?email=Listed@Example.com&is_active=true&onboarding_status=active")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        row = response.data["results"][0]
        self.assertEqual(row["id"], visible.pk)
        self.assertEqual(row["email"], "listed@example.com")
        self.assertNotIn("permissions", row)
        self.assertNotIn("groups", row)
        self.assertNotEqual(row["id"], hidden.pk)
        invalid = client.get("/api/users/accounts/?is_active=maybe")
        self.assertEqual(invalid.status_code, 400)

    def test_account_list_is_paginated(self):
        viewer = grant_direct(make_user(), auth_permission("view_user"))
        pending = []
        for number in range(51):
            user = User(username=f"page-user-{number}", email=f"page{number}@example.com", is_active=True)
            user.set_unusable_password()
            pending.append(user)
        User.objects.bulk_create(pending)
        client = APIClient()
        client.force_authenticate(user=viewer)
        first = client.get("/api/users/accounts/")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(len(first.data["results"]), 50)
        self.assertGreaterEqual(first.data["count"], 51)
        second = client.get("/api/users/accounts/?page=2")
        self.assertEqual(second.status_code, 200)
        self.assertGreaterEqual(len(second.data["results"]), 1)

    def test_lifecycle_permissions_and_posted_fields_do_not_grant_privileges(self):
        target = account_with_onboarding(
            active=True,
            state=UserOnboarding.State.ACTIVE,
            verified=True,
        )
        before_staff = target.is_staff
        before_permissions = set(target.user_permissions.values_list("pk", flat=True))
        non_staff = grant_direct(make_user(), users_permission("change_useronboarding"))
        staff = make_officer("change_useronboarding")
        client = APIClient()
        client.force_authenticate(user=non_staff)
        denied = client.post(
            f"/api/users/accounts/{target.pk}/suspend/",
            {"is_staff": True, "is_superuser": True, "groups": [1]},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(AccountLifecycleEvent.objects.exists())
        client.force_authenticate(user=staff)
        response = client.post(
            f"/api/users/accounts/{target.pk}/suspend/",
            {"is_staff": True, "is_superuser": True, "status": "active"},
            format="json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["action"], "suspend")
        self.assertFalse(response.data["is_active"])
        self.assertEqual(response.data["onboarding_status"], "suspended")
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertEqual(target.is_staff, before_staff)
        self.assertFalse(target.is_superuser)
        self.assertEqual(set(target.user_permissions.values_list("pk", flat=True)), before_permissions)
        self.assertEqual(target.groups.count(), 0)
        event = AccountLifecycleEvent.objects.get()
        self.assertEqual(event.actor, staff)
        self.assertEqual(event.account, target)
        self.assertEqual(event.action, "suspend")
        self.assertTrue(event.succeeded)
        self.assertEqual(event.reason, REASON_OK)
        self.assertIsNotNone(event.created_at)

    def test_rejected_reactivation_audits_and_leaves_the_account_unchanged(self):
        officer = make_officer("change_useronboarding")
        target = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=False,
            email="held@example.com",
        )
        invitation = make_invitation("held@example.com", officer)
        invitation.approve(make_officer("change_accountinvitation"))
        client = APIClient()
        client.force_authenticate(user=officer)
        unverified = client.post(f"/api/users/accounts/{target.pk}/reactivate/", {}, format="json")
        self.assertEqual(unverified.status_code, 400)
        target.refresh_from_db()
        invitation.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.SUSPENDED)
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)
        failure = AccountLifecycleEvent.objects.get()
        self.assertFalse(failure.succeeded)
        self.assertEqual(failure.reason, REASON_UNVERIFIED_EMAIL)
        self.assertEqual(failure.actor, officer)
        self.assertEqual(failure.account, target)

        self_target = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=True,
            email=officer.email,
        )
        rejected = client.post(f"/api/users/accounts/{self_target.pk}/reactivate/", {}, format="json")
        self.assertEqual(rejected.status_code, 400)
        self_target.refresh_from_db()
        self.assertFalse(self_target.is_active)
        self.assertEqual(
            AccountLifecycleEvent.objects.filter(account=self_target, succeeded=False, reason=REASON_SELF).count(),
            1,
        )

    def test_reactivation_revokes_expired_invitation_and_consumes_a_valid_one(self):
        officer = make_officer("change_useronboarding", "change_accountinvitation")
        expired_user = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=True,
            email="expired-slot@example.com",
        )
        expired = make_invitation(
            "expired-slot@example.com",
            officer,
            expires_at=timezone.now() + timedelta(minutes=5),
        )
        expired.approve(officer)
        expired.expires_at = timezone.now() - timedelta(minutes=1)
        expired.save(update_fields=["expires_at"])
        client = APIClient()
        client.force_authenticate(user=officer)
        response = client.post(f"/api/users/accounts/{expired_user.pk}/reactivate/", {}, format="json")
        self.assertEqual(response.status_code, 200)
        expired_user.refresh_from_db()
        expired.refresh_from_db()
        self.assertTrue(expired_user.is_active)
        self.assertEqual(expired_user.onboarding.state, UserOnboarding.State.ACTIVE)
        self.assertEqual(expired.status, AccountInvitation.Status.REVOKED)
        self.assertEqual(expired_user.user_permissions.count(), 0)
        self.assertFalse(expired_user.is_staff)
        replacement = make_invitation("expired-slot@example.com", officer)
        self.assertEqual(replacement.status, AccountInvitation.Status.PENDING)

        valid_user = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=True,
            email="valid-slot@example.com",
        )
        valid = make_invitation("valid-slot@example.com", officer)
        valid.approve(officer)
        consumed = client.post(f"/api/users/accounts/{valid_user.pk}/reactivate/", {}, format="json")
        self.assertEqual(consumed.status_code, 200)
        valid.refresh_from_db()
        self.assertEqual(valid.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(valid.consumed_by, valid_user)

    def test_return_to_approval_then_sign_in_can_consume_an_invitation(self):
        officer = make_officer("change_useronboarding", "change_accountinvitation")
        target = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=True,
            email="return@example.com",
        )
        target.username = "uid-return"
        target.save(update_fields=["username"])
        invitation = make_invitation("return@example.com", officer)
        invitation.approve(officer)
        client = APIClient()
        client.force_authenticate(user=officer)
        response = client.post(f"/api/users/accounts/{target.pk}/return-to-approval/", {}, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["onboarding_status"], "pending_approval")
        self.assertFalse(response.data["is_active"])
        with firebase_tokens({"return": claims("uid-return", "return@example.com")}):
            signed_in = exchange("return")
        self.assertEqual(signed_in.status_code, 200)
        target.refresh_from_db()
        invitation.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(target.user_permissions.count(), 0)

    def test_missing_onboarding_is_not_created_by_an_action(self):
        officer = make_officer("change_useronboarding")
        target = make_user()
        client = APIClient()
        client.force_authenticate(user=officer)
        response = client.post(f"/api/users/accounts/{target.pk}/suspend/", {}, format="json")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(UserOnboarding.objects.filter(user=target).exists())
        self.assertFalse(AccountLifecycleEvent.objects.exists())

    def test_successful_change_rolls_back_when_its_audit_event_fails(self):
        officer = make_officer("change_useronboarding")
        target = account_with_onboarding(active=True, state=UserOnboarding.State.ACTIVE, verified=True)
        from unittest.mock import patch
        with patch(
            "apps.Users.models.AccountLifecycleEvent.objects.create",
            side_effect=RuntimeError("audit failed"),
        ):
            with self.assertRaises(RuntimeError):
                target.onboarding.suspend(officer)
        target.refresh_from_db()
        target.onboarding.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.ACTIVE)
        self.assertFalse(AccountLifecycleEvent.objects.exists())

    def test_revoked_invitation_cannot_be_approved_or_consumed(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("revoked@example.com", officer)
        invitation.approve(officer)
        invitation.revoke(officer)
        with self.assertRaises(ValidationError):
            invitation.approve(officer)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.REVOKED)
        with firebase_tokens({"revoked-user": claims("uid-revoked", "revoked@example.com", verified=True)}):
            response = exchange("revoked-user")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "pending_approval")
        assert_no_tokens(self, response)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.REVOKED)
        self.assertIsNone(invitation.consumed_by)
        user = User.objects.get(username="uid-revoked")
        self.assertFalse(user.is_active)

    def test_email_verified_must_be_boolean_true(self):
        with firebase_tokens({
            "text-flag": {**claims("uid-text-flag", "flag@example.com", verified=False), "email_verified": "true"},
        }):
            response = exchange("text-flag")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "pending_email_verification")
        assert_no_tokens(self, response)
        user = User.objects.get(username="uid-text-flag")
        self.assertFalse(user.is_active)
        self.assertFalse(user.onboarding.email_verified)

    def test_activation_still_does_not_grant_finance_permission(self):
        officer = make_officer("change_useronboarding")
        target = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=True,
        )
        client = APIClient()
        client.force_authenticate(user=officer)
        self.assertEqual(
            client.post(f"/api/users/accounts/{target.pk}/reactivate/", {}, format="json").status_code,
            200,
        )
        target.refresh_from_db()
        denied = APIClient()
        denied.force_authenticate(user=target)
        self.assertEqual(
            denied.post("/api/finance/journal-entries/999999/post/", {}, format="json").status_code,
            403,
        )
        target.is_staff = True
        target.save(update_fields=["is_staff"])
        denied.force_authenticate(user=target)
        self.assertEqual(
            denied.post("/api/finance/journal-entries/999999/post/", {}, format="json").status_code,
            403,
        )


class LifecycleAuditDurabilityTests(TransactionTestCase):
    serialized_rollback = True

    def test_failed_event_survives_the_enclosing_rollback(self):
        officer = make_officer("change_useronboarding")
        target = account_with_onboarding(
            active=False,
            state=UserOnboarding.State.SUSPENDED,
            verified=False,
            email="durable@example.com",
        )
        invitation = make_invitation("durable@example.com", officer)
        invitation.approve(make_officer("change_accountinvitation"))
        invitation_status = invitation.status
        try:
            with transaction.atomic():
                target.onboarding.reactivate(officer)
        except ValidationError:
            pass
        else:
            self.fail("reactivation was accepted")
        target.refresh_from_db()
        invitation.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.SUSPENDED)
        self.assertEqual(invitation.status, invitation_status)
        self.assertIsNone(invitation.consumed_at)
        event = AccountLifecycleEvent.objects.get()
        self.assertFalse(event.succeeded)
        self.assertEqual(event.reason, REASON_UNVERIFIED_EMAIL)
        self.assertEqual(event.actor_id, officer.pk)
        self.assertEqual(event.account_id, target.pk)
        self.assertFalse(AccountLifecycleEvent.objects.filter(succeeded=True).exists())


class LifecycleMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def test_0004_depends_on_0003_and_reverse_drops_only_its_table(self):
        migration = MigrationLoader(connection, replace_migrations=False).get_migration(
            "Users", "0004_account_lifecycle_event"
        )
        self.assertIn(("Users", "0003_account_onboarding"), list(migration.dependencies))
        self.assertNotIn("Finance", {app for app, _name in migration.dependencies})
        self.assertFalse(any(operation.__class__.__name__ == "RunPython" for operation in migration.operations))
        self.assertFalse(any(operation.__class__.__name__ == "RunSQL" for operation in migration.operations))
        user = make_user()
        user_count = User.objects.count()
        permission_ids = set(Permission.objects.values_list("pk", flat=True))
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([("Users", "0003_account_onboarding")])
            tables = set(connection.introspection.table_names())
            self.assertNotIn(AccountLifecycleEvent._meta.db_table, tables)
            self.assertEqual(User.objects.count(), user_count)
            self.assertTrue(User.objects.filter(pk=user.pk).exists())
            self.assertTrue(permission_ids.issubset(set(Permission.objects.values_list("pk", flat=True))))
        finally:
            MigrationExecutor(connection).migrate([("Users", "0004_account_lifecycle_event")])
        self.assertIn(
            AccountLifecycleEvent._meta.db_table,
            set(connection.introspection.table_names()),
        )
