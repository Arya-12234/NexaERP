import importlib
from datetime import timedelta
from io import StringIO

import django.apps

from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import Client, TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from apps.Users.admin import AccountInvitationAdmin, approve_invitations
from apps.Users.business_admin import remove_business_administrator, resolve_business_admin_permissions
from apps.Users.models import AccountInvitation, RoleAssignmentEvent, UserOnboarding
from apps.Users.permissions import (
    BUNDLES,
    BUSINESS_ADMIN_DIRECT_PERMISSIONS,
    BUSINESS_ADMINISTRATOR_GROUP,
    BUSINESS_ADMINISTRATOR_PERMISSIONS,
    PERMISSION_TARGETS,
)
from apps.Users.roles import FORBIDDEN_ROLE_LABELS, REASON_OK, REASON_UNMANAGED, sync_managed_groups
from apps.Users.tests import (
    assert_no_tokens,
    claims,
    exchange,
    firebase_tokens,
    grant,
    make_officer,
    make_user,
    message_request,
)


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def group_labels(group):
    return {
        f"{perm.content_type.app_label}.{perm.codename}"
        for perm in group.permissions.select_related("content_type")
    }


class BusinessAdministratorCatalogueTests(TestCase):
    def test_catalogue_matches_installed_permissions_once(self):
        self.assertEqual(len(BUSINESS_ADMINISTRATOR_PERMISSIONS), len(set(BUSINESS_ADMINISTRATOR_PERMISSIONS)))
        self.assertEqual(len(BUSINESS_ADMIN_DIRECT_PERMISSIONS), len(set(BUSINESS_ADMIN_DIRECT_PERMISSIONS)))
        self.assertTrue(set(BUSINESS_ADMINISTRATOR_PERMISSIONS).isdisjoint(BUSINESS_ADMIN_DIRECT_PERMISSIONS))
        self.assertTrue(set(BUSINESS_ADMINISTRATOR_PERMISSIONS).isdisjoint(BUNDLES))
        self.assertNotIn(BUSINESS_ADMINISTRATOR_GROUP, BUNDLES)
        missing = [label for label in BUSINESS_ADMINISTRATOR_PERMISSIONS if label not in PERMISSION_TARGETS]
        self.assertEqual(missing, [])
        operational, direct = resolve_business_admin_permissions()
        self.assertEqual(
            [f"{row.content_type.app_label}.{row.codename}" for row in operational],
            list(BUSINESS_ADMINISTRATOR_PERMISSIONS),
        )
        self.assertEqual(
            [f"{row.content_type.app_label}.{row.codename}" for row in direct],
            list(BUSINESS_ADMIN_DIRECT_PERMISSIONS),
        )
        installed = group_labels(Group.objects.get(name=BUSINESS_ADMINISTRATOR_GROUP))
        self.assertEqual(installed, set(BUSINESS_ADMINISTRATOR_PERMISSIONS))

    def test_duplicate_or_unknown_labels_stop_before_a_grant(self):
        user = make_user()
        before_staff = user.is_staff
        with self.assertRaises(CommandError) as duplicated:
            resolve_business_admin_permissions(
                operational=("Finance.view_account", "Finance.view_account"),
                direct=(),
            )
        self.assertIn("duplicate=Finance.view_account", str(duplicated.exception))
        self.assertIn("missing=(none)", str(duplicated.exception))
        with self.assertRaises(CommandError) as unknown:
            resolve_business_admin_permissions(
                operational=("Finance.not_defined",),
                direct=(),
            )
        self.assertIn("missing=Finance.not_defined", str(unknown.exception))
        user.refresh_from_db()
        self.assertEqual(user.is_staff, before_staff)
        self.assertFalse(user.groups.filter(name=BUSINESS_ADMINISTRATOR_GROUP).exists())


