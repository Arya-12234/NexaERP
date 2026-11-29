import importlib
import inspect
import itertools
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection, migrations
from django.db.migrations.executor import MigrationExecutor
from django.db.migrations.loader import MigrationLoader
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import path
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.test import APIClient
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import AccessToken

from apps.AP.models import Bill, Payment, PaymentAllocation, Vendor
from apps.AR.models import Customer, Invoice, Receipt, ReceiptAllocation
from apps.Finance.models import Account, JournalEntry, JournalLine
from apps.Payroll.models import Employee, PayrollRun, Payslip
from apps.Users.permissions import (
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
            self.assertFalse(perm.group_set.exists())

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
