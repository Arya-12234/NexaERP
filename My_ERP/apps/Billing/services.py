import logging
from datetime import timedelta
from datetime import timezone as datetime_timezone
from uuid import uuid4

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from apps.Billing.catalogue import INTERVAL_LABELS, PLAN_LABELS, minor_units, price_for
from apps.Billing.models import Checkout, SubscriptionPeriod, SubscriptionReceipt
from apps.Billing.paystack import PaystackError, fetch_transaction, initialize_transaction

logger = logging.getLogger(__name__)

TERMINAL_FAILURES = {"failed", "abandoned", "cancelled", "canceled"}
REVERSALS = {"reversed", "refunded"}


def callback_url():
    base = str(getattr(settings, "PAYSTACK_CALLBACK_URL", "") or "http://localhost:3000/home").strip()
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}billing=return"


def start_checkout(user, *, plan, interval):
    amount = price_for(plan, interval)
    reference = f"nexa_{uuid4().hex}"
    checkout = Checkout.objects.create(
        user=user,
        plan=plan,
        interval=interval,
        amount_kes=amount,
        amount_minor=minor_units(amount),
        currency="KES",
        reference=reference,
    )
    try:
        authorization_url = initialize_transaction(
            email=user.email.strip(),
            amount_minor=checkout.amount_minor,
            reference=reference,
            callback_url=callback_url(),
            metadata={"user_id": user.pk, "plan": plan, "interval": interval},
        )
    except PaystackError:
        checkout.status = Checkout.Status.FAILED
        checkout.reason = "initialize_failed"
        checkout.verified_at = timezone.now()
        checkout.save(update_fields=["status", "reason", "verified_at"])
        raise
    return checkout, authorization_url


def verify_and_settle(checkout):
    remote = fetch_transaction(checkout.reference)
    if remote is None:
        return checkout
    return apply_verification(checkout.pk, remote)


def apply_verification(checkout_id, remote):
    with transaction.atomic():
        checkout = Checkout.objects.select_for_update().select_related("user").get(pk=checkout_id)
        get_user_model().objects.select_for_update().get(pk=checkout.user_id)
        existing = SubscriptionReceipt.objects.filter(checkout=checkout).first()
        if existing:
            _note_later_reversal(checkout, remote)
            if checkout.status != Checkout.Status.PAID:
                checkout.status = Checkout.Status.PAID
                checkout.verified_at = timezone.now()
                checkout.save(update_fields=["status", "verified_at"])
            return checkout

        decision = _decide(checkout, remote)
        checkout.verified_at = timezone.now()
        if decision["kind"] != "paid":
            checkout.status = decision["status"]
            checkout.reason = decision["reason"]
            checkout.save(update_fields=["status", "reason", "verified_at"])
            return checkout

        paid_on = decision["paid_on"]
        start = _coverage_start(checkout.user_id, paid_on)
        end = _coverage_end(start, checkout.interval)
        SubscriptionPeriod.objects.create(
            user=checkout.user,
            checkout=checkout,
            plan=checkout.plan,
            interval=checkout.interval,
            starts_on=start,
            ends_on=end,
        )
        receipt = SubscriptionReceipt.objects.create(
            number=f"hold-{checkout.reference}",
            checkout=checkout,
            user=checkout.user,
            customer_name=_customer_name(checkout.user),
            customer_email=checkout.user.email.strip(),
            plan=checkout.plan,
            interval=checkout.interval,
            amount_kes=checkout.amount_kes,
            currency="KES",
            paid_on=paid_on,
            paystack_reference=checkout.reference,
            status=SubscriptionReceipt.PAID,
            coverage_start=start,
            coverage_end=end,
        )
        receipt.number = f"NX-RCP-{paid_on.year}-{receipt.pk:06d}"
        receipt.save(update_fields=["number"])
        checkout.status = Checkout.Status.PAID
        checkout.reason = ""
        checkout.save(update_fields=["status", "reason", "verified_at"])
        logger.info("Subscription checkout %s recorded as paid", checkout.reference)
        return checkout


