from io import StringIO

from django.apps import apps as django_apps
from django.contrib import admin
from django.contrib.auth.models import Group, Permission, User
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import RequestFactory, TestCase, TransactionTestCase
from rest_framework.test import APIClient
from unittest.mock import patch

import importlib

from apps.Users.admin import NexaGroupAdmin

role_migration = importlib.import_module("apps.Users.migrations.0005_role_management")
FORBIDDEN_BUNDLE_LABELS = role_migration.FORBIDDEN_BUNDLE_LABELS
MANAGED_BUNDLES = role_migration.MANAGED_BUNDLES
provision_managed_groups = role_migration.provision_managed_groups
from apps.Users.models import RoleAssignmentEvent, UserOnboarding
from apps.Users.permissions import BUNDLES
from apps.Users.roles import (
    REASON_OK,
    REASON_SELF,
    REASON_UNMANAGED,
    assign_managed_role,
    sync_managed_groups,
)
from apps.Users.tests import grant, make_officer, make_user, users_permission


def role_permission():
    return Permission.objects.get(content_type__app_label="Users", codename="manage_user_roles")


def make_role_admin():
    admin_user = make_officer()
    admin_user.user_permissions.add(role_permission())
    return User.objects.get(pk=admin_user.pk)


def group_labels(group):
    return {
        f"{perm.content_type.app_label}.{perm.codename}"
        for perm in group.permissions.select_related("content_type")
    }


def bundle_labels():
    return {name: set(labels) for name, labels in BUNDLES.items()}


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class Editor:
    class connection:
        alias = "default"


class RoleProvisioningTests(TestCase):
    def test_fresh_groups_match_the_six_bundles(self):
        frozen = {
            name: {f"{app_label}.{codename}" for app_label, _model, codename in triples}
            for name, triples in MANAGED_BUNDLES.items()
        }
        self.assertEqual(frozen, bundle_labels())
        self.assertTrue(FORBIDDEN_BUNDLE_LABELS.isdisjoint(
            label for labels in BUNDLES.values() for label in labels
        ))
        self.assertEqual(set(Group.objects.filter(name__in=BUNDLES).values_list("name", flat=True)), set(BUNDLES))
        for name, labels in BUNDLES.items():
            self.assertEqual(group_labels(Group.objects.get(name=name)), set(labels))
            self.assertTrue(FORBIDDEN_BUNDLE_LABELS.isdisjoint(group_labels(Group.objects.get(name=name))))

    def test_provision_recreates_missing_permissions_and_leaves_other_groups(self):
        manual = Group.objects.create(name="manual-keep")
        kept = Permission.objects.get(content_type__app_label="Finance", codename="view_account")
        planted = users_permission("change_useronboarding")
        manual.permissions.add(kept)
        ledger = Group.objects.get(name="ledger")
        ledger.permissions.add(planted)
        provision_managed_groups(django_apps, Editor())
        self.assertEqual(group_labels(Group.objects.get(name="ledger")), {"Finance.post_journal"})
        self.assertEqual(set(manual.permissions.values_list("pk", flat=True)), {kept.pk})
        post = Permission.objects.get(content_type__app_label="Finance", codename="post_journal")
        add_payment = Permission.objects.get(content_type__app_label="AP", codename="add_payment")
        Group.objects.filter(name="ledger").delete()
        post.delete()
        add_payment.delete()
        before = set(manual.permissions.values_list("pk", flat=True))
        provision_managed_groups(django_apps, Editor())
        restored = Group.objects.get(name="ledger")
        self.assertEqual(group_labels(restored), {"Finance.post_journal"})
        self.assertTrue(Permission.objects.filter(content_type__app_label="AP", codename="add_payment").exists())
        self.assertEqual(set(Group.objects.get(pk=manual.pk).permissions.values_list("pk", flat=True)), before)
        through_model = restored.permissions.through
        first_links = list(through_model.objects.filter(group=restored).values_list("pk", "permission_id"))
        provision_managed_groups(django_apps, Editor())
        self.assertEqual(
            list(through_model.objects.filter(group_id=restored.pk).values_list("pk", "permission_id")),
            first_links,
        )
        call_command("provision_roles", stdout=StringIO())
        self.assertEqual(
            list(through_model.objects.filter(group_id=restored.pk).values_list("pk", "permission_id")),
            first_links,
        )
        self.assertFalse(group_labels(restored) & FORBIDDEN_BUNDLE_LABELS)

    def test_grant_role_admin_grants_only_that_permission(self):
        target = make_officer()
        call_command(
            "grant_role_admin",
            email=target.email,
            username=target.username,
            stdout=StringIO(),
        )
        target.refresh_from_db()
        self.assertTrue(target.user_permissions.filter(pk=role_permission().pk).exists())
        self.assertEqual(target.user_permissions.count(), 1)
        self.assertEqual(target.groups.count(), 0)
        self.assertTrue(target.is_staff)
        self.assertFalse(target.is_superuser)
        again = StringIO()
        call_command("grant_role_admin", email=target.email, username=target.username, stdout=again)
        self.assertIn("already granted", again.getvalue())
        self.assertEqual(User.objects.get(pk=target.pk).user_permissions.count(), 1)

        ordinary = make_user()
        with self.assertRaises(CommandError):
            call_command(
                "grant_role_admin",
                email=ordinary.email,
                username=ordinary.username,
                stdout=StringIO(),
                stderr=StringIO(),
            )
        self.assertFalse(User.objects.get(pk=ordinary.pk).user_permissions.exists())
        with self.assertRaises(CommandError):
            call_command(
                "grant_role_admin",
                email="*@example.com",
                username=target.username,
                stdout=StringIO(),
                stderr=StringIO(),
            )


