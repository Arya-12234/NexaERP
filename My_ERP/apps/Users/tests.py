import importlib
import inspect
import itertools
import threading
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, close_old_connections, connection, migrations, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from firebase_admin.auth import CertificateFetchError, ExpiredIdTokenError, InvalidIdTokenError, RevokedIdTokenError
from django.urls import path
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import AccessToken

from apps.Users.admin import (
    AccountInvitationAdmin,
    NexaUserAdmin,
    UserOnboardingAdmin,
    approve_invitations,
)
from apps.Users.identity import exchange_identity
from apps.Users.models import AccountInvitation, UserOnboarding

from apps.AP.models import Bill, Payment, PaymentAllocation, Vendor
from apps.AR.models import Customer, Invoice, Receipt, ReceiptAllocation
from apps.Finance.models import Account, JournalEntry, JournalLine
from apps.Payroll.models import Employee, PayrollRun, Payslip
from apps.Users.permissions import (
    BUNDLES,
    BUSINESS_ADMINISTRATOR_GROUP,
    BUSINESS_ADMINISTRATOR_PERMISSIONS,
    CUSTOM_PERMISSIONS,
    NexaAuthPhaseMixin,
    PERMISSION_TARGETS,
    SEEDED_PERMISSION_PREFIX,
)

_users = itertools.count(1)


def make_user(*, superuser=False):
    number = next(_users)
    username = f"nexa{number}"
    email = f"{username}@example.com"
    if superuser:
        return User.objects.create_superuser(username=username, email=email, password="test-pass-123")
    return User.objects.create_user(username=username, email=email, password="test-pass-123")


def grant(user, *labels):
    rows = []
    for label in labels:
        app_label, model = PERMISSION_TARGETS[label]
        codename = label.split(".", 1)[1]
        content_type = ContentType.objects.get(app_label=app_label, model=model)
        rows.append(Permission.objects.get(content_type=content_type, codename=codename))
    user.user_permissions.add(*rows)
    return User.objects.get(pk=user.pk)


def call(client, method, url):
    action = getattr(client, method)
    if method in ("get", "delete", "head"):
        return action(url)
    return action(url, {}, format="json")


def tracked_state():
    return {
        "vendors": Vendor.objects.count(),
        "bills": Bill.objects.count(),
        "payments": Payment.objects.count(),
        "payment_allocations": PaymentAllocation.objects.count(),
        "customers": Customer.objects.count(),
        "invoices": Invoice.objects.count(),
        "receipts": Receipt.objects.count(),
        "receipt_allocations": ReceiptAllocation.objects.count(),
        "accounts": Account.objects.count(),
        "journals": JournalEntry.objects.count(),
        "journal_lines": JournalLine.objects.count(),
        "employees": Employee.objects.count(),
        "payroll_runs": PayrollRun.objects.count(),
        "payslips": Payslip.objects.count(),
    }


def assignment_pairs():
    pairs = []
    for user in User.objects.all():
        pairs.extend((user.pk, perm.pk) for perm in user.user_permissions.all())
    return sorted(pairs)


def unrelated_permission(required):
    if required != ("AP.view_vendor",):
        return ("AP.view_vendor",)
    return ("AR.view_customer",)


def assert_protected(testcase, method, url, required):
    """Anonymous, wrong permission, exact permission, and superuser for one route."""
    before = tracked_state()

    anonymous = call(APIClient(), method, url)
    testcase.assertEqual(anonymous.status_code, 401, getattr(anonymous, "data", anonymous.content))
    testcase.assertEqual(anonymous["X-Nexa-Auth-Phase"], "before-handler")

    wrong = grant(make_user(), *unrelated_permission(required))
    denied = APIClient()
    denied.force_authenticate(user=wrong)
    denied_response = call(denied, method, url)
    testcase.assertEqual(denied_response.status_code, 403, getattr(denied_response, "data", None))
    testcase.assertNotIn("X-Nexa-Auth-Phase", denied_response)

    if len(required) > 1:
        partial = grant(make_user(), required[0])
        partial_client = APIClient()
        partial_client.force_authenticate(user=partial)
        partial_response = call(partial_client, method, url)
        testcase.assertEqual(partial_response.status_code, 403)
        testcase.assertNotIn("X-Nexa-Auth-Phase", partial_response)

    allowed = grant(make_user(), *required)
    allowed_client = APIClient()
    allowed_client.force_authenticate(user=allowed)
    allowed_response = call(allowed_client, method, url)
    testcase.assertNotIn(
        allowed_response.status_code,
        (401, 403),
        getattr(allowed_response, "data", allowed_response.content),
    )

    superuser = make_user(superuser=True)
    super_client = APIClient()
    super_client.force_authenticate(user=superuser)
    super_response = call(super_client, method, url)
    testcase.assertNotIn(
        super_response.status_code,
        (401, 403),
        getattr(super_response, "data", super_response.content),
    )
    testcase.assertEqual(tracked_state(), before)
    return allowed_response, super_response


class PhaseAfterWriteView(NexaAuthPhaseMixin, APIView):
    permission_classes = []

    def post(self, request):
        User.objects.create(username="written-before-auth-failure")
        raise AuthenticationFailed("inside handler")


urlpatterns = [
    path("phase-after-write/", PhaseAfterWriteView.as_view()),
]


