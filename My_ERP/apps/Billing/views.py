import json

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.Billing.catalogue import UnknownPlan
from apps.Billing.documents import render_receipt_pdf
from apps.Billing.models import Checkout, SubscriptionReceipt
from apps.Billing.paystack import PaystackError, payments_configured, signature_ok
from apps.Billing.services import checkout_payload, receipt_payload, start_checkout, verify_and_settle


class CheckoutStartView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        if not request.user.is_active or not (request.user.email or "").strip():
            return Response({"detail": "This account cannot start a payment."}, status=403)
        if not payments_configured():
            return Response(
                {"detail": "Online checkout is not available right now. No payment was taken."},
                status=503,
            )
        body = request.data if isinstance(request.data, dict) else {}
        plan = body.get("plan")
        interval = body.get("interval")
        if not isinstance(plan, str) or not isinstance(interval, str):
            return Response(
                {"detail": "Choose a Starter or Professional plan and a monthly or annual interval."},
                status=400,
            )
        try:
            checkout, authorization_url = start_checkout(
                request.user,
                plan=plan.strip().lower(),
                interval=interval.strip().lower(),
            )
        except UnknownPlan:
            return Response({"detail": "That plan is not available for online payment."}, status=400)
        except PaystackError:
            return Response(
                {"detail": "Online checkout is not available right now. No payment was taken."},
                status=503,
            )
        payload = checkout_payload(checkout)
        payload["authorization_url"] = authorization_url
        return Response(payload, status=201)


class CheckoutVerifyView(APIView):
    """Confirm a checkout by asking Paystack. The request body is not a payment result."""

    permission_classes = [IsAuthenticated]

    def post(self, request, reference):
        checkout = Checkout.objects.filter(reference=reference, user=request.user).first()
        if checkout is None:
            return Response({"detail": "This payment was not found for your account."}, status=404)
        try:
            checkout = verify_and_settle(checkout)
        except PaystackError:
            return Response(
                {"detail": "The payment could not be confirmed. No receipt was issued."},
                status=503,
            )
        return Response(checkout_payload(checkout))


class ReceiptListView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        receipts = SubscriptionReceipt.objects.filter(user=request.user, status=SubscriptionReceipt.PAID)
        return Response([receipt_payload(receipt) for receipt in receipts])


class ReceiptPdfView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, number):
        receipt = get_object_or_404(
            SubscriptionReceipt,
            number=number,
            user=request.user,
            status=SubscriptionReceipt.PAID,
        )
        payload = render_receipt_pdf(receipt)
        response = HttpResponse(payload, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{receipt.number}.pdf"'
        return response


class PaystackWebhookView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        raw = request.body
        if not signature_ok(raw, request.headers.get("X-Paystack-Signature", "")):
            return Response({"detail": "Invalid signature."}, status=401)
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
            return Response({"detail": "Invalid payload."}, status=400)
        data = payload.get("data") if isinstance(payload, dict) else None
        reference = data.get("reference") if isinstance(data, dict) else None
        if not isinstance(reference, str) or not reference or len(reference) > 64:
            return Response({"status": "ignored"})
        checkout = Checkout.objects.filter(reference=reference).first()
        if checkout is None:
            return Response({"status": "ignored"})
        try:
            checkout = verify_and_settle(checkout)
        except PaystackError:
            return Response({"detail": "Verification is temporarily unavailable."}, status=503)
        receipt = SubscriptionReceipt.objects.filter(checkout=checkout).first()
        return Response(
            {
                "status": checkout.status,
                "receipt": receipt.number if receipt else None,
            }
        )
