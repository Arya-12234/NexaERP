from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.AP.models import Bill, Payment, Vendor
from apps.Finance.models import JournalEntry
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/ap/dashboard/", ("AP.view_payment", "AP.view_bill")),
    ("get", "/api/ap/aging/", ("AP.view_payment", "AP.view_bill")),
    ("get", "/api/ap/vendors/", ("AP.view_vendor",)),
    ("post", "/api/ap/vendors/", ("AP.add_vendor",)),
    ("get", "/api/ap/vendors/999999/", ("AP.view_vendor_bank",)),
    ("put", "/api/ap/vendors/999999/", ("AP.view_vendor_bank",)),
    ("get", "/api/ap/vendors/999999/statement/", ("AP.view_vendor_bank",)),
    ("get", "/api/ap/bills/", ("AP.view_payment", "AP.view_bill")),
    ("post", "/api/ap/bills/", ("AP.add_bill",)),
    ("get", "/api/ap/bills/999999/", ("AP.view_payment", "AP.view_bill")),
    ("post", "/api/ap/bills/999999/submit/", ("AP.submit_vendor_bill",)),
    ("post", "/api/ap/bills/999999/approve-procurement/", ("AP.approve_vendor_bill_procurement",)),
    ("post", "/api/ap/bills/999999/approve-finance/", ("AP.approve_vendor_bill",)),
    ("post", "/api/ap/bills/999999/reject/", ("AP.reject_vendor_bill",)),
    ("post", "/api/ap/bills/999999/pay/", ("AP.add_payment",)),
    ("get", "/api/ap/payments/", ("AP.view_payment", "AP.view_bill")),
]


def payable_bill():
    vendor = Vendor.objects.create(name="Fixture Vendor")
    return Bill.objects.create(
        vendor=vendor,
        bill_date=date(2026, 3, 1),
        due_date=date(2026, 3, 31),
        subtotal=Decimal("100.00"),
        total_amount=Decimal("100.00"),
        status=Bill.Status.APPROVED_FINANCE,
    )


class APEndpointPermissionTests(TestCase):
    def test_every_protected_ap_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_payment_does_not_write(self):
        bill = payable_bill()
        url = f"/api/ap/bills/{bill.pk}/pay/"
        payload = {"amount": "40.00", "reference": "REJECTED"}
        for client in (APIClient(), self.denied_client()):
            response = client.post(url, payload, format="json")
            self.assertIn(response.status_code, (401, 403))
        bill.refresh_from_db()
        self.assertEqual(bill.status, Bill.Status.APPROVED_FINANCE)
        self.assertEqual(bill.amount_paid, Decimal("0"))
        self.assertEqual(Payment.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_permitted_user_and_superuser_can_record_payment(self):
        for superuser in (False, True):
            with self.subTest(superuser=superuser):
                bill = payable_bill()
                user = make_user(superuser=superuser)
                if not superuser:
                    user = grant(user, "AP.add_payment")
                client = APIClient()
                client.force_authenticate(user=user)
                response = client.post(
                    f"/api/ap/bills/{bill.pk}/pay/",
                    {"amount": "40.00", "reference": "ALLOWED"},
                    format="json",
                )
                self.assertEqual(response.status_code, 200, getattr(response, "data", None))
                bill.refresh_from_db()
                self.assertEqual(bill.status, Bill.Status.PARTIALLY_PAID)
                self.assertEqual(bill.amount_paid, Decimal("40.00"))

    def denied_client(self):
        client = APIClient()
        client.force_authenticate(user=grant(make_user(), "AP.view_vendor"))
        return client