class PermissionMigrationTests(TransactionTestCase):
    serialized_rollback = True
    def test_seeded_permissions_have_no_assignments(self):
        self.assertFalse(User.objects.exists())
        for app_label, model, codename in CUSTOM_PERMISSIONS:
            perm = Permission.objects.get(
                content_type__app_label=app_label,
                content_type__model=model,
                codename=codename,
            )
            self.assertEqual(perm.name, f"{SEEDED_PERMISSION_PREFIX}{codename}")
            self.assertFalse(perm.user_set.exists())
            label = f"{app_label}.{codename}"
            bundled_names = {name for name, labels in BUNDLES.items() if label in labels}
            if label in BUSINESS_ADMINISTRATOR_PERMISSIONS:
                bundled_names.add(BUSINESS_ADMINISTRATOR_GROUP)
            self.assertEqual(
                set(perm.group_set.values_list("name", flat=True)),
                bundled_names,
            )

    def test_dependencies_match_installed_migration_names(self):
        migration = MigrationLoader(connection, replace_migrations=False).get_migration(
            "Users", "0001_seed_custom_permissions"
        )
        self.assertEqual(
            list(migration.dependencies),
            [
                ("contenttypes", "0002_remove_content_type_name"),
                ("auth", "0012_alter_user_first_name_max_length"),
                ("Finance", "0001_initial"),
                ("AP", "0001_initial"),
                ("AR", "0001_initial"),
                ("Payroll", "0002_rename_posted_at_payrollrun_finance_approved_at_and_more"),
                ("Inventory", "0001_initial"),
                ("Orders", "0001_initial"),
                ("Purchase", "0001_initial"),
                ("Assets", "0001_initial"),
            ],
        )
        self.assertIs(migration.operations[0].reverse_code, migrations.RunPython.noop)
        migration_module = importlib.import_module(
            "apps.Users.migrations.0001_seed_custom_permissions"
        )
        self.assertIs(migration.operations[0].code, migration_module.seed_custom_permissions)
        self.assertNotIn("apps.Users.permissions", inspect.getsource(migration_module))
        source_before_seed = inspect.getsource(migration_module).split("def seed_custom_permissions", 1)[0]
        self.assertNotIn("seed_custom_permissions", source_before_seed)
        self.assertEqual(migration_module.CUSTOM_PERMISSIONS, CUSTOM_PERMISSIONS)
        self.assertEqual(migration_module.PERMISSION_NAME_PREFIX, SEEDED_PERMISSION_PREFIX)

    def test_existing_permission_name_and_assignment_are_not_changed(self):
        perm = Permission.objects.get(content_type__app_label="AP", codename="submit_vendor_bill")
        perm.name = "already-present"
        perm.save(update_fields=["name"])
        user = make_user()
        user.user_permissions.add(perm)
        before_pairs = assignment_pairs()

        class Editor:
            class connection:
                alias = "default"

        from django.apps import apps
        import apps.Users.permissions as live_permissions
        migration_module = importlib.import_module(
            "apps.Users.migrations.0001_seed_custom_permissions"
        )
        with patch.object(
            live_permissions,
            "seed_custom_permissions",
            side_effect=AssertionError("live seed_custom_permissions was called"),
        ), patch.object(
            live_permissions,
            "CUSTOM_PERMISSIONS",
            (("AP", "bill", "not_in_frozen_catalogue"),),
        ):
            migration_module.seed_custom_permissions(apps, Editor())
        perm.refresh_from_db()
        user = User.objects.get(pk=user.pk)
        self.assertEqual(perm.name, "already-present")
        self.assertTrue(user.user_permissions.filter(pk=perm.pk).exists())
        self.assertEqual(assignment_pairs(), before_pairs)
        self.assertFalse(Permission.objects.filter(codename="not_in_frozen_catalogue").exists())

    def test_reapply_recreates_missing_rows_without_calling_live_seed(self):
        kept = Permission.objects.get(
            content_type__app_label="AP",
            content_type__model="bill",
            codename="submit_vendor_bill",
        )
        kept.name = "already-present"
        kept.save(update_fields=["name"])
        user = make_user()
        user.user_permissions.add(kept)

        removed = Permission.objects.get(
            content_type__app_label="Finance",
            content_type__model="journalentry",
            codename="void_journal",
        )
        journal_type_id = removed.content_type_id
        removed.delete()

        ContentType.objects.get(app_label="Inventory", model="category").delete()
        self.assertFalse(ContentType.objects.filter(app_label="Inventory", model="category").exists())

        import apps.Users.permissions as live_permissions
        try:
            with patch.object(
                live_permissions,
                "seed_custom_permissions",
                side_effect=AssertionError("live seed_custom_permissions was called"),
            ), patch.object(
                live_permissions,
                "CUSTOM_PERMISSIONS",
                (("Inventory", "category", "not_in_frozen_catalogue"),),
            ):
                MigrationExecutor(connection).migrate([("Users", None)])
                MigrationExecutor(connection).migrate([("Users", "0001_seed_custom_permissions")])

            recreated = Permission.objects.get(content_type_id=journal_type_id, codename="void_journal")
            self.assertEqual(recreated.name, f"{SEEDED_PERMISSION_PREFIX}void_journal")
            self.assertFalse(recreated.user_set.exists())
            self.assertFalse(recreated.group_set.exists())

            category_type = ContentType.objects.get(app_label="Inventory", model="category")
            for action in ("add", "change", "delete", "view"):
                default_perm = Permission.objects.get(
                    content_type=category_type,
                    codename=f"{action}_category",
                )
                self.assertFalse(default_perm.user_set.exists())
                self.assertFalse(default_perm.group_set.exists())

            kept.refresh_from_db()
            self.assertEqual(kept.name, "already-present")
            self.assertTrue(User.objects.get(pk=user.pk).user_permissions.filter(pk=kept.pk).exists())
            self.assertFalse(Permission.objects.filter(codename="not_in_frozen_catalogue").exists())
        finally:
            MigrationExecutor(connection).migrate([("Users", "0002_add_supplier_bank_write_permission")])

    def test_reverse_deletes_no_permission_rows_or_assignments(self):
        perm = Permission.objects.get(content_type__app_label="Payroll", codename="mark_payroll_paid")
        user = make_user()
        user.user_permissions.add(perm)
        permission_count = Permission.objects.count()
        saved_name = perm.name

        executor = MigrationExecutor(connection)
        try:
            executor.migrate([("Users", None)])
            perm.refresh_from_db()
            self.assertEqual(Permission.objects.count(), permission_count)
            self.assertEqual(perm.name, saved_name)
            self.assertTrue(User.objects.get(pk=user.pk).user_permissions.filter(pk=perm.pk).exists())
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) FROM django_migrations WHERE app = %s AND name = %s",
                    ["Users", "0001_seed_custom_permissions"],
                )
                self.assertEqual(cursor.fetchone()[0], 0)
                cursor.execute(
                    "SELECT COUNT(*) FROM django_migrations WHERE app = %s AND name = %s",
                    ["Users", "0002_add_supplier_bank_write_permission"],
                )
                self.assertEqual(cursor.fetchone()[0], 0)
        finally:
            MigrationExecutor(connection).migrate([("Users", "0002_add_supplier_bank_write_permission")])

        perm.refresh_from_db()
        self.assertEqual(Permission.objects.filter(pk=perm.pk).count(), 1)
        self.assertEqual(perm.name, saved_name)
        self.assertTrue(User.objects.get(pk=user.pk).user_permissions.filter(pk=perm.pk).exists())


