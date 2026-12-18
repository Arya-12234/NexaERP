from rest_framework.permissions import BasePermission

# Custom actions are seeded by Users.0001. Built-in add/view/change/delete
# rows are created by the model migrations and are not inserted here.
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

BUILTIN_PERMISSIONS = (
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
    ("Finance", "journalentry", "view_journalentry"),
    ("Finance", "journalentry", "add_journalentry"),
    ("Finance", "account", "view_account"),
    ("Finance", "account", "add_account"),
    ("Finance", "account", "change_account"),
    ("Finance", "account", "delete_account"),
    ("Payroll", "payrollrun", "view_payrollrun"),
    ("Payroll", "payrollrun", "add_payrollrun"),
    ("Payroll", "employee", "view_employee"),
    ("Payroll", "department", "view_department"),
    ("Payroll", "department", "add_department"),
    ("Payroll", "department", "change_department"),
    ("Payroll", "department", "delete_department"),
    ("Inventory", "category", "view_category"),
    ("Inventory", "category", "add_category"),
    ("Inventory", "category", "change_category"),
    ("Inventory", "warehouse", "view_warehouse"),
    ("Inventory", "warehouse", "add_warehouse"),
    ("Inventory", "warehouse", "change_warehouse"),
    ("Inventory", "product", "view_product"),
    ("Inventory", "product", "add_product"),
    ("Inventory", "product", "change_product"),
    ("Inventory", "stockmovement", "view_stockmovement"),
    ("Inventory", "stockadjustment", "view_stockadjustment"),
    ("Inventory", "purchaseorder", "view_purchaseorder"),
    ("Inventory", "purchaseorder", "add_purchaseorder"),
    ("Orders", "quotation", "view_quotation"),
    ("Orders", "quotation", "add_quotation"),
    ("Orders", "quotation", "change_quotation"),
    ("Orders", "salesorder", "view_salesorder"),
    ("Orders", "salesorder", "add_salesorder"),
    ("Orders", "purchaseorder", "view_purchaseorder"),
    ("Orders", "purchaseorder", "add_purchaseorder"),
    ("Orders", "delivery", "view_delivery"),
    ("Orders", "delivery", "add_delivery"),
    ("Orders", "delivery", "change_delivery"),
    ("Purchase", "supplier", "view_supplier"),
    ("Purchase", "supplier", "add_supplier"),
    ("Purchase", "supplier", "change_supplier"),
    ("Purchase", "purchaserequisition", "view_purchaserequisition"),
    ("Purchase", "purchaserequisition", "add_purchaserequisition"),
    ("Purchase", "purchasebudget", "view_purchasebudget"),
    ("Purchase", "purchasebudget", "add_purchasebudget"),
    ("Purchase", "purchasebudget", "change_purchasebudget"),
    ("Purchase", "goodsreceivednote", "view_goodsreceivednote"),
    ("Purchase", "goodsreceivednote", "add_goodsreceivednote"),
    ("Purchase", "supplierrating", "view_supplierrating"),
    ("Purchase", "supplierrating", "add_supplierrating"),
    ("Assets", "assetcategory", "view_assetcategory"),
    ("Assets", "assetcategory", "add_assetcategory"),
    ("Assets", "assetcategory", "change_assetcategory"),
    ("Assets", "assetcategory", "delete_assetcategory"),
    ("Assets", "asset", "view_asset"),
    ("Assets", "asset", "add_asset"),
    ("Assets", "asset", "change_asset"),
    ("Assets", "maintenancelog", "view_maintenancelog"),
    ("Assets", "maintenancelog", "add_maintenancelog"),
    ("Users", "accountinvitation", "add_accountinvitation"),
)

SEEDED_PERMISSION_PREFIX = "NexaERP users.0001:"


def permission_label(app_label, codename):
    return f"{app_label}.{codename}"


PERMISSION_TARGETS = {
    permission_label(app_label, codename): (app_label, model)
    for app_label, model, codename in BUILTIN_PERMISSIONS + CUSTOM_PERMISSIONS
}

