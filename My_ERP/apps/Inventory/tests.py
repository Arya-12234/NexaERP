from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.Finance.models import JournalEntry
from apps.Inventory.models import Category, Product, Warehouse, WarehouseInventory
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/inventory/dashboard/", ("Inventory.view_product",)),
    ("get", "/api/inventory/valuation/", ("Inventory.view_product",)),
    ("get", "/api/inventory/reorder-alerts/", ("Inventory.view_product",)),
    ("get", "/api/inventory/categories/", ("Inventory.view_category",)),
    ("post", "/api/inventory/categories/", ("Inventory.add_category",)),
    ("get", "/api/inventory/categories/999999/", ("Inventory.view_category",)),
    ("put", "/api/inventory/categories/999999/", ("Inventory.change_category",)),
    ("patch", "/api/inventory/categories/999999/", ("Inventory.change_category",)),
    ("get", "/api/inventory/warehouses/", ("Inventory.view_warehouse",)),
    ("post", "/api/inventory/warehouses/", ("Inventory.add_warehouse",)),
    ("put", "/api/inventory/warehouses/999999/", ("Inventory.change_warehouse",)),
    ("patch", "/api/inventory/warehouses/999999/", ("Inventory.change_warehouse",)),
    ("get", "/api/inventory/products/", ("Inventory.view_product",)),
    ("post", "/api/inventory/products/", ("Inventory.add_product",)),
    ("get", "/api/inventory/products/999999/", ("Inventory.view_product",)),
    ("put", "/api/inventory/products/999999/", ("Inventory.change_product",)),
    ("patch", "/api/inventory/products/999999/", ("Inventory.change_product",)),
    ("post", "/api/inventory/products/999999/receive/", ("Inventory.receive_stock",)),
    ("post", "/api/inventory/products/999999/issue/", ("Inventory.issue_stock",)),
    ("post", "/api/inventory/products/999999/transfer/", ("Inventory.transfer_stock",)),
    ("post", "/api/inventory/products/999999/adjust/", ("Inventory.adjust_stock",)),
    ("get", "/api/inventory/movements/", ("Inventory.view_stockmovement",)),
    ("get", "/api/inventory/adjustments/", ("Inventory.view_stockadjustment",)),
    ("get", "/api/inventory/pos/", ("Inventory.view_purchaseorder",)),
    ("post", "/api/inventory/pos/", ("Inventory.add_purchaseorder",)),
    ("get", "/api/inventory/pos/999999/", ("Inventory.view_purchaseorder",)),
    ("post", "/api/inventory/pos/999999/approve/", ("Inventory.approve_purchaseorder",)),
    ("post", "/api/inventory/pos/999999/receive/", ("Inventory.receive_purchaseorder",)),
    ("post", "/api/inventory/pos/999999/cancel/", ("Inventory.cancel_purchaseorder",)),
]


def stock_fixture():
    category = Category.objects.create(name="Hardware")
    warehouse = Warehouse.objects.create(name="Main", code="MAIN")
    product = Product.objects.create(sku="BOLT-1", name="Bolt", category=category, cost_price=Decimal("10.00"))
    inventory = WarehouseInventory.objects.create(product=product, warehouse=warehouse, quantity_on_hand=Decimal("5"))
    return product, warehouse, inventory


class InventoryPermissionTests(TestCase):
    def test_every_inventory_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_receipt_does_not_change_stock_or_journals(self):
        product, warehouse, inventory = stock_fixture()
        before_qty = inventory.quantity_on_hand
        before_journals = JournalEntry.objects.count()
        payload = {"warehouse": warehouse.pk, "quantity": "4", "unit_cost": "12"}
        denied = APIClient()
        denied.force_authenticate(user=grant(make_user(), "Inventory.change_product"))
        for client in (APIClient(), denied):
            response = client.post(f"/api/inventory/products/{product.pk}/receive/", payload, format="json")
            self.assertIn(response.status_code, (401, 403))
        inventory.refresh_from_db()
        self.assertEqual(inventory.quantity_on_hand, before_qty)
        self.assertEqual(JournalEntry.objects.count(), before_journals)

    def test_authorized_receipt_increases_stock(self):
        product, warehouse, inventory = stock_fixture()
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Inventory.receive_stock"))
        response = client.post(
            f"/api/inventory/products/{product.pk}/receive/",
            {"warehouse": warehouse.pk, "quantity": "4", "unit_cost": "12", "date": str(date(2026, 3, 19))},
            format="json",
        )
        self.assertEqual(response.status_code, 200, getattr(response, "data", None))
        inventory.refresh_from_db()
        self.assertEqual(inventory.quantity_on_hand, Decimal("9"))
