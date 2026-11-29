from django.test import TestCase

from apps.Users.tests import assert_protected

REPORTS = [
    ("/api/reporting/ar-aging/", ("AR.view_invoice",)),
    ("/api/reporting/ap-aging/", ("AP.view_bill",)),
    ("/api/reporting/inventory-valuation/", ("Inventory.view_product",)),
    ("/api/reporting/stock-movements/", ("Inventory.view_stockmovement",)),
    ("/api/reporting/reorder-alerts/", ("Inventory.view_product",)),
    ("/api/reporting/sales/", ("Orders.view_salesorder",)),
    ("/api/reporting/purchase/", ("Purchase.view_supplier",)),
    ("/api/reporting/asset-register/", ("Assets.view_asset",)),
    ("/api/reporting/depreciation-schedule/", ("Assets.view_asset",)),
]


class ReportingPermissionTests(TestCase):
    def test_executive_summary_is_protected(self):
        assert_protected(self, "get", "/api/reporting/executive-summary/", ("Finance.view_executive_summary",))
        assert_protected(self, "head", "/api/reporting/executive-summary/", ("Finance.view_executive_summary",))

    def test_reports_require_the_same_permission_for_json_and_csv(self):
        for url, perms in REPORTS:
            for query in ("", "?format=json", "?format=csv"):
                with self.subTest(url=url, query=query):
                    assert_protected(self, "get", f"{url}{query}", perms)