class SupplierBankWriteMigrationTests(TransactionTestCase):
    serialized_rollback = True

    def forward(self):
        migration = importlib.import_module(
            "apps.Users.migrations.0002_add_supplier_bank_write_permission"
        )

        class Editor:
            class connection:
                alias = "default"

        from django.apps import apps
        migration.add_supplier_bank_write_permission(apps, Editor())

    def bank_permission(self):
        return Permission.objects.get(
            content_type__app_label="Purchase",
            content_type__model="supplier",
            codename="change_supplier_bank",
        )

    def test_migration_depends_only_on_users_0001_and_reverses_as_noop(self):
        migration = MigrationLoader(connection, replace_migrations=False).get_migration(
            "Users", "0002_add_supplier_bank_write_permission"
        )
        self.assertEqual(list(migration.dependencies), [("Users", "0001_seed_custom_permissions")])
        self.assertIs(migration.operations[0].reverse_code, migrations.RunPython.noop)
        migration_module = importlib.import_module(
            "apps.Users.migrations.0002_add_supplier_bank_write_permission"
        )
        self.assertIs(migration.operations[0].code, migration_module.add_supplier_bank_write_permission)
        self.assertNotIn("apps.Users.permissions", inspect.getsource(migration_module))
        self.assertNotIn("SEEDED_PERMISSION_PREFIX", inspect.getsource(migration_module))
        self.assertEqual(migration_module.PERMISSION_NAME_PREFIX, "NexaERP users.0001:")

    def test_absent_permission_is_created_without_touching_other_rows(self):
        existing = self.bank_permission()
        existing_pk = existing.pk
        others = list(
            Permission.objects.exclude(pk=existing_pk).order_by("pk").values_list(
                "pk", "content_type_id", "codename", "name"
            )
        )
        existing.delete()
        self.forward()
        created = self.bank_permission()
        self.assertEqual(created.name, "NexaERP users.0001:change_supplier_bank")
        self.assertEqual(created.content_type.app_label, "Purchase")
        self.assertEqual(created.content_type.model, "supplier")
        self.assertFalse(created.user_set.exists())
        self.assertFalse(created.group_set.exists())
        self.assertEqual(Permission.objects.filter(codename="change_supplier_bank").count(), 1)
        self.assertEqual(
            list(Permission.objects.exclude(pk=created.pk).order_by("pk").values_list(
                "pk", "content_type_id", "codename", "name"
            )),
            others,
        )

    def test_existing_permission_name_and_assignments_stay_unchanged(self):
        perm = self.bank_permission()
        perm.name = "already-present"
        perm.save(update_fields=["name"])
        user = make_user()
        group = Group.objects.create(name="bank-writers")
        user.user_permissions.add(perm)
        group.permissions.add(perm)
        before = list(Permission.objects.order_by("pk").values_list("pk", "content_type_id", "codename", "name"))
        self.forward()
        perm.refresh_from_db()
        self.assertEqual(perm.name, "already-present")
        self.assertEqual(Permission.objects.filter(codename="change_supplier_bank").count(), 1)
        self.assertTrue(User.objects.get(pk=user.pk).user_permissions.filter(pk=perm.pk).exists())
        self.assertTrue(Group.objects.get(pk=group.pk).permissions.filter(pk=perm.pk).exists())
        self.assertEqual(
            list(Permission.objects.order_by("pk").values_list("pk", "content_type_id", "codename", "name")),
            before,
        )

    def test_reverse_deletes_no_supplier_bank_permission_or_assignment(self):
        perm = self.bank_permission()
        user = make_user()
        group = Group.objects.create(name="bank-readers")
        user.user_permissions.add(perm)
        group.permissions.add(perm)
        saved_name = perm.name
        permission_count = Permission.objects.count()
        executor = MigrationExecutor(connection)
        try:
            executor.migrate([("Users", "0001_seed_custom_permissions")])
            perm.refresh_from_db()
            self.assertEqual(perm.name, saved_name)
            self.assertEqual(Permission.objects.count(), permission_count)
            self.assertTrue(User.objects.get(pk=user.pk).user_permissions.filter(pk=perm.pk).exists())
            self.assertTrue(Group.objects.get(pk=group.pk).permissions.filter(pk=perm.pk).exists())
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT COUNT(*) FROM django_migrations WHERE app = %s AND name = %s",
                    ["Users", "0002_add_supplier_bank_write_permission"],
                )
                self.assertEqual(cursor.fetchone()[0], 0)
        finally:
            MigrationExecutor(connection).migrate([("Users", "0002_add_supplier_bank_write_permission")])
        perm.refresh_from_db()
        self.assertEqual(perm.name, saved_name)
        self.assertTrue(User.objects.get(pk=user.pk).user_permissions.filter(pk=perm.pk).exists())
        self.assertTrue(Group.objects.get(pk=group.pk).permissions.filter(pk=perm.pk).exists())

    def test_missing_supplier_content_type_fails_without_creating_a_permission(self):
        from django.contrib.contenttypes.models import ContentType as LiveContentType
        migration = importlib.import_module(
            "apps.Users.migrations.0002_add_supplier_bank_write_permission"
        )

        class MissingContentType:
            class DoesNotExist(LookupError):
                pass

            class objects:
                @staticmethod
                def using(alias):
                    return MissingContentType.objects

                @staticmethod
                def get(**kwargs):
                    raise MissingContentType.DoesNotExist(kwargs)

        class Apps:
            @staticmethod
            def get_model(app_label, model_name):
                if app_label == "contenttypes" and model_name == "ContentType":
                    return MissingContentType
                raise AssertionError(f"Unexpected model lookup {app_label}.{model_name}")

        class Editor:
            class connection:
                alias = "default"

        before = Permission.objects.count()
        with self.assertRaisesMessage(LookupError, "app_label='Purchase', model='supplier'"):
            migration.add_supplier_bank_write_permission(Apps(), Editor())
        self.assertEqual(Permission.objects.count(), before)
        self.assertTrue(LiveContentType.objects.filter(app_label="Purchase", model="supplier").exists())

    def test_created_name_ignores_live_permission_prefix(self):
        import apps.Users.permissions as live_permissions

        self.bank_permission().delete()
        with patch.object(live_permissions, "SEEDED_PERMISSION_PREFIX", "changed-live-prefix:"):
            self.forward()
        created = self.bank_permission()
        self.assertEqual(created.name, "NexaERP users.0001:change_supplier_bank")
        self.assertFalse(created.user_set.exists())
        self.assertFalse(created.group_set.exists())