# Named bundles only. Nothing here is assigned automatically.
BUNDLES = {
    "recorder": (
        "AP.add_payment",
        "AP.view_payment",
        "AP.view_bill",
        "AP.add_bill",
        "AP.view_vendor",
        "AP.add_vendor",
        "AR.add_receipt",
        "AR.view_receipt",
        "AR.view_invoice",
        "AR.add_invoice",
        "AR.view_customer",
        "AR.add_customer",
    ),
    "approver": (
        "AP.approve_vendor_bill",
        "AP.view_payment",
        "AP.view_bill",
        "AP.view_vendor",
        "AR.approve_invoice",
        "AR.view_receipt",
        "AR.view_invoice",
        "AR.view_customer",
    ),
    "ledger": (
        "Finance.post_journal",
    ),
    "payroll_hr": (
        "Payroll.approve_payroll_hr",
        "Payroll.view_employee",
    ),
    "payroll_finance": (
        "Payroll.approve_payroll_finance",
    ),
    "payer": (
        "Payroll.mark_payroll_paid",
        "Payroll.download_payment_file",
        "Payroll.download_statutory_return",
        "Payroll.view_payroll_payment_details",
    ),
}

# Full operational management for one account. This is not an operational
# bundle: sync_managed_groups and the role API must not assign or rewrite it.
BUSINESS_ADMINISTRATOR_GROUP = "business_administrator"

BUSINESS_ADMINISTRATOR_PERMISSIONS = (
    "Finance.view_account",
    "Finance.add_account",
    "Finance.change_account",
    "Finance.delete_account",
    "Finance.view_journalentry",
    "Finance.add_journalentry",
    "Finance.post_journal",
    "Finance.void_journal",
    "Finance.view_executive_summary",
    "Inventory.view_category",
    "Inventory.add_category",
    "Inventory.change_category",
    "Inventory.view_warehouse",
    "Inventory.add_warehouse",
    "Inventory.change_warehouse",
    "Inventory.view_product",
    "Inventory.add_product",
    "Inventory.change_product",
    "Inventory.view_stockmovement",
    "Inventory.view_stockadjustment",
    "Inventory.receive_stock",
    "Inventory.issue_stock",
    "Inventory.transfer_stock",
    "Inventory.adjust_stock",
    "Inventory.view_purchaseorder",
    "Inventory.add_purchaseorder",
    "Inventory.approve_purchaseorder",
    "Inventory.receive_purchaseorder",
    "Inventory.cancel_purchaseorder",
    "Orders.view_quotation",
    "Orders.add_quotation",
    "Orders.change_quotation",
    "Orders.send_quotation",
    "Orders.convert_quotation",
    "Orders.view_salesorder",
    "Orders.add_salesorder",
    "Orders.confirm_salesorder",
    "Orders.approve_salesorder",
    "Orders.process_salesorder",
    "Orders.ship_salesorder",
    "Orders.deliver_salesorder",
    "Orders.cancel_salesorder",
    "Orders.view_purchaseorder",
    "Orders.add_purchaseorder",
    "Orders.submit_purchaseorder",
    "Orders.approve_purchaseorder",
    "Orders.send_purchaseorder",
    "Orders.receive_purchaseorder",
    "Orders.cancel_purchaseorder",
    "Orders.view_delivery",
    "Orders.add_delivery",
    "Orders.change_delivery",
    "Orders.dispatch_delivery",
    "Orders.complete_delivery",
    "Purchase.view_supplier",
    "Purchase.add_supplier",
    "Purchase.change_supplier",
    "Purchase.view_supplier_bank",
    "Purchase.change_supplier_bank",
    "Purchase.view_supplierrating",
    "Purchase.add_supplierrating",
    "Purchase.view_purchaserequisition",
    "Purchase.add_purchaserequisition",
    "Purchase.submit_requisition",
    "Purchase.approve_requisition",
    "Purchase.reject_requisition",
    "Purchase.convert_requisition",
    "Purchase.view_purchasebudget",
    "Purchase.add_purchasebudget",
    "Purchase.change_purchasebudget",
    "Purchase.view_goodsreceivednote",
    "Purchase.add_goodsreceivednote",
    "Purchase.confirm_goodsreceivednote",
    "Purchase.post_goodsreceivednote",
    "Payroll.view_department",
    "Payroll.add_department",
    "Payroll.change_department",
    "Payroll.delete_department",
    "Payroll.view_employee",
    "Payroll.view_payrollrun",
    "Payroll.add_payrollrun",
    "Payroll.calculate_payroll",
    "Payroll.submit_payroll",
    "Payroll.approve_payroll_hr",
    "Payroll.approve_payroll_finance",
    "Payroll.reject_payroll",
    "Payroll.mark_payroll_paid",
    "Payroll.view_payroll_payment_details",
    "Payroll.download_payment_file",
    "Payroll.download_statutory_return",
    "AP.view_vendor",
    "AP.add_vendor",
    "AP.view_vendor_bank",
    "AP.view_bill",
    "AP.add_bill",
    "AP.submit_vendor_bill",
    "AP.approve_vendor_bill_procurement",
    "AP.approve_vendor_bill",
    "AP.reject_vendor_bill",
    "AP.view_payment",
    "AP.add_payment",
    "AR.view_customer",
    "AR.add_customer",
    "AR.view_customer_tax",
    "AR.view_invoice",
    "AR.add_invoice",
    "AR.approve_invoice",
    "AR.send_invoice",
    "AR.cancel_invoice",
    "AR.issue_credit_note",
    "AR.view_receipt",
    "AR.add_receipt",
    "Assets.view_assetcategory",
    "Assets.add_assetcategory",
    "Assets.change_assetcategory",
    "Assets.delete_assetcategory",
    "Assets.view_asset",
    "Assets.add_asset",
    "Assets.change_asset",
    "Assets.depreciate_asset",
    "Assets.depreciate_all_assets",
    "Assets.dispose_asset",
    "Assets.revalue_asset",
    "Assets.view_maintenancelog",
    "Assets.add_maintenancelog",
    "Users.add_accountinvitation",
)