def checkout_payload(checkout):
    receipt = SubscriptionReceipt.objects.filter(checkout=checkout).first()
    return {
        "reference": checkout.reference,
        "status": checkout.status,
        "plan": checkout.plan,
        "interval": checkout.interval,
        "amount_kes": f"{checkout.amount_kes:.2f}",
        "currency": checkout.currency,
        "receipt": receipt_payload(receipt) if receipt else None,
    }


def receipt_payload(receipt):
    return {
        "number": receipt.number,
        "customer_name": receipt.customer_name,
        "customer_email": receipt.customer_email,
        "plan": receipt.plan,
        "plan_label": PLAN_LABELS[receipt.plan],
        "interval": receipt.interval,
        "interval_label": INTERVAL_LABELS[receipt.interval],
        "amount_kes": f"{receipt.amount_kes:.2f}",
        "currency": receipt.currency,
        "paid_on": receipt.paid_on.isoformat(),
        "paystack_reference": receipt.paystack_reference,
        "status": SubscriptionReceipt.PAID,
        "coverage_start": receipt.coverage_start.isoformat(),
        "coverage_end": receipt.coverage_end.isoformat(),
    }


def _note_later_reversal(checkout, remote):
    remote_status = str(remote.get("status") or "").lower()
    if remote_status not in REVERSALS or checkout.reason == "reversed_after_payment":
        return
    checkout.reason = "reversed_after_payment"
    checkout.verified_at = timezone.now()
    checkout.save(update_fields=["reason", "verified_at"])


def _decide(checkout, remote):
    remote_status = str(remote.get("status") or "").lower()
    if remote_status in REVERSALS:
        return {"kind": "unpaid", "status": Checkout.Status.REVERSED, "reason": remote_status}
    if remote_status in TERMINAL_FAILURES:
        return {"kind": "unpaid", "status": Checkout.Status.FAILED, "reason": remote_status}
    if remote_status != "success":
        reason = remote_status or "pending"
        return {"kind": "unpaid", "status": Checkout.Status.PENDING, "reason": reason[:64]}
    if str(remote.get("reference") or "") != checkout.reference:
        return {"kind": "unpaid", "status": Checkout.Status.FAILED, "reason": "reference_mismatch"}
    if str(remote.get("currency") or "").upper() != "KES":
        return {"kind": "unpaid", "status": Checkout.Status.FAILED, "reason": "currency_mismatch"}
    try:
        amount = int(remote.get("amount"))
    except (TypeError, ValueError):
        return {"kind": "unpaid", "status": Checkout.Status.FAILED, "reason": "amount_mismatch"}
    if amount != checkout.amount_minor:
        return {"kind": "unpaid", "status": Checkout.Status.FAILED, "reason": "amount_mismatch"}
    customer = remote.get("customer") if isinstance(remote.get("customer"), dict) else {}
    email = str(customer.get("email") or "").strip().casefold()
    if email != checkout.user.email.strip().casefold():
        return {"kind": "unpaid", "status": Checkout.Status.FAILED, "reason": "email_mismatch"}
    return {"kind": "paid", "paid_on": _payment_date(remote)}


def _payment_date(remote):
    parsed = parse_datetime(str(remote.get("paid_at") or ""))
    if parsed is None:
        return timezone.localdate()
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, datetime_timezone.utc)
    return timezone.localtime(parsed).date()


def _coverage_start(user_id, paid_on):
    latest = (
        SubscriptionPeriod.objects.filter(user_id=user_id)
        .order_by("-ends_on", "-id")
        .first()
    )
    if latest and latest.ends_on >= paid_on:
        return latest.ends_on + timedelta(days=1)
    return paid_on


def _coverage_end(start, interval):
    months = 12 if interval == "annual" else 1
    return _add_months(start, months) - timedelta(days=1)


def _add_months(day, months):
    import calendar

    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    last_day = calendar.monthrange(year, month)[1]
    return day.replace(year=year, month=month, day=min(day.day, last_day))


def _customer_name(user):
    full_name = f"{user.first_name} {user.last_name}".strip()
    return full_name or user.email.strip()