class BusinessAdministratorCommandTests(TestCase):
    def grant(self, user, stdout=None):
        output = stdout if stdout is not None else StringIO()
        call_command(
            "grant_business_admin",
            email=user.email,
            username=user.username,
            stdout=output,
        )
        return output

    def test_successful_assignment_and_repeat_are_idempotent(self):
        user = make_user()
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="Finance", codename="void_journal")
        )
        ledger = Group.objects.get(name="ledger")
        first = self.grant(user)
        text = first.getvalue()
        self.assertIn("before ", text)
        self.assertIn("after ", text)
        self.assertIn("is_staff=False", text)
        self.assertIn("is_staff=True", text)
        self.assertIn("is_superuser=False", text)
        self.assertIn("granted business_administrator", text)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), [BUSINESS_ADMINISTRATOR_GROUP])
        self.assertFalse(user.groups.filter(name__in=BUNDLES).exists())
        direct = {
            f"{perm.content_type.app_label}.{perm.codename}"
            for perm in user.user_permissions.select_related("content_type")
        }
        self.assertTrue(set(BUSINESS_ADMIN_DIRECT_PERMISSIONS).issubset(direct))
        self.assertIn("Finance.void_journal", direct)
        event = RoleAssignmentEvent.objects.get()
        self.assertEqual(event.actor, user)
        self.assertEqual(event.account, user)
        self.assertEqual(event.group_name, BUSINESS_ADMINISTRATOR_GROUP)
        self.assertEqual(event.action, "assign")
        self.assertTrue(event.succeeded)
        self.assertEqual(event.reason, REASON_OK)

        second = self.grant(user)
        self.assertIn("already granted", second.getvalue())
        self.assertEqual(RoleAssignmentEvent.objects.count(), 1)
        self.assertEqual(User.objects.get(pk=user.pk).user_permissions.count(), len(direct))
        self.assertFalse(Group.objects.get(pk=ledger.pk).user_set.filter(pk=user.pk).exists())

    def test_inactive_account_stays_inactive(self):
        user = make_user()
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.grant(user)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.groups.filter(name=BUSINESS_ADMINISTRATOR_GROUP).exists())

    def test_wrong_email_or_username_changes_nothing(self):
        user = make_user()
        other = make_user()
        other.email = user.email
        other.save(update_fields=["email"])
        before = RoleAssignmentEvent.objects.count()
        with self.assertRaisesMessage(CommandError, "zero or several users"):
            call_command(
                "grant_business_admin",
                email=user.email,
                username=user.username,
                stdout=StringIO(),
                stderr=StringIO(),
            )
        other.delete()
        with self.assertRaisesMessage(CommandError, "zero or several users"):
            call_command(
                "grant_business_admin",
                email="missing@example.com",
                username=user.username,
                stdout=StringIO(),
                stderr=StringIO(),
            )
        with self.assertRaisesMessage(CommandError, "Username does not match"):
            call_command(
                "grant_business_admin",
                email=user.email,
                username="someone-else",
                stdout=StringIO(),
                stderr=StringIO(),
            )
        with self.assertRaisesMessage(CommandError, "specific email and username"):
            call_command(
                "grant_business_admin",
                email="*@example.com",
                username=user.username,
                stdout=StringIO(),
                stderr=StringIO(),
            )
        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.groups.exists())
        self.assertEqual(RoleAssignmentEvent.objects.count(), before)

    def test_missing_permission_stops_without_a_grant(self):
        user = make_user()
        Permission.objects.get(content_type__app_label="Finance", codename="post_journal").delete()
        with self.assertRaises(CommandError) as raised:
            self.grant(user)
        self.assertIn("missing=Finance.post_journal", str(raised.exception))
        self.assertIn("No changes made", str(raised.exception))
        user.refresh_from_db()
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertFalse(user.groups.filter(name=BUSINESS_ADMINISTRATOR_GROUP).exists())
        self.assertFalse(RoleAssignmentEvent.objects.exists())

    def test_superuser_is_rejected(self):
        user = make_user(superuser=True)
        with self.assertRaisesMessage(CommandError, "superuser cannot receive this role"):
            self.grant(user)
        user.refresh_from_db()
        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertFalse(user.groups.filter(name=BUSINESS_ADMINISTRATOR_GROUP).exists())
        self.assertFalse(RoleAssignmentEvent.objects.exists())