BUSINESS_ADMIN_DIRECT_PERMISSIONS = (
    "auth.view_user",
    "Users.change_useronboarding",
    "Users.change_accountinvitation",
    "Users.manage_user_roles",
    "Users.revoke_user_sessions",
)

BUSINESS_ADMIN_DIRECT_TARGETS = {
    "auth.view_user": ("auth", "user"),
    "Users.change_useronboarding": ("Users", "useronboarding"),
    "Users.change_accountinvitation": ("Users", "accountinvitation"),
    "Users.manage_user_roles": ("Users", "roleassignmentevent"),
    "Users.revoke_user_sessions": ("Users", "usersession"),
}


def seed_custom_permissions(apps, schema_editor):
    """Create missing custom permissions. Leave existing rows and assignments unchanged.

    Users.0001 does not call this function. That migration carries its own frozen copy.
    """
    from django.apps import apps as django_apps
    from django.contrib.auth.management import create_permissions

    Permission = apps.get_model("auth", "Permission")
    ContentType = apps.get_model("contenttypes", "ContentType")
    using = schema_editor.connection.alias if schema_editor is not None else "default"
    # Content-type rows are normally created after migrations, so a fresh
    # database does not have them yet when this data migration runs.
    for label in ("AP", "AR", "Finance", "Payroll", "Inventory", "Orders", "Purchase", "Assets"):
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
            defaults={"name": f"{SEEDED_PERMISSION_PREFIX}{codename}"},
        )


class NexaAuthPhaseMixin:
    """Mark authentication that happens before the view handler starts."""

    def initial(self, request, *args, **kwargs):
        request._nexa_auth_phase = "before-handler"
        super().initial(request, *args, **kwargs)
        request._nexa_auth_phase = "handler"


class HasPerm(BasePermission):
    """Require every permission listed for the request method. Staff is not a bypass."""

    def has_permission(self, request, view):
        required = getattr(view, "required_permissions", None)
        if not required:
            return False
        method = request.method
        if isinstance(required, dict):
            if method == "HEAD" and method not in required and "GET" in required:
                method = "GET"
            perms = required.get(method)
        else:
            perms = required
        if not perms:
            return False
        if isinstance(perms, str):
            perms = (perms,)
        user = request.user
        return all(user.has_perm(perm) for perm in perms)