class RoleApiTests(TestCase):
    def test_catalog_and_assignment_follow_the_role_permission(self):
        admin_user = make_role_admin()
        ordinary = make_user()
        staff = make_officer()
        viewer = make_user()
        viewer.user_permissions.add(
            Permission.objects.get(content_type__app_label="auth", codename="view_user")
        )
        holder = grant(make_user(), "Finance.void_journal")
        self.assertEqual(client_for(ordinary).get("/api/users/roles/").status_code, 403)
        self.assertEqual(
            client_for(staff).put(f"/api/users/accounts/{holder.pk}/roles/ledger/").status_code,
            403,
        )
        self.assertEqual(
            client_for(viewer).put(f"/api/users/accounts/{holder.pk}/roles/ledger/").status_code,
            403,
        )
        self.assertEqual(APIClient().get("/api/users/roles/").status_code, 401)
        self.assertFalse(RoleAssignmentEvent.objects.exists())

        non_staff = make_user()
        non_staff.user_permissions.add(role_permission())
        denied = client_for(non_staff).put(
            f"/api/users/accounts/{holder.pk}/roles/ledger/",
            {"is_staff": True, "is_superuser": True, "permission": "auth.change_group"},
            format="json",
        )
        self.assertEqual(denied.status_code, 403)
        self.assertFalse(RoleAssignmentEvent.objects.exists())

        catalog = client_for(admin_user).get("/api/users/roles/")
        self.assertEqual(catalog.status_code, 200)
        self.assertEqual(
            {row["name"]: set(row["permissions"]) for row in catalog.data["groups"]},
            bundle_labels(),
        )
        assigned = client_for(admin_user).put(
            f"/api/users/accounts/{holder.pk}/roles/ledger/",
            {"is_staff": True, "is_superuser": True, "actor": admin_user.pk},
            format="json",
        )
        self.assertEqual(assigned.status_code, 200)
        self.assertEqual(assigned.data["action"], "assign")
        self.assertEqual(assigned.data["groups"], ["ledger"])
        self.assertIn("Finance.post_journal", assigned.data["permissions"])
        self.assertIn("Finance.void_journal", assigned.data["permissions"])
        holder.refresh_from_db()
        self.assertFalse(holder.is_staff)
        self.assertFalse(holder.is_superuser)
        self.assertTrue(holder.is_active)
        self.assertEqual(holder.groups.get().name, "ledger")
        self.assertTrue(holder.user_permissions.filter(codename="void_journal").exists())
        event = RoleAssignmentEvent.objects.get()
        self.assertEqual(event.actor, admin_user)
        self.assertEqual(event.account, holder)
        self.assertEqual(event.group_name, "ledger")
        self.assertEqual(event.action, "assign")
        self.assertTrue(event.succeeded)
        self.assertEqual(event.reason, REASON_OK)

        repeat = client_for(admin_user).put(f"/api/users/accounts/{holder.pk}/roles/ledger/")
        self.assertEqual(repeat.status_code, 200)
        self.assertEqual(RoleAssignmentEvent.objects.count(), 1)

        removed = client_for(admin_user).delete(f"/api/users/accounts/{holder.pk}/roles/ledger/")
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(removed.data["action"], "remove")
        self.assertEqual(removed.data["groups"], [])
        self.assertNotIn("Finance.post_journal", removed.data["permissions"])
        self.assertIn("Finance.void_journal", removed.data["permissions"])
        self.assertFalse(User.objects.get(pk=holder.pk).groups.exists())

    def test_rejected_assignment_does_not_change_membership(self):
        admin_user = make_role_admin()
        target = make_user()
        manual = Group.objects.create(name="manual-role")
        target.groups.add(manual)
        client = client_for(admin_user)
        unknown = client.put(f"/api/users/accounts/{target.pk}/roles/auth.change_group/")
        self.assertEqual(unknown.status_code, 400)
        target.refresh_from_db()
        self.assertEqual(list(target.groups.values_list("name", flat=True)), ["manual-role"])
        self.assertFalse(target.user_permissions.filter(codename="change_group").exists())
        failure = RoleAssignmentEvent.objects.get()
        self.assertFalse(failure.succeeded)
        self.assertEqual(failure.reason, REASON_UNMANAGED)
        self.assertEqual(failure.group_name, "auth.change_group")

        same_email = make_user()
        same_email.email = admin_user.email
        same_email.save(update_fields=["email"])
        rejected = client.put(f"/api/users/accounts/{same_email.pk}/roles/payer/")
        self.assertEqual(rejected.status_code, 400)
        same_email.refresh_from_db()
        self.assertFalse(same_email.groups.filter(name="payer").exists())
        self.assertTrue(
            RoleAssignmentEvent.objects.filter(
                account=same_email,
                reason=REASON_SELF,
                succeeded=False,
            ).exists()
        )

    def test_inactive_account_can_receive_a_group_without_activation(self):
        admin_user = make_role_admin()
        target = make_user()
        target.is_active = False
        target.save(update_fields=["is_active"])
        UserOnboarding.objects.create(
            user=target,
            state=UserOnboarding.State.SUSPENDED,
            email_verified=True,
        )
        response = client_for(admin_user).put(f"/api/users/accounts/{target.pk}/roles/payroll_hr/")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["groups"], ["payroll_hr"])
        self.assertNotIn("Payroll.approve_payroll_hr", response.data["permissions"])
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.SUSPENDED)
        self.assertEqual(target.groups.get().name, "payroll_hr")
        self.assertFalse(target.is_staff)
        target.is_active = True
        target.save(update_fields=["is_active"])
        reloaded = User.objects.get(pk=target.pk)
        self.assertTrue(reloaded.has_perm("Payroll.approve_payroll_hr"))
        self.assertFalse(reloaded.has_perm("Payroll.approve_payroll_finance"))

    def test_superuser_can_assign_to_someone_else_but_not_to_self(self):
        boss = make_user(superuser=True)
        target = make_user()
        client = client_for(boss)
        self.assertEqual(client.get("/api/users/roles/").status_code, 200)
        other = client.put(f"/api/users/accounts/{target.pk}/roles/approver/")
        self.assertEqual(other.status_code, 200)
        self.assertEqual(User.objects.get(pk=target.pk).groups.get().name, "approver")
        own = client.put(f"/api/users/accounts/{boss.pk}/roles/approver/")
        self.assertEqual(own.status_code, 400)
        self.assertFalse(User.objects.get(pk=boss.pk).groups.exists())
        self.assertTrue(User.objects.get(pk=boss.pk).is_superuser)

    def test_successful_membership_rolls_back_when_its_audit_event_fails(self):
        admin_user = make_role_admin()
        target = make_user()
        with patch(
            "apps.Users.roles.RoleAssignmentEvent.objects.create",
            side_effect=RuntimeError("audit failed"),
        ):
            with self.assertRaises(RuntimeError):
                assign_managed_role(admin_user, target, "recorder")
        self.assertFalse(User.objects.get(pk=target.pk).groups.exists())
        self.assertFalse(RoleAssignmentEvent.objects.exists())

    def test_group_admin_cannot_create_change_or_delete(self):
        registered = admin.site._registry[Group]
        self.assertIsInstance(registered, NexaGroupAdmin)
        for user in (make_officer(), make_user(superuser=True)):
            request = RequestFactory().get("/admin/auth/group/")
            request.user = user
            self.assertFalse(registered.has_add_permission(request))
            self.assertFalse(registered.has_change_permission(request))
            self.assertFalse(registered.has_delete_permission(request))
            self.assertEqual(registered.get_actions(request), {})

    def test_ledger_membership_is_only_post_journal(self):
        admin_user = make_role_admin()
        target = make_user()
        client_for(admin_user).put(f"/api/users/accounts/{target.pk}/roles/ledger/")
        target = User.objects.get(pk=target.pk)
        self.assertEqual(
            client_for(target).post("/api/finance/journal-entries/999999/post/", {}, format="json").status_code,
            404,
        )
        self.assertEqual(
            client_for(make_officer()).post(
                "/api/finance/journal-entries/999999/post/",
                {},
                format="json",
            ).status_code,
            403,
        )