class BusinessAdministratorProtectionTests(TestCase):
    def test_role_api_and_provisioning_cannot_change_the_group(self):
        user = make_user()
        call_command(
            "grant_business_admin",
            email=user.email,
            username=user.username,
            stdout=StringIO(),
        )
        group = Group.objects.get(name=BUSINESS_ADMINISTRATOR_GROUP)
        planted = Permission.objects.get(content_type__app_label="auth", codename="view_user")
        group.permissions.add(planted)
        before = group_labels(group)
        sync_managed_groups()
        call_command("provision_roles", stdout=StringIO())
        self.assertEqual(group_labels(Group.objects.get(pk=group.pk)), before)
        for name, labels in BUNDLES.items():
            self.assertEqual(group_labels(Group.objects.get(name=name)), set(labels))

        officer = make_officer("manage_user_roles")
        client = client_for(officer)
        catalog = client.get("/api/users/roles/")
        self.assertEqual(catalog.status_code, 200)
        self.assertNotIn(BUSINESS_ADMINISTRATOR_GROUP, {row["name"] for row in catalog.data["groups"]})
        denied = client.put(f"/api/users/accounts/{user.pk}/roles/{BUSINESS_ADMINISTRATOR_GROUP}/")
        self.assertEqual(denied.status_code, 400)
        removed = client.delete(f"/api/users/accounts/{user.pk}/roles/{BUSINESS_ADMINISTRATOR_GROUP}/")
        self.assertEqual(removed.status_code, 400)
        user.refresh_from_db()
        self.assertEqual(list(user.groups.values_list("name", flat=True)), [BUSINESS_ADMINISTRATOR_GROUP])
        self.assertEqual(group_labels(Group.objects.get(pk=group.pk)), before)
        self.assertFalse(user.groups.filter(name__in=BUNDLES).exists())
        failures = RoleAssignmentEvent.objects.filter(succeeded=False)
        self.assertEqual(failures.count(), 2)
        self.assertTrue(all(
            event.group_name == BUSINESS_ADMINISTRATOR_GROUP and event.reason == REASON_UNMANAGED
            for event in failures
        ))

    def test_removal_is_audited_and_leaves_other_access(self):
        user = make_user()
        call_command(
            "grant_business_admin",
            email=user.email,
            username=user.username,
            stdout=StringIO(),
        )
        user.groups.add(Group.objects.get(name="recorder"))
        remove_business_administrator(user)
        user.refresh_from_db()
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertTrue(user.is_active)
        self.assertEqual(list(user.groups.values_list("name", flat=True)), ["recorder"])
        direct = {
            f"{perm.content_type.app_label}.{perm.codename}"
            for perm in user.user_permissions.select_related("content_type")
        }
        self.assertTrue(set(BUSINESS_ADMIN_DIRECT_PERMISSIONS).isdisjoint(direct))
        removal = RoleAssignmentEvent.objects.get(action="remove", succeeded=True)
        self.assertEqual(removal.group_name, BUSINESS_ADMINISTRATOR_GROUP)
        self.assertEqual(removal.reason, REASON_OK)
        self.assertEqual(removal.actor, user)
        self.assertEqual(removal.account, user)

    def test_module_permissions_open_administrator_workflows_only(self):
        admin_user = make_user()
        call_command(
            "grant_business_admin",
            email=admin_user.email,
            username=admin_user.username,
            stdout=StringIO(),
        )
        admin_user = type(admin_user).objects.get(pk=admin_user.pk)
        for label in (
            "Finance.view_account",
            "Finance.add_journalentry",
            "Finance.post_journal",
            "Inventory.view_product",
            "Inventory.receive_stock",
            "Orders.view_salesorder",
            "Orders.approve_salesorder",
            "Purchase.view_supplier",
            "Purchase.change_supplier_bank",
            "Finance.view_executive_summary",
            "Payroll.approve_payroll_hr",
            "AP.approve_vendor_bill",
            "AR.send_invoice",
            "Assets.depreciate_asset",
            "auth.view_user",
            "Users.change_useronboarding",
            "Users.manage_user_roles",
        ):
            self.assertTrue(admin_user.has_perm(label), label)
        self.assertFalse(admin_user.has_perm("auth.change_user"))
        self.assertFalse(admin_user.has_perm("auth.change_group"))
        self.assertFalse(admin_user.is_superuser)

        client = client_for(admin_user)
        ordinary = client_for(make_user())
        for url in (
            "/api/finance/accounts/",
            "/api/inventory/products/",
            "/api/orders/sales/",
            "/api/purchase/suppliers/",
            "/api/reporting/executive-summary/",
            "/api/users/accounts/",
        ):
            self.assertEqual(client.get(url).status_code, 200, url)
            self.assertEqual(ordinary.get(url).status_code, 403, url)