class GrantAccessTests(TestCase):
    def assert_no_assignment_change(self, **kwargs):
        before = assignment_pairs()
        with self.assertRaises(CommandError):
            call_command("grant_access", stdout=StringIO(), stderr=StringIO(), **kwargs)
        self.assertEqual(assignment_pairs(), before)

    def test_grant_show_and_revoke_one_permission(self):
        user = User.objects.create_user(username="ada", email="ada@example.com", password="test-pass-123")
        output = StringIO()
        call_command(
            "grant_access",
            email="ada@example.com",
            username="ada",
            permission="AP.add_payment",
            stdout=output,
        )
        self.assertIn("before ", output.getvalue())
        self.assertIn("after ", output.getvalue())
        self.assertTrue(user.user_permissions.filter(codename="add_payment").exists())

        shown = StringIO()
        call_command("grant_access", email="ada@example.com", username="ada", show=True, stdout=shown)
        self.assertIn("show made no changes", shown.getvalue())
        self.assertEqual(user.user_permissions.count(), 1)

        call_command(
            "grant_access",
            email="ada@example.com",
            username="ada",
            permission="AP.add_payment",
            revoke=True,
            stdout=StringIO(),
        )
        self.assertFalse(User.objects.get(pk=user.pk).user_permissions.exists())

    def test_bundle_grants_only_its_permissions(self):
        user = User.objects.create_user(username="recorder", email="recorder@example.com", password="test-pass-123")
        call_command(
            "grant_access",
            email="recorder@example.com",
            username="recorder",
            bundle="recorder",
            stdout=StringIO(),
        )
        labels = {
            f"{perm.content_type.app_label}.{perm.codename}"
            for perm in user.user_permissions.select_related("content_type")
        }
        self.assertIn("AP.add_payment", labels)
        self.assertIn("AR.add_receipt", labels)
        self.assertNotIn("AP.approve_vendor_bill", labels)
        self.assertNotIn("AP.view_vendor_bank", labels)
        self.assertNotIn("Payroll.download_payment_file", labels)

    def test_rejected_commands_assign_nothing(self):
        User.objects.create_user(username="ada", email="ada@example.com", password="test-pass-123")
        User.objects.create_user(username="one", email="shared@example.com", password="test-pass-123")
        User.objects.create_user(username="two", email="shared@example.com", password="test-pass-123")

        rejected = [
            {"email": "missing@example.com", "username": "missing", "permission": "AP.add_payment"},
            {"email": "ada@example.com", "username": "not-ada", "permission": "AP.add_payment"},
            {"email": "shared@example.com", "username": "one", "permission": "AP.add_payment"},
            {"email": "ada@example.com", "username": "ada", "permission": "AP.not_a_permission"},
            {"email": "ada@example.com", "username": "ada", "permission": "auth.add_user"},
            {"email": "ada@example.com", "username": "ada", "permission": "AP.*"},
            {"email": "ada@example.com", "username": "ada", "permission": "*"},
            {"email": "*@example.com", "username": "ada", "permission": "AP.add_payment"},
            {"email": "ada@example.com", "username": "*", "permission": "AP.add_payment"},
            {"email": "ada@example.com", "username": "ada", "bundle": "everyone"},
            {"email": "ada@example.com", "username": "ada", "bundle": "*"},
            {"email": "ada@example.com", "username": "ada", "permission": "AP.add_payment", "bundle": "recorder"},
            {"email": "ada@example.com", "username": "ada"},
            {"email": "ada@example.com", "username": "ada", "permission": "AP.add_payment", "show": True},
            {"email": "   ", "username": "ada", "permission": "AP.add_payment"},
        ]
        for kwargs in rejected:
            with self.subTest(kwargs=kwargs):
                self.assert_no_assignment_change(**kwargs)


class AuthenticationPhaseTests(TestCase):
    def test_firebase_login_without_token_is_400_without_marker(self):
        response = APIClient().post("/api/users/firebase-login/", {}, format="json")
        self.assertEqual(response.status_code, 400)
        self.assertNotIn("X-Nexa-Auth-Phase", response)

    def test_invalid_and_expired_tokens_are_pre_handler(self):
        user = make_user()
        invalid = APIClient()
        invalid.credentials(HTTP_AUTHORIZATION="Bearer not-a-token")
        invalid_response = invalid.post("/api/ap/bills/999999/pay/", {"amount": "10.00"}, format="json")
        self.assertEqual(invalid_response.status_code, 401)
        self.assertEqual(invalid_response["X-Nexa-Auth-Phase"], "before-handler")

        expired = AccessToken.for_user(user)
        expired.set_exp(lifetime=timedelta(seconds=-30))
        expired_client = APIClient()
        expired_client.credentials(HTTP_AUTHORIZATION=f"Bearer {expired}")
        expired_response = expired_client.post("/api/ap/bills/999999/pay/", {"amount": "10.00"}, format="json")
        self.assertEqual(expired_response.status_code, 401)
        self.assertEqual(expired_response["X-Nexa-Auth-Phase"], "before-handler")
        self.assertEqual(Payment.objects.count(), 0)

    @override_settings(ROOT_URLCONF="apps.Users.tests")
    def test_authentication_failure_inside_handler_has_no_marker(self):
        response = APIClient().post("/phase-after-write/", {}, format="json")
        self.assertEqual(response.status_code, 401)
        self.assertNotIn("X-Nexa-Auth-Phase", response)
        self.assertTrue(User.objects.filter(username="written-before-auth-failure").exists())


