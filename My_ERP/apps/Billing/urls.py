from django.urls import path

from apps.Billing.views import (
    CheckoutStartView,
    CheckoutVerifyView,
    PaystackWebhookView,
    ReceiptListView,
    ReceiptPdfView,
)

urlpatterns = [
    path("checkout/", CheckoutStartView.as_view(), name="billing-checkout-start"),
    path("checkout/<str:reference>/verify/", CheckoutVerifyView.as_view(), name="billing-checkout-verify"),
    path("receipts/", ReceiptListView.as_view(), name="billing-receipt-list"),
    path("receipts/<str:number>/pdf/", ReceiptPdfView.as_view(), name="billing-receipt-pdf"),
    path("paystack/webhook/", PaystackWebhookView.as_view(), name="billing-paystack-webhook"),
]