class BusinessAdministratorInvitationTests(TestCase):
    def grant_administrator(self):
        administrator = make_user()
        call_command(
            "grant_business_admin",
            email=administrator.email,
            username=administrator.username,
            stdout=StringIO(),
        )
        return User.objects.get(pk=administrator.pk)

    def test_operational_roles_cannot_create_invitations(self):
        self.assertIn("Users.add_accountinvitation", FORBIDDEN_ROLE_LABELS)
        sync_managed_groups()
        for name, labels in BUNDLES.items():
            self.assertNotIn("Users.add_accountinvitation", labels)
            self.assertNotIn("Users.add_accountinvitation", group_labels(Group.objects.get(name=name)))
        administrator = group_labels(Group.objects.get(name=BUSINESS_ADMINISTRATOR_GROUP))
        self.assertIn("Users.add_accountinvitation", administrator)
        self.assertEqual(administrator, set(BUSINESS_ADMINISTRATOR_PERMISSIONS))

    def test_reverse_removes_only_invitation_creation(self):
        administrator = self.grant_administrator()
        group = Group.objects.get(name=BUSINESS_ADMINISTRATOR_GROUP)
        before = group_labels(group)
        self.assertIn("Users.add_accountinvitation", before)
        migration = importlib.import_module(
            "apps.Users.migrations.0008_business_administrator_invitation_create"
        )
        migration.remove_invitation_creation(django.apps.apps, None)
        group.refresh_from_db()
        administrator.refresh_from_db()
        after = group_labels(group)
        self.assertNotIn("Users.add_accountinvitation", after)
        self.assertEqual(after, before - {"Users.add_accountinvitation"})
        self.assertTrue(Group.objects.filter(pk=group.pk, name=BUSINESS_ADMINISTRATOR_GROUP).exists())
        self.assertEqual(list(administrator.groups.values_list("name", flat=True)), [BUSINESS_ADMINISTRATOR_GROUP])
        self.assertFalse(administrator.is_superuser)
        self.assertFalse(administrator.groups.filter(name__in=BUNDLES).exists())

    def test_creation_stays_pending_until_approval_and_login(self):
        administrator = self.grant_administrator()
        self.assertTrue(administrator.has_perm("Users.add_accountinvitation"))
        self.assertFalse(administrator.is_superuser)
        self.assertFalse(administrator.groups.filter(name__in=BUNDLES).exists())

        with firebase_tokens({"hire": claims("uid-hire", "hire@example.com")}):
            waiting = exchange("hire")
        self.assertEqual(waiting.status_code, 403)
        self.assertEqual(waiting.data["status"], "pending_approval")
        assert_no_tokens(self, waiting)
        target = User.objects.get(username="uid-hire")
        self.assertFalse(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.PENDING_APPROVAL)

        client = Client()
        client.force_login(administrator)
        opened = client.get("/admin/Users/accountinvitation/add/")
        self.assertEqual(opened.status_code, 200)
        expires = timezone.localtime(timezone.now() + timedelta(days=10))
        created = client.post(
            "/admin/Users/accountinvitation/add/",
            {
                "email": "hire@example.com",
                "expires_at_0": expires.date().isoformat(),
                "expires_at_1": expires.strftime("%H:%M:%S"),
            },
        )
        self.assertEqual(created.status_code, 302, created.content[:500])
        invitation = AccountInvitation.objects.get()
        self.assertEqual(invitation.email, "hire@example.com")
        self.assertEqual(invitation.status, AccountInvitation.Status.PENDING)
        self.assertEqual(invitation.issued_by, administrator)
        self.assertIsNone(invitation.approved_by)
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.PENDING_APPROVAL)
        self.assertEqual(target.groups.count(), 0)
        self.assertFalse(target.is_superuser)

        with firebase_tokens({"hire": claims("uid-hire", "hire@example.com")}):
            still_waiting = exchange("hire")
        self.assertEqual(still_waiting.status_code, 403)
        self.assertEqual(still_waiting.data["status"], "pending_approval")
        assert_no_tokens(self, still_waiting)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.PENDING)

        own = AccountInvitation.objects.create(
            email=administrator.email.upper(),
            issued_by=administrator,
            expires_at=timezone.now() + timedelta(days=7),
        )
        with self.assertRaises(ValidationError):
            own.approve(administrator)
        own.refresh_from_db()
        self.assertEqual(own.status, AccountInvitation.Status.PENDING)

        admin = AccountInvitationAdmin(AccountInvitation, AdminSite())
        approve_invitations(
            admin,
            message_request(administrator),
            AccountInvitation.objects.filter(pk=invitation.pk),
        )
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)
        self.assertEqual(invitation.approved_by, administrator)
        target.refresh_from_db()
        self.assertFalse(target.is_active)

        with firebase_tokens({"hire": claims("uid-hire", "hire@example.com")}):
            activated = exchange("hire")
        self.assertEqual(activated.status_code, 200)
        self.assertEqual(activated.data["status"], "active")
        self.assertTrue(activated.data["access"])
        self.assertNotIn("refresh", activated.data)
        target.refresh_from_db()
        invitation.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.ACTIVE)
        self.assertFalse(target.is_staff)
        self.assertFalse(target.is_superuser)
        self.assertFalse(target.groups.filter(name__in=BUNDLES).exists())
        self.assertEqual(target.user_permissions.count(), 0)
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, target)
