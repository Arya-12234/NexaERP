import io
from decimal import Decimal

from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from apps.Billing.branding import (
    BUSINESS_ADDRESS,
    BUSINESS_EMAIL,
    BUSINESS_HOURS,
    BUSINESS_NAME,
    BUSINESS_PHONE,
)
from apps.Billing.catalogue import INTERVAL_LABELS, PLAN_LABELS
from apps.Billing.models import SubscriptionReceipt

INK = "#1c1917"
MUTED = "#6b5f57"
GREEN = "#1a6b5a"
CREAM = "#faf7f2"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def render_receipt_pdf(receipt):
    if getattr(receipt, "status", None) != SubscriptionReceipt.PAID:
        raise ValueError("A receipt PDF is only available for a verified payment.")

    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4, pageCompression=0)
    width, height = A4
    pdf.setTitle(f"{receipt.number} receipt")
    pdf.setAuthor(BUSINESS_NAME)

    pdf.setFillColor(HexColor(GREEN))
    pdf.rect(0, height - 32 * mm, width, 32 * mm, fill=1, stroke=0)
    pdf.setFillColor(white)
    pdf.setFont("Times-Bold", 22)
    pdf.drawString(18 * mm, height - 14 * mm, BUSINESS_NAME)
    pdf.setFont("Times-Italic", 11)
    pdf.drawString(18 * mm, height - 22 * mm, "Subscription receipt")

    y = height - 44 * mm
    pdf.setFillColor(HexColor(INK))
    pdf.setFont("Helvetica", 10)
    for line in (BUSINESS_ADDRESS, BUSINESS_EMAIL, BUSINESS_PHONE, BUSINESS_HOURS):
        pdf.drawString(18 * mm, y, line)
        y -= 5 * mm

    pdf.setFillColor(HexColor(GREEN))
    pdf.roundRect(width - 46 * mm, height - 46 * mm, 28 * mm, 10 * mm, 4, fill=1, stroke=0)
    pdf.setFillColor(white)
    pdf.setFont("Helvetica-Bold", 11)
    pdf.drawCentredString(width - 32 * mm, height - 42.5 * mm, SubscriptionReceipt.PAID)

    y -= 6 * mm
    rows = (
        ("Receipt number", receipt.number),
        ("Customer", receipt.customer_name),
        ("Email", receipt.customer_email),
        ("Subscription plan", PLAN_LABELS[receipt.plan]),
        ("Billing interval", INTERVAL_LABELS[receipt.interval]),
        ("Amount paid", format_kes(receipt.amount_kes)),
        ("Payment date", format_date(receipt.paid_on)),
        ("Paystack reference", receipt.paystack_reference),
        ("Payment status", receipt.status),
        ("Coverage start", format_date(receipt.coverage_start)),
        ("Coverage end", format_date(receipt.coverage_end)),
    )
    for label, value in rows:
        pdf.setFillColor(HexColor(CREAM))
        pdf.rect(18 * mm, y - 2.5 * mm, width - 36 * mm, 9 * mm, fill=1, stroke=0)
        pdf.setFillColor(HexColor(MUTED))
        pdf.setFont("Helvetica", 9)
        pdf.drawString(22 * mm, y, label)
        pdf.setFillColor(HexColor(INK))
        pdf.setFont("Helvetica-Bold", 10)
        pdf.drawString(72 * mm, y, str(value))
        y -= 10 * mm

    y -= 4 * mm
    pdf.setFillColor(HexColor(MUTED))
    pdf.setFont("Helvetica", 8)
    pdf.drawString(
        18 * mm,
        y,
        "Issued by NexaERP after Paystack verified this subscription payment.",
    )

    pdf.showPage()
    pdf.save()
    payload = buffer.getvalue()
    if not payload.startswith(b"%PDF"):
        raise RuntimeError("Receipt PDF was not created.")
    return payload


def format_kes(amount):
    quantized = Decimal(amount).quantize(Decimal("0.01"))
    whole, cents = f"{quantized:.2f}".split(".")
    groups = []
    while whole:
        groups.append(whole[-3:])
        whole = whole[:-3]
    return f"KES {','.join(reversed(groups))}.{cents}"


def format_date(day):
    return f"{day.day:02d} {MONTHS[day.month - 1]} {day.year}"
