from datetime import date
from decimal import Decimal

from django.test import TestCase
from rest_framework.test import APIClient

from apps.AR.models import Customer, Invoice, Receipt
from apps.Finance.models import JournalEntry
from apps.Users.tests import assert_protected, grant, make_user

ENDPOINTS = [
    ("get", "/api/ar/dashboard/", ("AR.view_receipt", "AR.view_invoice")),
    ("get", "/api/ar/aging/", ("AR.view_receipt", "AR.view_invoice")),
    ("get", "/api/ar/customers/", ("AR.view_customer",)),
    ("post", "/api/ar/customers/", ("AR.add_customer",)),
    ("get", "/api/ar/customers/999999/", ("AR.view_customer_tax",)),
    ("put", "/api/ar/customers/999999/", ("AR.view_customer_tax",)),
    ("get", "/api/ar/customers/999999/statement/", ("AR.view_customer_tax",)),
    ("get", "/api/ar/invoices/", ("AR.view_receipt", "AR.view_invoice")),
    ("post", "/api/ar/invoices/", ("AR.add_invoice",)),
    ("get", "/api/ar/invoices/999999/", ("AR.view_receipt", "AR.view_invoice")),
    ("post", "/api/ar/invoices/999999/approve/", ("AR.approve_invoice",)),
    ("post", "/api/ar/invoices/999999/send/", ("AR.send_invoice",)),
    ("post", "/api/ar/invoices/999999/collect/", ("AR.add_receipt",)),
    ("post", "/api/ar/invoices/999999/cancel/", ("AR.cancel_invoice",)),
    ("post", "/api/ar/invoices/999999/credit-note/", ("AR.issue_credit_note",)),
    ("get", "/api/ar/receipts/", ("AR.view_receipt", "AR.view_invoice")),
]


def collectible_invoice():
    customer = Customer.objects.create(name="Fixture Customer")
    return Invoice.objects.create(
        customer=customer,
        invoice_date=date(2026, 3, 1),
        due_date=date(2026, 3, 31),
        subtotal=Decimal("80.00"),
        total_amount=Decimal("80.00"),
        status=Invoice.Status.APPROVED,
    )


class AREndpointPermissionTests(TestCase):
    def test_every_protected_ar_endpoint(self):
        for method, url, perms in ENDPOINTS:
            with self.subTest(method=method, url=url):
                assert_protected(self, method, url, perms)

    def test_rejected_collection_does_not_write(self):
        invoice = collectible_invoice()
        url = f"/api/ar/invoices/{invoice.pk}/collect/"
        payload = {"amount": "30.00", "reference": "REJECTED"}
        anonymous = APIClient()
        denied = APIClient()
        denied.force_authenticate(user=grant(make_user(), "AR.view_customer"))
        for client in (anonymous, denied):
            response = client.post(url, payload, format="json")
            self.assertIn(response.status_code, (401, 403))
        invoice.refresh_from_db()
        self.assertEqual(invoice.status, Invoice.Status.APPROVED)
        self.assertEqual(invoice.amount_collected, Decimal("0"))
        self.assertEqual(Receipt.objects.count(), 0)
        self.assertEqual(JournalEntry.objects.count(), 0)

    def test_permitted_user_and_superuser_can_collect(self):
        for superuser in (False, True):
            with self.subTest(superuser=superuser):
                invoice = collectible_invoice()
                user = make_user(superuser=superuser)
                if not superuser:
                    user = grant(user, "AR.add_receipt")
                client = APIClient()
                client.force_authenticate(user=user)
                response = client.post(
                    f"/api/ar/invoices/{invoice.pk}/collect/",
                    {"amount": "30.00", "reference": "ALLOWED"},
                    format="json",
                )
                self.assertEqual(response.status_code, 200, getattr(response, "data", None))
                invoice.refresh_from_db()
                self.assertEqual(invoice.status, Invoice.Status.PARTIALLY_COLLECTED)
                self.assertEqual(invoice.amount_collected, Decimal("30.00"))