class _RevocationNotChecked(BaseException):
    """Raised by the Firebase fake when revocation checking is turned off.

    This is a BaseException so the authentication backend cannot turn it into
    an ordinary unavailable response.
    """


def firebase_tokens(mapping):
    def verify(token, check_revoked=False, clock_skew_seconds=0):
        if check_revoked is not True:
            raise _RevocationNotChecked(token)
        result = mapping[token]
        if isinstance(result, Exception):
            raise result
        return result

    return patch("apps.Users.backends.auth.verify_id_token", side_effect=verify)


def exchange(token, **extra):
    payload = {"firebase_token": token, **extra}
    return APIClient().post("/api/users/firebase-login/", payload, format="json")


def assert_no_tokens(test, response):
    test.assertNotIn("access", response.data)
    test.assertNotIn("refresh", response.data)
    test.assertNotIn("eyJ", str(response.data))


def access_snapshot(user):
    user = User.objects.get(pk=user.pk)
    return {
        "is_active": user.is_active,
        "is_staff": user.is_staff,
        "is_superuser": user.is_superuser,
        "email": user.email,
        "username": user.username,
        "groups": set(user.groups.values_list("pk", flat=True)),
        "permissions": set(user.user_permissions.values_list("pk", flat=True)),
    }


def users_permission(codename):
    return Permission.objects.get(content_type__app_label="Users", codename=codename)


def make_officer(*codenames):
    officer = make_user()
    officer.is_staff = True
    officer.is_active = True
    officer.save(update_fields=["is_staff", "is_active"])
    if codenames:
        officer.user_permissions.add(*(users_permission(codename) for codename in codenames))
    return User.objects.get(pk=officer.pk)


def make_invitation(email, officer, *, expires_at=None):
    return AccountInvitation.objects.create(
        email=email,
        issued_by=officer,
        expires_at=expires_at or (timezone.now() + timedelta(days=7)),
    )


def message_request(user):
    request = RequestFactory().post("/admin/Users/accountinvitation/")
    request.user = user
    request.session = {}
    request._messages = FallbackStorage(request)
    return request


def claims(uid, email=None, verified=True):
    token = {"uid": uid, "email_verified": verified}
    if email is not None:
        token["email"] = email
    return token


