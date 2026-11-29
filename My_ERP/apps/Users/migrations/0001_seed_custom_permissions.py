from django.db import migrations

# Frozen catalogue. Do not import the live permission seeder. This migration
# is still unapplied, and later edits to that seeder must not change it.
PERMISSION_NAME_PREFIX = "NexaERP users.0001:"

SEEDED_APPS = ("AP", "AR", "Finance", "Payroll", "Inventory", "Orders", "Purchase", "Assets")

CUSTOM_PERMISSIONS = (
    ("AP", "bill", "submit_vendor_bill"),
    ("AP", "bill", "approve_vendor_bill_procurement"),
    ("AP", "bill", "approve_vendor_bill"),
    ("AP", "bill", "reject_vendor_bill"),
    ("AP", "vendor", "view_vendor_bank"),
    ("AR", "invoice", "approve_invoice"),
    ("AR", "invoice", "send_invoice"),
    ("AR", "invoice", "cancel_invoice"),
    ("AR", "invoice", "issue_credit_note"),
    ("AR", "customer", "view_customer_tax"),
    ("Finance", "journalentry", "post_journal"),
    ("Finance", "journalentry", "void_journal"),
    ("Finance", "account", "view_executive_summary"),
    ("Payroll", "payrollrun", "calculate_payroll"),
    ("Payroll", "payrollrun", "submit_payroll"),
    ("Payroll", "payrollrun", "reject_payroll"),
    ("Payroll", "payrollrun", "approve_payroll_hr"),
    ("Payroll", "payrollrun", "approve_payroll_finance"),
    ("Payroll", "payrollrun", "mark_payroll_paid"),
    ("Payroll", "payslip", "download_payment_file"),
    ("Payroll", "payslip", "download_statutory_return"),
    ("Payroll", "payslip", "view_payroll_payment_details"),
    ("Inventory", "product", "receive_stock"),
    ("Inventory", "product", "issue_stock"),
    ("Inventory", "product", "transfer_stock"),
    ("Inventory", "product", "adjust_stock"),
    ("Inventory", "purchaseorder", "approve_purchaseorder"),
    ("Inventory", "purchaseorder", "receive_purchaseorder"),
    ("Inventory", "purchaseorder", "cancel_purchaseorder"),
    ("Orders", "quotation", "send_quotation"),
    ("Orders", "quotation", "convert_quotation"),
    ("Orders", "salesorder", "confirm_salesorder"),
    ("Orders", "salesorder", "approve_salesorder"),
    ("Orders", "salesorder", "process_salesorder"),
    ("Orders", "salesorder", "ship_salesorder"),
    ("Orders", "salesorder", "deliver_salesorder"),
    ("Orders", "salesorder", "cancel_salesorder"),
    ("Orders", "purchaseorder", "submit_purchaseorder"),
    ("Orders", "purchaseorder", "approve_purchaseorder"),
    ("Orders", "purchaseorder", "send_purchaseorder"),
    ("Orders", "purchaseorder", "receive_purchaseorder"),
    ("Orders", "purchaseorder", "cancel_purchaseorder"),
    ("Orders", "delivery", "dispatch_delivery"),
    ("Orders", "delivery", "complete_delivery"),
    ("Purchase", "supplier", "view_supplier_bank"),
    ("Purchase", "supplier", "change_supplier_bank"),
    ("Purchase", "purchaserequisition", "submit_requisition"),
    ("Purchase", "purchaserequisition", "approve_requisition"),
    ("Purchase", "purchaserequisition", "reject_requisition"),
    ("Purchase", "purchaserequisition", "convert_requisition"),
    ("Purchase", "goodsreceivednote", "confirm_goodsreceivednote"),
    ("Purchase", "goodsreceivednote", "post_goodsreceivednote"),
    ("Assets", "asset", "depreciate_asset"),
    ("Assets", "asset", "depreciate_all_assets"),
    ("Assets", "asset", "dispose_asset"),
    ("Assets", "asset", "revalue_asset"),
)


def seed_custom_permissions(apps, schema_editor):
    """Create missing content types and permissions. Leave existing rows unchanged."""
    from django.apps import apps as django_apps
    from django.contrib.auth.management import create_permissions

    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    using = schema_editor.connection.alias if schema_editor is not None else "default"
    # create_permissions uses the passed registry for its writes. The live app
    # config is only the models_module gate Django requires before that handoff.
    # A historical AppConfigStub has no models_module, so it cannot be the gate.
    for label in SEEDED_APPS:
        create_permissions(
            django_apps.get_app_config(label),
            verbosity=0,
            using=using,
            apps=apps,
        )
    for app_label, model, codename in CUSTOM_PERMISSIONS:
        content_type = ContentType.objects.using(using).get(app_label=app_label, model=model)
        Permission.objects.using(using).get_or_create(
            content_type=content_type,
            codename=codename,
            defaults={"name": f"{PERMISSION_NAME_PREFIX}{codename}"},
        )


class Migration(migrations.Migration):

    dependencies = [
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
    ]

    operations = [
        migrations.RunPython(seed_custom_permissions, migrations.RunPython.noop),
    ]
