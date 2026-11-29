from datetime import date
from decimal import Decimal

from django.test import Client, TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.Finance.models import JournalEntry
from apps.Inventory.models import Category, Product, StockMovement, Warehouse, WarehouseInventory
from apps.Purchase.models import (
    GoodsReceivedNote,
    GRNLine,
    PurchaseRequisition,
    RequisitionLine,
    Supplier,
    SupplierRating,
)
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/purchase/dashboard/", ("Purchase.view_supplier",)),
    ("get", "/api/purchase/analytics/", ("Purchase.view_supplier",)),
    ("get", "/api/purchase/suppliers/", ("Purchase.view_supplier",)),
    ("post", "/api/purchase/suppliers/", ("Purchase.add_supplier",)),
    ("get", "/api/purchase/suppliers/999999/", ("Purchase.view_supplier",)),
    ("put", "/api/purchase/suppliers/999999/", ("Purchase.change_supplier",)),
    ("patch", "/api/purchase/suppliers/999999/", ("Purchase.change_supplier",)),
    ("get", "/api/purchase/suppliers/999999/ratings/", ("Purchase.view_supplierrating",)),
    ("get", "/api/purchase/requisitions/", ("Purchase.view_purchaserequisition",)),
    ("post", "/api/purchase/requisitions/", ("Purchase.add_purchaserequisition",)),
    ("get", "/api/purchase/requisitions/999999/", ("Purchase.view_purchaserequisition",)),
    ("post", "/api/purchase/requisitions/999999/submit/", ("Purchase.submit_requisition",)),
    ("post", "/api/purchase/requisitions/999999/approve/", ("Purchase.approve_requisition",)),
    ("post", "/api/purchase/requisitions/999999/reject/", ("Purchase.reject_requisition",)),
    ("post", "/api/purchase/requisitions/999999/convert/", ("Purchase.convert_requisition",)),
    ("get", "/api/purchase/budgets/", ("Purchase.view_purchasebudget",)),
    ("post", "/api/purchase/budgets/", ("Purchase.add_purchasebudget",)),
    ("get", "/api/purchase/budgets/999999/", ("Purchase.view_purchasebudget",)),
    ("put", "/api/purchase/budgets/999999/", ("Purchase.change_purchasebudget",)),
    ("patch", "/api/purchase/budgets/999999/", ("Purchase.change_purchasebudget",)),
    ("get", "/api/purchase/budgets/summary/", ("Purchase.view_purchasebudget",)),
    ("get", "/api/purchase/grns/", ("Purchase.view_goodsreceivednote",)),
    ("post", "/api/purchase/grns/", ("Purchase.add_goodsreceivednote",)),
    ("get", "/api/purchase/grns/999999/", ("Purchase.view_goodsreceivednote",)),
    ("post", "/api/purchase/grns/999999/confirm/", ("Purchase.confirm_goodsreceivednote",)),
    ("post", "/api/purchase/grns/999999/post/", ("Purchase.post_goodsreceivednote",)),
    ("get", "/api/purchase/ratings/", ("Purchase.view_supplierrating",)),
    ("post", "/api/purchase/ratings/", ("Purchase.add_supplierrating",)),
]

RESTRICTED = ("kra_pin", "vat_number", "bank_name", "account_number", "account_name")


def supplier():
    return Supplier.objects.create(
        name="Ada Supplies",
        kra_pin="A123",
        vat_number="VAT9",
        bank_name="KCB",
        account_number="001",
        account_name="Ada Supplies",
    )