class AccountOnboardingTests(TestCase):
    def test_authentication_configuration_is_unchanged(self):
        from django.conf import settings

        self.assertEqual(settings.AUTH_USER_MODEL, "auth.User")
        self.assertEqual(
            list(settings.AUTHENTICATION_BACKENDS),
            [
                "apps.Users.backends.FirebaseAuthBackend",
                "django.contrib.auth.backends.ModelBackend",
            ],
        )
        self.assertEqual(
            settings.REST_FRAMEWORK["DEFAULT_AUTHENTICATION_CLASSES"],
            ("apps.Users.session.NexaJWTAuthentication",),
        )
        self.assertIsNone(getattr(settings, "SIMPLE_JWT", None))

    def test_model_backend_still_rejects_an_inactive_password_login(self):
        user = make_user()
        self.assertTrue(APIClient().login(username=user.username, password="test-pass-123"))
        user.is_active = False
        user.save(update_fields=["is_active"])
        self.assertFalse(APIClient().login(username=user.username, password="test-pass-123"))

    def test_unverified_registration_stays_pending_without_a_token(self):
        with firebase_tokens({"new-user": claims("uid-new", "New.Person@Example.com", verified=False)}):
            response = exchange("new-user", is_staff=True, is_superuser=True)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "pending_email_verification")
        assert_no_tokens(self, response)
        user = User.objects.get(username="uid-new")
        self.assertEqual(user.email, "new.person@example.com")
        self.assertFalse(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.groups.count(), 0)
        self.assertEqual(user.user_permissions.count(), 0)
        self.assertEqual(user.onboarding.state, UserOnboarding.State.PENDING_EMAIL)
        self.assertFalse(user.onboarding.email_verified)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(AccountInvitation.objects.count(), 0)

    def test_verified_registration_without_approval_stays_pending(self):
        with firebase_tokens({"verified": claims("uid-verified", "verified@example.com")}):
            response = exchange("verified")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "pending_approval")
        assert_no_tokens(self, response)
        user = User.objects.get(username="uid-verified")
        self.assertFalse(user.is_active)
        self.assertEqual(user.onboarding.state, UserOnboarding.State.PENDING_APPROVAL)
        self.assertTrue(user.onboarding.email_verified)
        self.assertEqual(user.user_permissions.count(), 0)

    def test_invitation_approved_before_registration_activates_without_permissions(self):
        officer = make_officer("change_accountinvitation")
        officer_before = access_snapshot(officer)
        invitation = make_invitation("New.User@Example.COM", officer)
        self.assertEqual(invitation.email, "new.user@example.com")
        invitation.approve(officer)
        self.assertEqual(invitation.approved_by, officer)
        self.assertIsNotNone(invitation.approved_at)
        self.assertFalse(User.objects.filter(email="new.user@example.com").exists())

        with firebase_tokens({"join": claims("uid-join", "new.user@example.com")}):
            response = exchange("join")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "active")
        self.assertEqual(response.data["email"], "new.user@example.com")
        self.assertTrue(response.data["access"])
        self.assertNotIn("refresh", response.data)
        user = User.objects.get(username="uid-join")
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.groups.count(), 0)
        self.assertEqual(user.user_permissions.count(), 0)
        self.assertFalse(user.has_perm("Finance.post_journal"))
        self.assertEqual(user.onboarding.state, UserOnboarding.State.ACTIVE)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, user)
        self.assertIsNotNone(invitation.consumed_at)
        self.assertEqual(access_snapshot(officer), officer_before)

    def test_verification_after_approval_then_consumes_the_invitation(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("later@example.com", officer)
        invitation.approve(officer)
        with firebase_tokens({"later": claims("uid-later", "later@example.com", verified=False)}):
            pending = exchange("later")
        self.assertEqual(pending.status_code, 403)
        self.assertEqual(pending.data["status"], "pending_email_verification")
        assert_no_tokens(self, pending)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)
        user = User.objects.get(username="uid-later")
        self.assertFalse(user.is_active)

        with firebase_tokens({"later": claims("uid-later", "later@example.com", verified=True)}):
            active = exchange("later")
        self.assertEqual(active.status_code, 200)
        self.assertEqual(active.data["status"], "active")
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, user)

    def test_existing_active_user_keeps_access_and_is_not_relinked(self):
        user = make_user()
        user.username = "uid-active"
        user.email = "old@example.com"
        user.save(update_fields=["username", "email"])
        user = grant(user, "Finance.post_journal")
        group = Group.objects.create(name="existing-ledger")
        user.groups.add(group)
        before = access_snapshot(user)
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("other@example.com", officer)
        invitation.approve(officer)

        with firebase_tokens({
            "active": claims("uid-active", "other@example.com", verified=True),
            "still-active": claims("uid-active", "old@example.com", verified=False),
        }):
            changed_email = exchange("active")
            unverified_again = exchange("still-active")
        self.assertEqual(changed_email.status_code, 200)
        self.assertEqual(changed_email.data["email"], "old@example.com")
        self.assertTrue(changed_email.data["access"])
        self.assertEqual(unverified_again.status_code, 200)
        self.assertEqual(access_snapshot(user), before)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)
        self.assertIsNone(invitation.consumed_by)

    def test_existing_inactive_account_is_not_reactivated_by_an_invitation(self):
        user = make_user()
        user.username = "uid-disabled"
        user.email = "person@example.com"
        user.is_active = False
        user.save(update_fields=["username", "email", "is_active"])
        officer = make_officer("change_accountinvitation", "change_useronboarding")
        invitation = make_invitation("person@example.com", officer)
        invitation.approve(officer)
        with firebase_tokens({"disabled": claims("uid-disabled", "person@example.com")}):
            response = exchange("disabled")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "inactive")
        assert_no_tokens(self, response)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertEqual(user.onboarding.state, UserOnboarding.State.SUSPENDED)
        self.assertTrue(user.onboarding.email_verified)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)

        user.onboarding.return_to_approval(officer)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        self.assertEqual(user.onboarding.state, UserOnboarding.State.PENDING_APPROVAL)
        with firebase_tokens({"disabled": claims("uid-disabled", "person@example.com")}):
            activated = exchange("disabled")
        self.assertEqual(activated.status_code, 200)
        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertEqual(user.user_permissions.count(), 0)
        self.assertFalse(user.is_staff)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, user)

    def test_invalid_expired_and_incomplete_tokens_issue_nothing(self):
        secret = "raw-firebase-token-secret"
        existing = User.objects.count()
        with firebase_tokens({
            secret: InvalidIdTokenError(secret, cause=None),
            "expired-token-secret": ExpiredIdTokenError("expired-token-secret", cause=None),
            "blank-uid": claims("  ", "person@example.com"),
            "missing-email": claims("uid-missing-email", None),
        }):
            with self.assertLogs("django.security", level="WARNING") as captured:
                invalid = exchange(secret)
                expired = exchange("expired-token-secret")
            incomplete_uid = exchange("blank-uid")
            incomplete_email = exchange("missing-email")
        self.assertEqual(invalid.status_code, 401)
        self.assertEqual(invalid.data["status"], "invalid_token")
        self.assertEqual(expired.status_code, 401)
        self.assertEqual(expired.data["status"], "expired_token")
        self.assertEqual(incomplete_uid.status_code, 401)
        self.assertEqual(incomplete_email.status_code, 401)
        for response in (invalid, expired, incomplete_uid, incomplete_email):
            assert_no_tokens(self, response)
        logged = "\n".join(captured.output)
        self.assertNotIn(secret, logged)
        self.assertNotIn("expired-token-secret", logged)
        self.assertEqual(User.objects.count(), existing)

    def test_revoked_token_is_rejected_without_contacting_firebase_again(self):
        secret = "revoked-firebase-token-secret"
        with patch("apps.Users.backends.auth.verify_id_token", side_effect=RevokedIdTokenError(secret)) as verify:
            with self.assertLogs("django.security", level="WARNING") as captured:
                response = exchange(secret)
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.data["status"], "revoked_token")
        assert_no_tokens(self, response)
        self.assertEqual(verify.call_args.args[0], secret)
        self.assertIs(verify.call_args.kwargs["check_revoked"], True)
        self.assertNotIn(secret, "\n".join(captured.output))
        self.assertFalse(User.objects.exists())

    def test_verification_outage_does_not_log_the_token(self):
        secret = "unavailable-firebase-token-secret"
        with firebase_tokens({secret: CertificateFetchError(secret, cause=None)}):
            with self.assertLogs("django.security", level="ERROR") as captured:
                response = exchange(secret)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data, {"error": "Authentication service unavailable"})
        self.assertNotIn(secret, "\n".join(captured.output))
        self.assertFalse(User.objects.exists())

    def test_duplicate_email_does_not_link_or_create_a_second_account(self):
        existing = make_user()
        existing.username = "uid-existing"
        existing.email = "ada@example.com"
        existing.save(update_fields=["username", "email"])
        with firebase_tokens({"other": claims("uid-new", "Ada@Example.com")}):
            response = exchange("other")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["status"], "identity_conflict")
        assert_no_tokens(self, response)
        self.assertNotIn("ada@example.com", str(response.data).lower())
        existing.refresh_from_db()
        self.assertEqual(existing.username, "uid-existing")
        self.assertFalse(User.objects.filter(username="uid-new").exists())
        self.assertEqual(User.objects.filter(email__iexact="ada@example.com").count(), 1)

    def test_changed_email_cannot_inherit_another_invitation(self):
        user = make_user()
        user.username = "uid-pending"
        user.email = "old@example.com"
        user.is_active = False
        user.save(update_fields=["username", "email", "is_active"])
        UserOnboarding.objects.create(
            user=user,
            state=UserOnboarding.State.PENDING_APPROVAL,
            email_verified=True,
        )
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("stolen@example.com", officer)
        invitation.approve(officer)
        with firebase_tokens({"pending": claims("uid-pending", "stolen@example.com")}):
            response = exchange("pending")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["status"], "identity_conflict")
        assert_no_tokens(self, response)
        user.refresh_from_db()
        self.assertEqual(user.email, "old@example.com")
        self.assertEqual(user.username, "uid-pending")
        self.assertFalse(user.is_active)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)
        self.assertIsNone(invitation.consumed_by)

    def test_expired_invitation_is_not_consumed(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation(
            "late@example.com",
            officer,
            expires_at=timezone.now() + timedelta(days=1),
        )
        invitation.approve(officer)
        invitation.expires_at = timezone.now() - timedelta(minutes=1)
        invitation.save(update_fields=["expires_at"])
        with firebase_tokens({"late": claims("uid-late", "late@example.com")}):
            response = exchange("late")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.data["status"], "pending_approval")
        assert_no_tokens(self, response)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.APPROVED)
        self.assertIsNone(invitation.consumed_at)
        self.assertFalse(User.objects.get(username="uid-late").is_active)

    def test_expired_invitation_cannot_be_approved(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation(
            "old-invite@example.com",
            officer,
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        with self.assertRaises(ValidationError):
            invitation.approve(officer)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.PENDING)
        self.assertIsNone(invitation.approved_by)

    def test_consumed_invitation_cannot_be_reused(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("once@example.com", officer)
        invitation.approve(officer)
        with firebase_tokens({"once": claims("uid-once", "once@example.com")}):
            first = exchange("once")
        self.assertEqual(first.status_code, 200)
        user = User.objects.get(username="uid-once")
        user.is_active = False
        user.save(update_fields=["is_active"])
        user.onboarding.state = UserOnboarding.State.PENDING_APPROVAL
        user.onboarding.save(update_fields=["state", "updated_at"])
        with firebase_tokens({"once": claims("uid-once", "once@example.com")}):
            second = exchange("once")
        self.assertEqual(second.status_code, 403)
        self.assertEqual(second.data["status"], "pending_approval")
        assert_no_tokens(self, second)
        user.refresh_from_db()
        self.assertFalse(user.is_active)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, user)

    def test_unauthorized_users_cannot_approve_invitations(self):
        issuer = make_officer("change_accountinvitation")
        invitation = make_invitation("hire@example.com", issuer)
        with self.assertRaises(PermissionDenied):
            invitation.approve(make_user())
        with self.assertRaises(PermissionDenied):
            invitation.approve(make_officer())
        granted = make_user()
        granted.user_permissions.add(users_permission("change_accountinvitation"))
        granted = User.objects.get(pk=granted.pk)
        with self.assertRaises(PermissionDenied):
            invitation.approve(granted)
        inactive = make_officer("change_accountinvitation")
        inactive.is_active = False
        inactive.save(update_fields=["is_active"])
        with self.assertRaises(PermissionDenied):
            invitation.approve(inactive)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.PENDING)
        self.assertIsNone(invitation.approved_by)

        client = APIClient()
        client.force_login(make_user())
        self.assertEqual(client.get("/admin/Users/accountinvitation/add/").status_code, 302)
        client.force_login(make_officer())
        self.assertEqual(client.get("/admin/Users/accountinvitation/add/").status_code, 403)

    def test_user_cannot_approve_or_reactivate_their_own_account(self):
        issuer = make_officer("change_accountinvitation")
        boss = make_officer("change_accountinvitation", "change_useronboarding")
        invitation = make_invitation(boss.email.upper(), issuer)
        self.assertEqual(invitation.email, boss.email.lower())
        with self.assertRaises(ValidationError):
            invitation.approve(boss)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.PENDING)

        admin = AccountInvitationAdmin(AccountInvitation, AdminSite())
        approve_invitations(admin, message_request(boss), AccountInvitation.objects.filter(pk=invitation.pk))
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.PENDING)

        target = make_user()
        target.is_active = False
        target.save(update_fields=["is_active"])
        onboarding = UserOnboarding.objects.create(
            user=target,
            state=UserOnboarding.State.SUSPENDED,
            email_verified=True,
        )
        boss.email = target.email
        boss.save(update_fields=["email"])
        with self.assertRaises(ValidationError):
            onboarding.reactivate(boss)
        target.refresh_from_db()
        self.assertFalse(target.is_active)
        self.assertEqual(target.user_permissions.count(), 0)

        unverified = UserOnboarding.objects.create(
            user=make_user(),
            state=UserOnboarding.State.SUSPENDED,
            email_verified=False,
        )
        unverified.user.is_active = False
        unverified.user.save(update_fields=["is_active"])
        officer = make_officer("change_useronboarding")
        with self.assertRaises(ValidationError):
            unverified.reactivate(officer)
        unverified.user.refresh_from_db()
        self.assertFalse(unverified.user.is_active)

        pending = UserOnboarding.objects.create(
            user=make_user(),
            state=UserOnboarding.State.PENDING_APPROVAL,
            email_verified=True,
        )
        pending.user.is_active = False
        pending.user.save(update_fields=["is_active"])
        with self.assertRaises(ValidationError):
            pending.reactivate(officer)
        pending.user.refresh_from_db()
        self.assertFalse(pending.user.is_active)

    def test_explicit_reactivation_grants_no_role_and_admin_cannot_edit_flags(self):
        officer = make_officer("change_useronboarding")
        target = make_user()
        target.is_active = False
        target.save(update_fields=["is_active"])
        onboarding = UserOnboarding.objects.create(
            user=target,
            state=UserOnboarding.State.SUSPENDED,
            email_verified=True,
        )
        onboarding.reactivate(officer)
        target.refresh_from_db()
        self.assertTrue(target.is_active)
        self.assertFalse(target.is_staff)
        self.assertFalse(target.is_superuser)
        self.assertEqual(target.groups.count(), 0)
        self.assertEqual(target.user_permissions.count(), 0)
        self.assertEqual(target.onboarding.state, UserOnboarding.State.ACTIVE)

        user_admin = NexaUserAdmin(User, AdminSite())
        for field in ("email", "is_active", "is_staff", "is_superuser", "groups", "user_permissions"):
            self.assertIn(field, user_admin.readonly_fields)
        self.assertFalse(user_admin.has_delete_permission(message_request(officer)))
        onboarding_admin = UserOnboardingAdmin(UserOnboarding, AdminSite())
        self.assertFalse(onboarding_admin.has_add_permission(message_request(officer)))
        self.assertFalse(onboarding_admin.has_delete_permission(message_request(officer)))

    def test_activation_does_not_change_finance_permission_behavior(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("finance-new@example.com", officer)
        invitation.approve(officer)
        with firebase_tokens({"finance": claims("uid-finance", "finance-new@example.com")}):
            response = exchange("finance")
        self.assertEqual(response.status_code, 200)
        activated = User.objects.get(username="uid-finance")
        client = APIClient()
        client.force_authenticate(user=activated)
        denied = client.post("/api/finance/journal-entries/999999/post/", {}, format="json")
        self.assertEqual(denied.status_code, 403)
        activated.is_staff = True
        activated.save(update_fields=["is_staff"])
        client.force_authenticate(user=activated)
        self.assertEqual(
            client.post("/api/finance/journal-entries/999999/post/", {}, format="json").status_code,
            403,
        )
        holder = grant(make_user(), "Finance.post_journal")
        client.force_authenticate(user=holder)
        self.assertEqual(
            client.post("/api/finance/journal-entries/999999/post/", {}, format="json").status_code,
            404,
        )
        boss = make_user(superuser=True)
        client.force_authenticate(user=boss)
        self.assertEqual(
            client.post("/api/finance/journal-entries/999999/post/", {}, format="json").status_code,
            404,
        )

    def test_only_one_open_invitation_exists_per_email(self):
        officer = make_officer("change_accountinvitation")
        make_invitation("once-only@example.com", officer)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                make_invitation("once-only@example.com", officer)

    def test_onboarding_migration_is_schema_only_and_follows_users_0002(self):
        migration = MigrationLoader(connection, replace_migrations=False).get_migration(
            "Users", "0003_account_onboarding"
        )
        self.assertIn(
            ("Users", "0002_add_supplier_bank_write_permission"),
            list(migration.dependencies),
        )
        self.assertNotIn("Finance", {app for app, _name in migration.dependencies})
        self.assertIsNot(migration.initial, True)
        self.assertFalse(any(isinstance(operation, migrations.RunPython) for operation in migration.operations))
        self.assertFalse(any(isinstance(operation, migrations.RunSQL) for operation in migration.operations))
        self.assertEqual(
            [operation.__class__.__name__ for operation in migration.operations],
            [
                "CreateModel",
                "CreateModel",
                "AddConstraint",
                "AddIndex",
                "AddConstraint",
                "AddConstraint",
                "AddConstraint",
            ],
        )


class InvitationConsumptionRaceTests(TransactionTestCase):
    # Flushing must not emit post_migrate. Recreated content types get new
    # primary keys and break the serialized_rollback migration tests.
    serialized_rollback = True
    def test_concurrent_registrations_consume_one_invitation(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("join@example.com", officer)
        invitation.approve(officer)
        results, errors = _run_exchange_threads(
            ("uid-race-a", "uid-race-b"),
            "join@example.com",
        )
        self.assertEqual(errors, [])
        self.assertEqual(sorted(results), ["active", "identity_conflict"])
        accounts = User.objects.filter(email="join@example.com")
        self.assertEqual(accounts.count(), 1)
        winner = accounts.get()
        self.assertTrue(winner.is_active)
        self.assertFalse(winner.is_staff)
        self.assertEqual(winner.user_permissions.count(), 0)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, winner)

    def test_concurrent_exchange_for_one_uid_activates_once(self):
        officer = make_officer("change_accountinvitation")
        invitation = make_invitation("same@example.com", officer)
        invitation.approve(officer)
        results, errors = _run_exchange_threads(("uid-same", "uid-same"), "same@example.com")
        self.assertEqual(errors, [])
        self.assertEqual(results, ["active", "active"])
        self.assertEqual(User.objects.filter(username="uid-same").count(), 1)
        user = User.objects.get(username="uid-same")
        self.assertTrue(user.is_active)
        self.assertEqual(user.user_permissions.count(), 0)
        invitation.refresh_from_db()
        self.assertEqual(invitation.status, AccountInvitation.Status.CONSUMED)
        self.assertEqual(invitation.consumed_by, user)


def _run_exchange_threads(uids, email):
    barrier = threading.Barrier(len(uids))
    results = []
    errors = []

    def worker(uid):
        close_old_connections()
        try:
            barrier.wait(timeout=10)
            result = exchange_identity({
                "uid": uid,
                "email": email,
                "email_verified": True,
            })
            results.append(result.status)
        except Exception as exc:
            errors.append(repr(exc))
        finally:
            close_old_connections()

    threads = [threading.Thread(target=worker, args=(uid,)) for uid in uids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    return results, errors
