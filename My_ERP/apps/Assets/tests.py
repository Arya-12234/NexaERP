from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.Assets.models import Asset, AssetCategory
from apps.Finance.models import JournalEntry
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/assets/categories/", ("Assets.view_assetcategory",)),
    ("post", "/api/assets/categories/", ("Assets.add_assetcategory",)),
    ("get", "/api/assets/categories/999999/", ("Assets.view_assetcategory",)),
    ("put", "/api/assets/categories/999999/", ("Assets.change_assetcategory",)),
    ("patch", "/api/assets/categories/999999/", ("Assets.change_assetcategory",)),
    ("delete", "/api/assets/categories/999999/", ("Assets.delete_assetcategory",)),
    ("get", "/api/assets/", ("Assets.view_asset",)),
    ("post", "/api/assets/", ("Assets.add_asset",)),
    ("get", "/api/assets/999999/", ("Assets.view_asset",)),
    ("put", "/api/assets/999999/", ("Assets.change_asset",)),
    ("patch", "/api/assets/999999/", ("Assets.change_asset",)),
    ("post", "/api/assets/999999/depreciate/", ("Assets.depreciate_asset",)),
    ("get", "/api/assets/999999/schedule/", ("Assets.view_asset",)),
    ("post", "/api/assets/999999/dispose/", ("Assets.dispose_asset",)),
    ("post", "/api/assets/999999/revalue/", ("Assets.revalue_asset",)),
    ("get", "/api/assets/999999/maintenance/", ("Assets.view_maintenancelog",)),
    ("post", "/api/assets/999999/maintenance/", ("Assets.add_maintenancelog",)),
    ("post", "/api/assets/depreciate-all/", ("Assets.depreciate_all_assets",)),
    ("get", "/api/assets/summary/", ("Assets.view_asset",)),
]


def asset():
    category = AssetCategory.objects.create(name="Computers")
    return Asset.objects.create(
        name="Laptop",
        category=category,
        cost=Decimal("1000.00"),
        purchase_date=date(2026, 1, 1),
        in_service_date=date(2026, 1, 1),
    )


class AssetsPermissionTests(TestCase):
    def test_every_asset_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_asset_actions_do_not_change_value_status_or_journals(self):
        record = asset()
        before_journals = JournalEntry.objects.count()
        denied = APIClient()
        denied.force_authenticate(user=grant(make_user(), "Assets.change_asset"))
        actions = ("depreciate", "dispose", "revalue")
        for client in (APIClient(), denied):
            for action in actions:
                response = client.post(f"/api/assets/{record.pk}/{action}/", {"new_cost": "50", "proceeds": "10"}, format="json")
                self.assertIn(response.status_code, (401, 403))
        record.refresh_from_db()
        self.assertEqual(record.status, Asset.Status.ACTIVE)
        self.assertEqual(record.cost, Decimal("1000.00"))
        self.assertEqual(record.accumulated_depreciation, Decimal("0"))
        self.assertEqual(JournalEntry.objects.count(), before_journals)

    def test_bulk_depreciation_requires_its_own_permission(self):
        record = asset()
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "Assets.depreciate_asset"))
        response = client.post("/api/assets/depreciate-all/", {}, format="json")
        self.assertEqual(response.status_code, 403)
        record.refresh_from_db()
        self.assertEqual(record.accumulated_depreciation, Decimal("0"))
