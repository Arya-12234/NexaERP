import hashlib
import hmac
import json
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from apps.AP.models import Payment as VendorPayment
from apps.AR.models import Receipt as CustomerReceipt
import apps.Billing.documents as documents
import apps.Billing.services as services
from apps.Billing.catalogue import minor_units, price_for
from apps.Billing.documents import render_receipt_pdf
from apps.Billing.models import Checkout, SubscriptionPeriod, SubscriptionReceipt
from apps.Finance.models import JournalEntry
from apps.Users.models import UserOnboarding
from apps.Users.tests import make_user

SECRET = "test-secret"
PAID_AT = "2026-12-15T22:30:00.000Z"


class StubResponse:
    def __init__(self, status_code, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class PaystackStub:
    def __init__(self):
        self.verify = {}
        self.initialize_status = 200
        self.initialize_url = "https://checkout.paystack.com/test-session"
        self.calls = []

    def __call__(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if url.endswith("/transaction/initialize"):
            payload = kwargs["json"]
            if self.initialize_status >= 400:
                return StubResponse(self.initialize_status, {"status": False})
            return StubResponse(
                200,
                {
                    "status": True,
                    "data": {
                        "authorization_url": self.initialize_url,
                        "reference": payload["reference"],
                    },
                },
            )
        if "/transaction/verify/" in url:
            reference = url.rsplit("/", 1)[-1]
            if reference not in self.verify:
                return StubResponse(404, {"status": False})
            return StubResponse(200, {"status": True, "data": dict(self.verify[reference])})
        raise AssertionError(url)


def client_for(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def named_user():
    user = make_user()
    user.first_name = "Amina"
    user.last_name = "Kariuki"
    user.save(update_fields=["first_name", "last_name"])
    return user


def pending_checkout(user, plan="starter", interval="monthly"):
    amount = price_for(plan, interval)
    return Checkout.objects.create(
        user=user,
        plan=plan,
        interval=interval,
        amount_kes=amount,
        amount_minor=minor_units(amount),
        currency="KES",
        reference=f"nexa_{uuid4().hex}",
    )


def success_remote(checkout, user, **overrides):
    data = {
        "status": "success",
        "reference": checkout.reference,
        "amount": checkout.amount_minor,
        "currency": "KES",
        "paid_at": PAID_AT,
        "customer": {"email": user.email},
    }
    data.update(overrides)
    return data


def post_webhook(client, reference, secret=SECRET, raw=None):
    body = raw if raw is not None else json.dumps(
        {"event": "charge.success", "data": {"reference": reference}}
    ).encode()
    signature = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()
    return client.post(
        "/api/billing/paystack/webhook/",
        data=body,
        content_type="application/json",
        HTTP_X_PAYSTACK_SIGNATURE=signature,
    )


@override_settings(
    PAYSTACK_SECRET_KEY=SECRET,
    PAYSTACK_CALLBACK_URL="http://localhost:3000/home",
)
class SubscriptionBillingTests(TestCase):
    def test_catalogue_charges_a_year_not_one_discounted_month(self):
        self.assertEqual(price_for("starter", "monthly"), Decimal("8500.00"))
        self.assertEqual(price_for("starter", "annual"), Decimal("6800.00") * 12)
        self.assertEqual(price_for("professional", "monthly"), Decimal("18500.00"))
        self.assertEqual(price_for("professional", "annual"), Decimal("14800.00") * 12)
        self.assertEqual(minor_units(price_for("professional", "annual")), 17760000)

    def test_checkout_uses_the_server_amount_and_rejects_enterprise(self):
        user = named_user()
        stub = PaystackStub()
        with patch("apps.Billing.paystack.requests.request", stub):
            rejected = client_for(user).post(
                "/api/billing/checkout/",
                {"plan": "enterprise", "interval": "annual", "amount": 1},
                format="json",
            )
            started = client_for(user).post(
                "/api/billing/checkout/",
                {"plan": "starter", "interval": "annual", "amount": 1, "amount_kes": "6800.00"},
                format="json",
            )
        self.assertEqual(rejected.status_code, 400)
        self.assertEqual(Checkout.objects.count(), 1)
        self.assertEqual(started.status_code, 201)
        self.assertEqual(started.data["amount_kes"], "81600.00")
        self.assertEqual(started.data["currency"], "KES")
        self.assertEqual(started.data["status"], "pending")
        self.assertIsNone(started.data["receipt"])
        self.assertTrue(started.data["authorization_url"].startswith("https://checkout.paystack.com/"))
        sent = stub.calls[0][2]["json"]
        self.assertEqual(sent["amount"], 8160000)
        self.assertEqual(sent["currency"], "KES")
        self.assertEqual(sent["email"], user.email)
        self.assertEqual(stub.calls[0][2]["headers"]["Authorization"], f"Bearer {SECRET}")
        self.assertNotIn(SECRET, started.content.decode())

    def test_inactive_or_unconfigured_checkout_takes_no_payment(self):
        user = named_user()
        user.is_active = False
        user.save(update_fields=["is_active"])
        stub = PaystackStub()
        with patch("apps.Billing.paystack.requests.request", stub):
            inactive = client_for(user).post(
                "/api/billing/checkout/",
                {"plan": "starter", "interval": "monthly"},
                format="json",
            )
        self.assertEqual(inactive.status_code, 403)
        self.assertEqual(stub.calls, [])
        self.assertEqual(Checkout.objects.count(), 0)

        with override_settings(PAYSTACK_SECRET_KEY=""):
            with patch("apps.Billing.paystack.requests.request", stub):
                missing = client_for(named_user()).post(
                    "/api/billing/checkout/",
                    {"plan": "professional", "interval": "monthly"},
                    format="json",
                )
        self.assertEqual(missing.status_code, 503)
        self.assertEqual(Checkout.objects.count(), 0)
        self.assertEqual(stub.calls, [])

    def test_verified_payment_creates_a_paid_receipt_pdf(self):
        user = named_user()
        flags = (user.is_active, user.is_staff, user.is_superuser, user.groups.count())
        journals = JournalEntry.objects.count()
        vendor_payments = VendorPayment.objects.count()
        customer_receipts = CustomerReceipt.objects.count()
        checkout = pending_checkout(user, interval="annual")
        stub = PaystackStub()
        stub.verify[checkout.reference] = success_remote(checkout, user)
        with patch("apps.Billing.services.timezone.localdate", return_value=date(2020, 1, 1)):
            with patch("apps.Billing.paystack.requests.request", stub):
                verified = client_for(user).post(
                    f"/api/billing/checkout/{checkout.reference}/verify/",
                    {"status": "success", "amount": 1},
                    format="json",
                )
                document = client_for(user).get(f"/api/billing/receipts/{verified.data['receipt']['number']}/pdf/")
                history = client_for(user).get("/api/billing/receipts/")
        self.assertEqual(verified.status_code, 200)
        receipt = verified.data["receipt"]
        self.assertEqual(receipt["status"], "PAID")
        self.assertEqual(receipt["customer_name"], "Amina Kariuki")
        self.assertEqual(receipt["customer_email"], user.email)
        self.assertEqual(receipt["plan_label"], "Starter")
        self.assertEqual(receipt["interval_label"], "Annual")
        self.assertEqual(receipt["amount_kes"], "81600.00")
        self.assertEqual(receipt["paid_on"], "2026-12-16")
        self.assertEqual(receipt["paystack_reference"], checkout.reference)
        self.assertEqual(receipt["coverage_start"], "2026-12-16")
        self.assertEqual(receipt["coverage_end"], "2027-12-15")
        self.assertEqual(SubscriptionReceipt.objects.count(), 1)
        self.assertEqual(SubscriptionPeriod.objects.count(), 1)
        self.assertEqual(document.status_code, 200)
        self.assertEqual(document["Content-Type"], "application/pdf")
        self.assertIn(f'filename="{receipt["number"]}.pdf"', document["Content-Disposition"])
        self.assertTrue(document.content.startswith(b"%PDF"))
        for required in (
            b"NexaERP",
            b"nexaerp.contact@gmail.com",
            b"Westlands Business Park, Nairobi, Kenya",
            b"+254 700 000 000",
            receipt["number"].encode(),
            b"Amina Kariuki",
            user.email.encode(),
            b"Starter",
            b"Annual",
            b"KES 81,600.00",
            b"16 Dec 2026",
            checkout.reference.encode(),
            b"PAID",
            b"15 Dec 2027",
        ):
            self.assertIn(required, document.content)
        self.assertEqual(history.status_code, 200)
        self.assertEqual([row["number"] for row in history.data], [receipt["number"]])
        user.refresh_from_db()
        self.assertEqual((user.is_active, user.is_staff, user.is_superuser, user.groups.count()), flags)
        self.assertFalse(UserOnboarding.objects.filter(user=user).exists())
        self.assertEqual(JournalEntry.objects.count(), journals)
        self.assertEqual(VendorPayment.objects.count(), vendor_payments)
        self.assertEqual(CustomerReceipt.objects.count(), customer_receipts)
        self.assertEqual(SubscriptionReceipt._meta.app_label, "Billing")

    def test_renderer_and_database_reject_an_unpaid_receipt(self):
        with self.assertRaises(ValueError):
            render_receipt_pdf(SimpleNamespace(status="PENDING"))
        user = named_user()
        checkout = pending_checkout(user)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                SubscriptionReceipt.objects.create(
                    number="NX-RCP-UNPAID",
                    checkout=checkout,
                    user=user,
                    customer_name="Amina Kariuki",
                    customer_email=user.email,
                    plan="starter",
                    interval="monthly",
                    amount_kes=checkout.amount_kes,
                    paid_on=date(2026, 12, 16),
                    paystack_reference=checkout.reference,
                    status="UNPAID",
                    coverage_start=date(2026, 12, 16),
                    coverage_end=date(2027, 1, 15),
                )
        self.assertEqual(SubscriptionReceipt.objects.count(), 0)

    def test_duplicate_webhook_keeps_one_receipt_and_one_period(self):
        user = named_user()
        checkout = pending_checkout(user)
        stub = PaystackStub()
        stub.verify[checkout.reference] = success_remote(checkout, user)
        with patch("apps.Billing.paystack.requests.request", stub):
            first = post_webhook(APIClient(), checkout.reference)
            second = post_webhook(APIClient(), checkout.reference)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.data["receipt"], second.data["receipt"])
        self.assertEqual(SubscriptionReceipt.objects.count(), 1)
        self.assertEqual(SubscriptionPeriod.objects.count(), 1)
        period = SubscriptionPeriod.objects.get()
        self.assertEqual(period.starts_on, date(2026, 12, 16))
        self.assertEqual(period.ends_on, date(2027, 1, 15))

    def test_a_later_success_extends_coverage_once(self):
        user = named_user()
        first = pending_checkout(user)
        second = pending_checkout(user)
        stub = PaystackStub()
        stub.verify[first.reference] = success_remote(first, user)
        stub.verify[second.reference] = success_remote(second, user)
        with patch("apps.Billing.paystack.requests.request", stub):
            post_webhook(APIClient(), first.reference)
            post_webhook(APIClient(), second.reference)
            post_webhook(APIClient(), second.reference)
        periods = list(SubscriptionPeriod.objects.order_by("starts_on"))
        self.assertEqual(len(periods), 2)
        self.assertEqual(periods[1].starts_on, date(2027, 1, 16))
        self.assertEqual(periods[1].ends_on, date(2027, 2, 15))
        self.assertEqual(SubscriptionReceipt.objects.count(), 2)

    def test_webhook_event_name_does_not_make_an_unsuccessful_payment_paid(self):
        user = named_user()
        cases = {
            "failed": "failed",
            "abandoned": "failed",
            "pending": "pending",
            "processing": "pending",
            "reversed": "reversed",
        }
        for remote_status, expected in cases.items():
            with self.subTest(remote_status=remote_status):
                checkout = pending_checkout(user)
                stub = PaystackStub()
                stub.verify[checkout.reference] = success_remote(checkout, user, status=remote_status)
                with patch("apps.Billing.paystack.requests.request", stub):
                    response = post_webhook(APIClient(), checkout.reference)
                checkout.refresh_from_db()
                self.assertEqual(response.status_code, 200)
                self.assertEqual(checkout.status, expected)
                self.assertFalse(SubscriptionReceipt.objects.filter(checkout=checkout).exists())

        annual = pending_checkout(user, interval="annual")
        mismatches = {
            "amount_mismatch": success_remote(annual, user, amount=680000),
            "currency_mismatch": success_remote(annual, user, currency="USD"),
            "email_mismatch": success_remote(annual, user, customer={"email": "other@example.com"}),
            "reference_mismatch": success_remote(annual, user, reference="nexa_other"),
        }
        for reason, remote in mismatches.items():
            with self.subTest(reason=reason):
                checkout = pending_checkout(user, interval="annual")
                remote["reference"] = checkout.reference if reason != "reference_mismatch" else remote["reference"]
                remote["amount"] = checkout.amount_minor if reason != "amount_mismatch" else remote["amount"]
                stub = PaystackStub()
                stub.verify[checkout.reference] = remote
                with patch("apps.Billing.paystack.requests.request", stub):
                    post_webhook(APIClient(), checkout.reference)
                checkout.refresh_from_db()
                self.assertEqual(checkout.status, "failed")
                self.assertEqual(checkout.reason, reason)
                self.assertFalse(SubscriptionReceipt.objects.filter(checkout=checkout).exists())

    def test_bad_signature_does_not_verify_or_create_a_receipt(self):
        user = named_user()
        checkout = pending_checkout(user)
        stub = PaystackStub()
        stub.verify[checkout.reference] = success_remote(checkout, user)
        raw = json.dumps({"event": "charge.success", "data": {"reference": checkout.reference}}).encode()
        with patch("apps.Billing.paystack.requests.request", stub):
            missing = APIClient().post(
                "/api/billing/paystack/webhook/",
                data=raw,
                content_type="application/json",
            )
            wrong = APIClient().post(
                "/api/billing/paystack/webhook/",
                data=raw,
                content_type="application/json",
                HTTP_X_PAYSTACK_SIGNATURE="0" * 128,
            )
            signature = hmac.new(SECRET.encode(), raw, hashlib.sha512).hexdigest()
            tampered = APIClient().post(
                "/api/billing/paystack/webhook/",
                data=raw + b" ",
                content_type="application/json",
                HTTP_X_PAYSTACK_SIGNATURE=signature,
            )
        self.assertEqual(missing.status_code, 401)
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(tampered.status_code, 401)
        self.assertEqual(stub.calls, [])
        checkout.refresh_from_db()
        self.assertEqual(checkout.status, "pending")
        self.assertEqual(SubscriptionReceipt.objects.count(), 0)

    def test_receipt_access_is_limited_to_the_paying_customer(self):
        owner = named_user()
        other = named_user()
        checkout = pending_checkout(owner)
        stub = PaystackStub()
        stub.verify[checkout.reference] = success_remote(checkout, owner)
        with patch("apps.Billing.paystack.requests.request", stub):
            owned = client_for(owner).post(f"/api/billing/checkout/{checkout.reference}/verify/", {}, format="json")
        number = owned.data["receipt"]["number"]
        self.assertEqual(APIClient().get(f"/api/billing/receipts/{number}/pdf/").status_code, 401)
        self.assertEqual(APIClient().get("/api/billing/receipts/").status_code, 401)
        self.assertEqual(APIClient().post("/api/billing/checkout/", {}, format="json").status_code, 401)
        self.assertEqual(client_for(other).get(f"/api/billing/receipts/{number}/pdf/").status_code, 404)
        self.assertEqual(client_for(other).get("/api/billing/receipts/").data, [])
        self.assertEqual(
            client_for(other).post(f"/api/billing/checkout/{checkout.reference}/verify/", {}, format="json").status_code,
            404,
        )
        self.assertEqual(SubscriptionReceipt.objects.count(), 1)

    def test_receipt_code_stays_out_of_finance_and_vendor_payments(self):
        root = Path(__file__).resolve().parent
        for name in ("documents.py", "services.py", "views.py", "models.py"):
            source = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("apps.Finance", source)
            self.assertNotIn("apps.AP", source)
            self.assertNotIn("apps.AR", source)
        self.assertNotIn("apps.Finance", Path(documents.__file__).read_text(encoding="utf-8"))
        self.assertNotIn("apps.Finance", Path(services.__file__).read_text(encoding="utf-8"))

    def test_initialize_failure_does_not_issue_a_receipt(self):
        user = named_user()
        stub = PaystackStub()
        stub.initialize_url = "https://evil.example/steal"
        with patch("apps.Billing.paystack.requests.request", stub):
            response = client_for(user).post(
                "/api/billing/checkout/",
                {"plan": "professional", "interval": "monthly"},
                format="json",
            )
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("evil.example", response.content.decode())
        checkout = Checkout.objects.get()
        self.assertEqual(checkout.status, "failed")
        self.assertEqual(SubscriptionReceipt.objects.count(), 0)
