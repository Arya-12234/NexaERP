# Do not apply this migration to erp_db until that database change is approved.
# Generated for Django 4.2. The test suite applies it only to its own database.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    initial = True

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="Checkout",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("plan", models.CharField(max_length=32)),
                ("interval", models.CharField(max_length=16)),
                ("amount_kes", models.DecimalField(decimal_places=2, max_digits=12)),
                ("amount_minor", models.PositiveBigIntegerField()),
                ("currency", models.CharField(default="KES", max_length=3)),
                ("reference", models.CharField(max_length=64, unique=True)),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Pending"),
                            ("paid", "Paid"),
                            ("failed", "Failed"),
                            ("reversed", "Reversed"),
                        ],
                        default="pending",
                        max_length=16,
                    ),
                ),
                ("reason", models.CharField(blank=True, max_length=64)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("verified_at", models.DateTimeField(blank=True, null=True)),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="subscription_checkouts",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-created_at"],
                "indexes": [models.Index(fields=["user", "status"], name="billing_checkout_user_status")],
                "constraints": [
                    models.CheckConstraint(
                        check=models.Q(("plan__in", ["starter", "professional"]), ("interval__in", ["monthly", "annual"])),
                        name="billing_checkout_plan_known",
                    ),
                    models.CheckConstraint(
                        check=models.Q(("status__in", ["pending", "paid", "failed", "reversed"])),
                        name="billing_checkout_status_known",
                    ),
                    models.CheckConstraint(check=models.Q(("currency", "KES")), name="billing_checkout_currency_kes"),
                    models.CheckConstraint(check=models.Q(("amount_kes__gt", 0)), name="billing_checkout_amount_positive"),
                    models.CheckConstraint(check=models.Q(("amount_minor__gt", 0)), name="billing_checkout_minor_positive"),
                ],
            },
        ),
        migrations.CreateModel(
            name="SubscriptionPeriod",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("plan", models.CharField(max_length=32)),
                ("interval", models.CharField(max_length=16)),
                ("starts_on", models.DateField()),
                ("ends_on", models.DateField()),
                (
                    "checkout",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="period",
                        to="Billing.checkout",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="subscription_periods",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "constraints": [
                    models.CheckConstraint(
                        check=models.Q(("plan__in", ["starter", "professional"]), ("interval__in", ["monthly", "annual"])),
                        name="billing_period_plan_known",
                    ),
                    models.CheckConstraint(
                        check=models.Q(("ends_on__gte", models.F("starts_on"))),
                        name="billing_period_ordered",
                    ),
                ],
            },
        ),
        migrations.CreateModel(
            name="SubscriptionReceipt",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("number", models.CharField(max_length=64, unique=True)),
                ("customer_name", models.CharField(max_length=255)),
                ("customer_email", models.EmailField(max_length=254)),
                ("plan", models.CharField(max_length=32)),
                ("interval", models.CharField(max_length=16)),
                ("amount_kes", models.DecimalField(decimal_places=2, max_digits=12)),
                ("currency", models.CharField(default="KES", max_length=3)),
                ("paid_on", models.DateField()),
                ("paystack_reference", models.CharField(max_length=64, unique=True)),
                ("status", models.CharField(default="PAID", max_length=8)),
                ("coverage_start", models.DateField()),
                ("coverage_end", models.DateField()),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                (
                    "checkout",
                    models.OneToOneField(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="receipt",
                        to="Billing.checkout",
                    ),
                ),
                (
                    "user",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="subscription_receipts",
                        to=settings.AUTH_USER_MODEL,
                    ),
                ),
            ],
            options={
                "ordering": ["-paid_on", "-id"],
                "indexes": [models.Index(fields=["user", "paid_on"], name="billing_receipt_user_paid")],
                "constraints": [
                    models.CheckConstraint(check=models.Q(("status", "PAID")), name="billing_receipt_status_paid"),
                    models.CheckConstraint(
                        check=models.Q(("plan__in", ["starter", "professional"]), ("interval__in", ["monthly", "annual"])),
                        name="billing_receipt_plan_known",
                    ),
                    models.CheckConstraint(check=models.Q(("currency", "KES")), name="billing_receipt_currency_kes"),
                    models.CheckConstraint(check=models.Q(("amount_kes__gt", 0)), name="billing_receipt_amount_positive"),
                    models.CheckConstraint(
                        check=models.Q(("coverage_end__gte", models.F("coverage_start"))),
                        name="billing_receipt_coverage_ordered",
                    ),
                ],
            },
        ),
    ]
