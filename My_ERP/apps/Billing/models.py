from django.conf import settings
from django.db import models


class Checkout(models.Model):
    """One attempt to pay for a NexaERP subscription. A row here is not a receipt."""

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        PAID = "paid", "Paid"
        FAILED = "failed", "Failed"
        REVERSED = "reversed", "Reversed"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="subscription_checkouts",
    )
    plan = models.CharField(max_length=32)
    interval = models.CharField(max_length=16)
    amount_kes = models.DecimalField(max_digits=12, decimal_places=2)
    amount_minor = models.PositiveBigIntegerField()
    currency = models.CharField(max_length=3, default="KES")
    reference = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING)
    reason = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    verified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["user", "status"], name="billing_checkout_user_status"),
        ]
        constraints = [
            models.CheckConstraint(
                check=models.Q(plan__in=["starter", "professional"], interval__in=["monthly", "annual"]),
                name="billing_checkout_plan_known",
            ),
            models.CheckConstraint(
                check=models.Q(status__in=["pending", "paid", "failed", "reversed"]),
                name="billing_checkout_status_known",
            ),
            models.CheckConstraint(check=models.Q(currency="KES"), name="billing_checkout_currency_kes"),
            models.CheckConstraint(check=models.Q(amount_kes__gt=0), name="billing_checkout_amount_positive"),
            models.CheckConstraint(check=models.Q(amount_minor__gt=0), name="billing_checkout_minor_positive"),
        ]

    def __str__(self):
        return self.reference


class SubscriptionPeriod(models.Model):
    """The coverage purchased by one verified checkout. A repeated webhook does not add another row."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="subscription_periods",
    )
    checkout = models.OneToOneField(
        Checkout,
        on_delete=models.PROTECT,
        related_name="period",
    )
    plan = models.CharField(max_length=32)
    interval = models.CharField(max_length=16)
    starts_on = models.DateField()
    ends_on = models.DateField()

    class Meta:
        constraints = [
            models.CheckConstraint(
                check=models.Q(plan__in=["starter", "professional"], interval__in=["monthly", "annual"]),
                name="billing_period_plan_known",
            ),
            models.CheckConstraint(
                check=models.Q(ends_on__gte=models.F("starts_on")),
                name="billing_period_ordered",
            ),
        ]

    def __str__(self):
        return f"{self.user_id} {self.starts_on} {self.ends_on}"


class SubscriptionReceipt(models.Model):
    """A PAID subscription receipt. This is not a Finance invoice or an AP vendor payment."""

    PAID = "PAID"

    number = models.CharField(max_length=64, unique=True)
    checkout = models.OneToOneField(
        Checkout,
        on_delete=models.PROTECT,
        related_name="receipt",
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="subscription_receipts",
    )
    customer_name = models.CharField(max_length=255)
    customer_email = models.EmailField()
    plan = models.CharField(max_length=32)
    interval = models.CharField(max_length=16)
    amount_kes = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3, default="KES")
    paid_on = models.DateField()
    paystack_reference = models.CharField(max_length=64, unique=True)
    status = models.CharField(max_length=8, default=PAID)
    coverage_start = models.DateField()
    coverage_end = models.DateField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-paid_on", "-id"]
        indexes = [
            models.Index(fields=["user", "paid_on"], name="billing_receipt_user_paid"),
        ]
        constraints = [
            models.CheckConstraint(check=models.Q(status="PAID"), name="billing_receipt_status_paid"),
            models.CheckConstraint(
                check=models.Q(plan__in=["starter", "professional"], interval__in=["monthly", "annual"]),
                name="billing_receipt_plan_known",
            ),
            models.CheckConstraint(check=models.Q(currency="KES"), name="billing_receipt_currency_kes"),
            models.CheckConstraint(check=models.Q(amount_kes__gt=0), name="billing_receipt_amount_positive"),
            models.CheckConstraint(
                check=models.Q(coverage_end__gte=models.F("coverage_start")),
                name="billing_receipt_coverage_ordered",
            ),
        ]

    def __str__(self):
        return self.number
