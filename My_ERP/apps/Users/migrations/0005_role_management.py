# Managed business groups. Do not apply this to erp_db until a later,
# explicit migrate is approved.
#
# Django creates model permissions in post_migrate, and post_migrate runs
# only after every migration has finished. This operation therefore creates
# any missing bundle permission rows itself, then syncs the six reserved
# groups. It does not wait for post_migrate.
#
# Reverse drops the audit table only. It does not delete groups, remove
# their permissions, or delete permission rows.

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


PERMISSION_NAME_PREFIX = "NexaERP users.0001:"

# Frozen catalogue. Keep this equal to apps.Users.permissions.BUNDLES.
MANAGED_BUNDLES = {
    "recorder": (
        ("AP", "payment", "add_payment"),
        ("AP", "payment", "view_payment"),
        ("AP", "bill", "view_bill"),
        ("AP", "bill", "add_bill"),
        ("AP", "vendor", "view_vendor"),
        ("AP", "vendor", "add_vendor"),
        ("AR", "receipt", "add_receipt"),
        ("AR", "receipt", "view_receipt"),
        ("AR", "invoice", "view_invoice"),
        ("AR", "invoice", "add_invoice"),
        ("AR", "customer", "view_customer"),
        ("AR", "customer", "add_customer"),
    ),
    "approver": (
        ("AP", "bill", "approve_vendor_bill"),
        ("AP", "payment", "view_payment"),
        ("AP", "bill", "view_bill"),
        ("AP", "vendor", "view_vendor"),
        ("AR", "invoice", "approve_invoice"),
        ("AR", "receipt", "view_receipt"),
        ("AR", "invoice", "view_invoice"),
        ("AR", "customer", "view_customer"),
    ),
    "ledger": (
        ("Finance", "journalentry", "post_journal"),
    ),
    "payroll_hr": (
        ("Payroll", "payrollrun", "approve_payroll_hr"),
        ("Payroll", "employee", "view_employee"),
    ),
    "payroll_finance": (
        ("Payroll", "payrollrun", "approve_payroll_finance"),
    ),
    "payer": (
        ("Payroll", "payrollrun", "mark_payroll_paid"),
        ("Payroll", "payslip", "download_payment_file"),
        ("Payroll", "payslip", "download_statutory_return"),
        ("Payroll", "payslip", "view_payroll_payment_details"),
    ),
}

FORBIDDEN_BUNDLE_LABELS = frozenset({
    "Users.manage_user_roles",
    "Users.change_useronboarding",
    "Users.change_accountinvitation",
    "auth.change_group",
    "auth.change_user",
})

PERMISSION_APPS = ("AP", "AR", "Finance", "Payroll", "Users")


def provision_managed_groups(apps, schema_editor):
    """Create missing bundle permissions, then sync only the six reserved groups."""
    from django.apps import apps as django_apps
    from django.contrib.auth.management import create_permissions

    using = schema_editor.connection.alias if schema_editor is not None else "default"
    for label in PERMISSION_APPS:
        create_permissions(
            django_apps.get_app_config(label),
            verbosity=0,
            using=using,
            apps=apps,
        )

    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    Group = apps.get_model("auth", "Group")
    resolved = {}
    for name, triples in MANAGED_BUNDLES.items():
        rows = []
        for app_label, model, codename in triples:
            label = f"{app_label}.{codename}"
            if label in FORBIDDEN_BUNDLE_LABELS:
                raise LookupError(f"{name} includes forbidden permission {label}.")
            try:
                content_type = ContentType.objects.using(using).get(
                    app_label=app_label,
                    model=model,
                )
            except ContentType.DoesNotExist as exc:
                raise LookupError(f"No content type for {label}.") from exc
            permission, _created = Permission.objects.using(using).get_or_create(
                content_type=content_type,
                codename=codename,
                defaults={"name": f"{PERMISSION_NAME_PREFIX}{codename}"},
            )
            rows.append(permission)
        resolved[name] = rows

    for name, rows in resolved.items():
        group, _created = Group.objects.using(using).get_or_create(name=name)
        desired = {row.pk for row in rows}
        current = set(group.permissions.using(using).values_list("pk", flat=True))
        if current != desired:
            group.permissions.set(rows)


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ("Users", "0004_account_lifecycle_event"),
    ]

    operations = [
        migrations.CreateModel(
            name="RoleAssignmentEvent",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("group_name", models.CharField(max_length=150)),
                ("action", models.CharField(max_length=16)),
                ("succeeded", models.BooleanField()),
                ("reason", models.CharField(max_length=32)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("account", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="role_assignment_events", to=settings.AUTH_USER_MODEL)),
                ("actor", models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name="performed_role_assignment_events", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "permissions": [("manage_user_roles", "Can manage user roles")],
                "indexes": [models.Index(fields=["account", "created_at"], name="users_role_event_account_time")],
            },
        ),
        migrations.RunPython(provision_managed_groups, migrations.RunPython.noop),
    ]