class PurchasePermissionTests(TestCase):
    def test_every_purchase_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_supplier_bank_and_tax_fields_require_their_own_permission(self):
        record = supplier()
        reader = APIClient()
        reader.force_authenticate(user=grant(make_user(), "Purchase.view_supplier"))
        hidden = reader.get(f"/api/purchase/suppliers/{record.pk}/")
        self.assertEqual(hidden.status_code, 200)
        for field in RESTRICTED:
            self.assertNotIn(field, hidden.data)

        trusted = APIClient()
        trusted.force_authenticate(user=grant(make_user(), "Purchase.view_supplier", "Purchase.view_supplier_bank"))
        shown = trusted.get(f"/api/purchase/suppliers/{record.pk}/")
        self.assertEqual(shown.data["bank_name"], "KCB")
        self.assertEqual(shown.data["kra_pin"], "A123")

        listed = reader.get("/api/purchase/suppliers/")
        self.assertEqual(listed.status_code, 200)
        for row in listed.data["results"]:
            for field in RESTRICTED:
                self.assertNotIn(field, row)

        SupplierRating.objects.create(supplier=record, date=date(2026, 3, 19))
        rater = APIClient()
        rater.force_authenticate(user=grant(make_user(), "Purchase.view_supplierrating"))
        ratings = rater.get(f"/api/purchase/suppliers/{record.pk}/ratings/")
        self.assertEqual(ratings.status_code, 200)
        for field in RESTRICTED:
            self.assertNotIn(field, ratings.data["supplier"])
        bank_rater = APIClient()
        bank_rater.force_authenticate(user=grant(make_user(), "Purchase.view_supplierrating", "Purchase.view_supplier_bank"))
        visible = bank_rater.get(f"/api/purchase/suppliers/{record.pk}/ratings/")
        self.assertEqual(visible.data["supplier"]["account_name"], "Ada Supplies")

        editor = APIClient()
        editor.force_authenticate(user=grant(make_user(), "Purchase.change_supplier"))
        rejected = editor.patch(f"/api/purchase/suppliers/{record.pk}/", {"bank_name": "Equity", "name": "Kept"}, format="json")
        self.assertEqual(rejected.status_code, 403)
        record.refresh_from_db()
        self.assertEqual(record.bank_name, "KCB")
        self.assertEqual(record.name, "Ada Supplies")

        reader_only = APIClient()
        reader_only.force_authenticate(user=grant(make_user(), "Purchase.change_supplier", "Purchase.view_supplier_bank"))
        read_only_write = reader_only.patch(f"/api/purchase/suppliers/{record.pk}/", {"account_number": "777"}, format="json")
        self.assertEqual(read_only_write.status_code, 403)
        record.refresh_from_db()
        self.assertEqual(record.account_number, "001")

        writer_only = APIClient()
        writer_only.force_authenticate(user=grant(make_user(), "Purchase.change_supplier", "Purchase.change_supplier_bank"))
        written = writer_only.patch(f"/api/purchase/suppliers/{record.pk}/", {"account_number": "777"}, format="json")
        self.assertEqual(written.status_code, 200, getattr(written, "data", None))
        self.assertNotIn("account_number", written.data)
        record.refresh_from_db()
        self.assertEqual(record.account_number, "777")

        both = APIClient()
        both.force_authenticate(user=grant(
            make_user(), "Purchase.change_supplier", "Purchase.view_supplier_bank", "Purchase.change_supplier_bank",
        ))
        changed = both.patch(f"/api/purchase/suppliers/{record.pk}/", {"bank_name": "Equity"}, format="json")
        self.assertEqual(changed.status_code, 200, getattr(changed, "data", None))
        self.assertEqual(changed.data["bank_name"], "Equity")
        record.refresh_from_db()
        self.assertEqual(record.bank_name, "Equity")

        ordinary = APIClient()
        ordinary.force_authenticate(user=grant(make_user(), "Purchase.change_supplier"))
        renamed = ordinary.patch(f"/api/purchase/suppliers/{record.pk}/", {"name": "Ada Trading"}, format="json")
        self.assertEqual(renamed.status_code, 200, getattr(renamed, "data", None))
        self.assertNotIn("bank_name", renamed.data)
        record.refresh_from_db()
        self.assertEqual(record.name, "Ada Trading")
        self.assertEqual(record.bank_name, "Equity")

        creator = APIClient()
        creator.force_authenticate(user=grant(make_user(), "Purchase.add_supplier"))
        created = creator.post("/api/purchase/suppliers/", {"name": "New Co", "kra_pin": "SECRET"}, format="json")
        self.assertEqual(created.status_code, 403)
        self.assertFalse(Supplier.objects.filter(name="New Co").exists())

        bank_creator = APIClient()
        bank_creator.force_authenticate(user=grant(make_user(), "Purchase.add_supplier", "Purchase.change_supplier_bank"))
        made = bank_creator.post("/api/purchase/suppliers/", {"name": "Write Co", "kra_pin": "SECRET"}, format="json")
        self.assertEqual(made.status_code, 201, getattr(made, "data", None))
        self.assertNotIn("kra_pin", made.data)
        self.assertEqual(Supplier.objects.get(name="Write Co").kra_pin, "SECRET")

    def test_rejected_grn_post_does_not_change_inventory_or_journals(self):
        record = GoodsReceivedNote.objects.create(
            supplier=supplier(),
            received_date=date(2026, 3, 19),
            status=GoodsReceivedNote.Status.CONFIRMED,
        )
        before_stock = WarehouseInventory.objects.count()
        before_journals = JournalEntry.objects.count()
        denied = APIClient()
        denied.force_authenticate(user=grant(make_user(), "Purchase.change_supplier"))
        for client in (APIClient(), denied):
            response = client.post(f"/api/purchase/grns/{record.pk}/post/", {}, format="json")
            self.assertIn(response.status_code, (401, 403))
        record.refresh_from_db()
        self.assertEqual(record.status, GoodsReceivedNote.Status.CONFIRMED)
        self.assertEqual(WarehouseInventory.objects.count(), before_stock)
        self.assertEqual(JournalEntry.objects.count(), before_journals)

    def test_authorized_requisition_submit_changes_status(self):
        requisition = PurchaseRequisition.objects.create(title="Paper")
        RequisitionLine.objects.create(requisition=requisition, description="Paper", quantity=1)
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Purchase.submit_requisition"))
        response = client.post(f"/api/purchase/requisitions/{requisition.pk}/submit/", {}, format="json")
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        requisition.refresh_from_db()
        self.assertEqual(requisition.status, PurchaseRequisition.Status.SUBMITTED)

    def test_authorized_requisition_approval_sets_approved_status(self):
        requisition = PurchaseRequisition.objects.create(
            title="Paper",
            status=PurchaseRequisition.Status.SUBMITTED,
        )
        user = grant(make_user(), "Purchase.approve_requisition")
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(
            f"/api/purchase/requisitions/{requisition.pk}/approve/",
            {},
            format="json",
        )
        self.assertEqual(response.data["status"], PurchaseRequisition.Status.APPROVED)
        self.assertEqual(response.data["detail"], f"{requisition.pr_number} approved.")
        requisition.refresh_from_db()
        self.assertEqual(requisition.status, PurchaseRequisition.Status.APPROVED)
        self.assertEqual(requisition.approved_by_id, user.pk)
        self.assertIsNotNone(requisition.approved_at)

    def test_authorized_requisition_rejection_stores_reason(self):
        requisition = PurchaseRequisition.objects.create(
            title="Paper",
            status=PurchaseRequisition.Status.SUBMITTED,
        )
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Purchase.reject_requisition"))
        response = client.post(
            f"/api/purchase/requisitions/{requisition.pk}/reject/",
            {"reason": "Over budget"},
            format="json",
        )
        self.assertEqual(response.data["status"], PurchaseRequisition.Status.REJECTED)
        self.assertEqual(response.data["detail"], f"{requisition.pr_number} rejected.")
        requisition.refresh_from_db()
        self.assertEqual(requisition.status, PurchaseRequisition.Status.REJECTED)
        self.assertEqual(requisition.rejection_reason, "Over budget")

    def test_authorized_grn_confirmation_sets_confirmed_status(self):
        vendor = supplier()
        record = GoodsReceivedNote.objects.create(
            supplier=vendor,
            received_date=date(2026, 3, 19),
            status=GoodsReceivedNote.Status.DRAFT,
            total_value=Decimal("40.00"),
        )
        journals_before = JournalEntry.objects.count()
        stock_rows_before = WarehouseInventory.objects.count()
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Purchase.confirm_goodsreceivednote"))
        response = client.post(f"/api/purchase/grns/{record.pk}/confirm/", {}, format="json")
        self.assertEqual(response.data["status"], GoodsReceivedNote.Status.CONFIRMED)
        self.assertEqual(response.data["detail"], f"{record.grn_number} confirmed.")
        record.refresh_from_db()
        vendor.refresh_from_db()
        self.assertEqual(record.status, GoodsReceivedNote.Status.CONFIRMED)
        self.assertEqual(record.total_value, Decimal("40.00"))
        self.assertEqual(vendor.total_orders, 0)
        self.assertEqual(vendor.total_spend, Decimal("0"))
        self.assertEqual(JournalEntry.objects.count(), journals_before)
        self.assertEqual(WarehouseInventory.objects.count(), stock_rows_before)

    def test_authorized_grn_post_updates_stock_and_supplier_totals_once(self):
        vendor = supplier()
        vendor.total_orders = 2
        vendor.total_spend = Decimal("50.00")
        vendor.save(update_fields=["total_orders", "total_spend"])
        other_vendor = Supplier.objects.create(name="Other Supplies")
        category = Category.objects.create(name="Stationery")
        warehouse = Warehouse.objects.create(name="Nairobi", code="NBO")
        other_warehouse = Warehouse.objects.create(name="Mombasa", code="MSA")
        product = Product.objects.create(
            sku="PAPER-01",
            name="Paper",
            category=category,
            cost_price=Decimal("10.00"),
        )
        other_product = Product.objects.create(
            sku="PEN-01",
            name="Pen",
            category=category,
            cost_price=Decimal("3.00"),
        )
        stock = WarehouseInventory.objects.create(
            product=product,
            warehouse=warehouse,
            quantity_on_hand=Decimal("6.00"),
        )
        other_stock = WarehouseInventory.objects.create(
            product=other_product,
            warehouse=other_warehouse,
            quantity_on_hand=Decimal("3.00"),
        )
        record = GoodsReceivedNote.objects.create(
            supplier=vendor,
            warehouse=warehouse,
            received_date=date(2026, 3, 19),
            status=GoodsReceivedNote.Status.CONFIRMED,
            total_value=Decimal("100.00"),
        )
        GRNLine.objects.create(
            grn=record,
            product=product,
            description="Paper",
            quantity_received=Decimal("4.00"),
            unit_cost=Decimal("25.00"),
            condition="Good",
        )
        GRNLine.objects.create(
            grn=record,
            product=product,
            description="Damaged paper",
            quantity_received=Decimal("9.00"),
            unit_cost=Decimal("25.00"),
            condition="Damaged",
        )
        journals_before = JournalEntry.objects.count()
        user = grant(make_user(), "Purchase.post_goodsreceivednote")
        client = APIClient()
        client.force_authenticate(user=user)
        response = client.post(f"/api/purchase/grns/{record.pk}/post/", {}, format="json")
        self.assertEqual(response.data["status"], GoodsReceivedNote.Status.POSTED)
        self.assertEqual(response.data["detail"], f"{record.grn_number} posted to inventory.")
        self.assertEqual(response.data["posted"], [product.sku])
        self.assertEqual(response.data["errors"], [])
        record.refresh_from_db()
        vendor.refresh_from_db()
        other_vendor.refresh_from_db()
        stock.refresh_from_db()
        other_stock.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(record.status, GoodsReceivedNote.Status.POSTED)
        self.assertEqual(stock.quantity_on_hand, Decimal("10.00"))
        self.assertEqual(stock.quantity_available, Decimal("10.00"))
        self.assertEqual(product.cost_price, Decimal("16.00"))
        self.assertEqual(vendor.total_orders, 3)
        self.assertEqual(vendor.total_spend, Decimal("150.00"))
        self.assertEqual(other_vendor.total_orders, 0)
        self.assertEqual(other_vendor.total_spend, Decimal("0"))
        self.assertEqual(other_stock.quantity_on_hand, Decimal("3.00"))
        self.assertEqual(JournalEntry.objects.count(), journals_before)
        movement = StockMovement.objects.get(source_ref=record.grn_number)
        self.assertEqual(movement.product_id, product.pk)
        self.assertEqual(movement.quantity, Decimal("4.00"))
        self.assertEqual(movement.quantity_before, Decimal("6.00"))
        self.assertEqual(movement.quantity_after, Decimal("10.00"))
        self.assertEqual(movement.created_by_id, user.pk)

        again = client.post(f"/api/purchase/grns/{record.pk}/post/", {}, format="json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(again.data["detail"], "GRN must be Confirmed before posting.")
        stock.refresh_from_db()
        vendor.refresh_from_db()
        product.refresh_from_db()
        self.assertEqual(stock.quantity_on_hand, Decimal("10.00"))
        self.assertEqual(vendor.total_orders, 3)
        self.assertEqual(vendor.total_spend, Decimal("150.00"))
        self.assertEqual(product.cost_price, Decimal("16.00"))
        self.assertEqual(StockMovement.objects.filter(source_ref=record.grn_number).count(), 1)
        self.assertEqual(JournalEntry.objects.count(), journals_before)


def staff_user(*labels):
    user = grant(make_user(), *labels)
    user.is_staff = True
    user.save(update_fields=["is_staff"])
    return user


def admin_form_data(response, **overrides):
    form = response.context["adminform"].form
    data = {}
    for name in form.fields:
        value = form[name].value()
        data[name] = "" if value is None else str(value)
    for name, value in overrides.items():
        data[name] = "" if value is None else str(value)
    data["_save"] = "Save"
    return data


class SupplierAdminBankTests(TestCase):
    def setUp(self):
        self.record = Supplier.objects.create(
            name="Ada Supplies",
            kra_pin="PIN-SECURE-123",
            vat_number="VAT-SECURE-9",
            bank_name="Secure Bank",
            account_number="ACCT-998877",
            account_name="Ada Settlement",
        )
        self.change_url = reverse("admin:Purchase_supplier_change", args=[self.record.pk])
        self.list_url = reverse("admin:Purchase_supplier_changelist")

    def test_ordinary_staff_cannot_see_or_post_bank_fields(self):
        client = Client()
        client.force_login(staff_user("Purchase.view_supplier", "Purchase.change_supplier"))
        listing = client.get(self.list_url)
        self.assertEqual(listing.status_code, 200)
        self.assertNotContains(listing, "PIN-SECURE-123")
        self.assertNotContains(listing, "ACCT-998877")
        search = client.get(self.list_url, {"q": "PIN-SECURE-123"})
        self.assertNotContains(search, "Ada Supplies")

        page = client.get(self.change_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "PIN-SECURE-123")
        self.assertNotContains(page, "Secure Bank")
        self.assertNotContains(page, "ACCT-998877")
        posted = client.post(self.change_url, admin_form_data(
            page, name="Ada Trading", kra_pin="STOLEN", bank_name="Equity", account_number="000",
        ))
        self.assertEqual(posted.status_code, 302)
        self.record.refresh_from_db()
        self.assertEqual(self.record.name, "Ada Trading")
        self.assertEqual(self.record.kra_pin, "PIN-SECURE-123")
        self.assertEqual(self.record.bank_name, "Secure Bank")
        self.assertEqual(self.record.account_number, "ACCT-998877")

    def test_read_only_bank_permission_shows_values_and_rejects_posts(self):
        client = Client()
        client.force_login(staff_user(
            "Purchase.view_supplier", "Purchase.change_supplier", "Purchase.view_supplier_bank",
        ))
        page = client.get(self.change_url)
        self.assertContains(page, "PIN-SECURE-123")
        self.assertContains(page, "Secure Bank")
        self.assertContains(page, "ACCT-998877")
        found = client.get(self.list_url, {"q": "PIN-SECURE-123"})
        self.assertContains(found, "Ada Supplies")
        posted = client.post(self.change_url, admin_form_data(page, bank_name="Equity", account_number="000"))
        self.assertEqual(posted.status_code, 302)
        self.record.refresh_from_db()
        self.assertEqual(self.record.bank_name, "Secure Bank")
        self.assertEqual(self.record.account_number, "ACCT-998877")

    def test_write_only_bank_permission_hides_stored_values_and_saves_new_ones(self):
        client = Client()
        client.force_login(staff_user(
            "Purchase.view_supplier", "Purchase.change_supplier", "Purchase.change_supplier_bank",
        ))
        page = client.get(self.change_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "PIN-SECURE-123")
        self.assertNotContains(page, "Secure Bank")
        self.assertNotContains(page, "ACCT-998877")
        posted = client.post(self.change_url, admin_form_data(page, bank_name="Equity"))
        self.assertEqual(posted.status_code, 302, posted.content[:500])
        self.record.refresh_from_db()
        self.assertEqual(self.record.bank_name, "Equity")
        self.assertEqual(self.record.kra_pin, "PIN-SECURE-123")
        self.assertEqual(self.record.account_number, "ACCT-998877")

    def test_both_bank_permissions_can_read_and_change(self):
        client = Client()
        client.force_login(staff_user(
            "Purchase.view_supplier", "Purchase.change_supplier",
            "Purchase.view_supplier_bank", "Purchase.change_supplier_bank",
        ))
        page = client.get(self.change_url)
        self.assertContains(page, "Secure Bank")
        posted = client.post(self.change_url, admin_form_data(page, vat_number="VAT-NEW"))
        self.assertEqual(posted.status_code, 302)
        self.record.refresh_from_db()
        self.assertEqual(self.record.vat_number, "VAT-NEW")
        self.assertEqual(self.record.bank_name, "Secure Bank")

    def test_staff_without_supplier_change_cannot_post_the_form(self):
        client = Client()
        client.force_login(staff_user("Purchase.view_supplier"))
        page = client.get(self.change_url)
        self.assertEqual(page.status_code, 200)
        self.assertNotContains(page, "PIN-SECURE-123")
        posted = client.post(self.change_url, {"name": "Hijack", "bank_name": "Equity", "kra_pin": "STOLEN"})
        self.assertEqual(posted.status_code, 403)
        self.record.refresh_from_db()
        self.assertEqual(self.record.name, "Ada Supplies")
        self.assertEqual(self.record.bank_name, "Secure Bank")

    def test_superuser_can_read_and_update_bank_and_tax_fields(self):
        user = make_user(superuser=True)
        api = APIClient()
        api.force_authenticate(user=user)
        detail = api.get(f"/api/purchase/suppliers/{self.record.pk}/")
        self.assertEqual(detail.data["kra_pin"], "PIN-SECURE-123")
        self.assertEqual(detail.data["vat_number"], "VAT-SECURE-9")
        self.assertEqual(detail.data["bank_name"], "Secure Bank")
        self.assertEqual(detail.data["account_number"], "ACCT-998877")
        self.assertEqual(detail.data["account_name"], "Ada Settlement")

        client = Client()
        client.force_login(user)
        page = client.get(self.change_url)
        self.assertContains(page, "PIN-SECURE-123")
        self.assertContains(page, "VAT-SECURE-9")
        self.assertContains(page, "Secure Bank")
        self.assertContains(page, "ACCT-998877")
        self.assertContains(page, "Ada Settlement")

        written = api.patch(
            f"/api/purchase/suppliers/{self.record.pk}/",
            {"vat_number": "VAT-SUPER"},
            format="json",
        )
        self.assertEqual(written.data["vat_number"], "VAT-SUPER")
        self.assertEqual(written.data["kra_pin"], "PIN-SECURE-123")
        self.record.refresh_from_db()
        self.assertEqual(self.record.vat_number, "VAT-SUPER")
        self.assertEqual(self.record.kra_pin, "PIN-SECURE-123")
        self.assertEqual(self.record.bank_name, "Secure Bank")