class RoleAuditDurabilityTests(TransactionTestCase):
    serialized_rollback = True

    def test_failed_event_survives_the_enclosing_rollback(self):
        MigrationExecutor(connection).migrate([("Users", "0005_role_management")])
        admin_user = make_role_admin()
        target = make_user()
        target.email = admin_user.email
        target.save(update_fields=["email"])
        try:
            with transaction.atomic():
                assign_managed_role(admin_user, target, "payer")
        except Exception:
            pass
        else:
            self.fail("self assignment was accepted")
        target.refresh_from_db()
        self.assertFalse(target.groups.filter(name="payer").exists())
        event = RoleAssignmentEvent.objects.get()
        self.assertFalse(event.succeeded)
        self.assertEqual(event.reason, REASON_SELF)
        self.assertEqual(event.actor_id, admin_user.pk)
        self.assertEqual(event.account_id, target.pk)
        self.assertFalse(RoleAssignmentEvent.objects.filter(succeeded=True).exists())


class RoleMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def test_0005_reverse_drops_only_the_event_table(self):
        from django.db.migrations import RunPython

        migration = MigrationLoader(connection, replace_migrations=False).get_migration(
            "Users", "0005_role_management"
        )
        self.assertIn(("Users", "0004_account_lifecycle_event"), list(migration.dependencies))
        self.assertNotIn("Finance", {app for app, _name in migration.dependencies})
        self.assertTrue(any(operation.__class__.__name__ == "RunPython" for operation in migration.operations))
        self.assertIs(migration.operations[-1].reverse_code, RunPython.noop)
        user = make_user()
        labels_before = {name: group_labels(Group.objects.get(name=name)) for name in BUNDLES}
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([("Users", "0004_account_lifecycle_event")])
            self.assertNotIn(RoleAssignmentEvent._meta.db_table, set(connection.introspection.table_names()))
            self.assertTrue(User.objects.filter(pk=user.pk).exists())
            for name, labels in labels_before.items():
                self.assertEqual(group_labels(Group.objects.get(name=name)), labels)
        finally:
            MigrationExecutor(connection).migrate([("Users", "0005_role_management")])
        self.assertIn(RoleAssignmentEvent._meta.db_table, set(connection.introspection.table_names()))
        for name, labels in labels_before.items():
            self.assertEqual(group_labels(Group.objects.get(name=name)), labels)
        sync_managed_groups()
        for name, labels in labels_before.items():
            self.assertEqual(group_labels(Group.objects.get(name=name)), labels)
