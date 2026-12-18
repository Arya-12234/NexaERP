"""Public contact form delivery.

The visitor address is Reply-To only. From is the configured business mailbox.
No submission is stored, and mail credentials never appear in a response.
"""

import logging
import re
from smtplib import SMTPException

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import BadHeaderError, EmailMessage
from django.core.validators import EmailValidator, ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

logger = logging.getLogger(__name__)

INTERESTS = (
    "Free Trial — Professional Plan",
    "Starter Plan",
    "Enterprise / Custom Quote",
    "Product Demo",
    "General Inquiry",
)
LIMITS = {
    "first_name": 80,
    "last_name": 80,
    "email": 254,
    "phone": 30,
    "company": 120,
    "message": 4000,
    "company_website": 200,
}
PHONE_PATTERN = re.compile(r"^\+?[0-9][0-9\s().-]{6,29}$")
EMAIL_VALIDATOR = EmailValidator()
NOT_SENT = "Your message was not sent."
DELIVERY_UNAVAILABLE = "Your message was not sent. Email delivery is not available."
DELIVERY_FAILED = "Your message was not sent. Email delivery failed."


class ContactValidation(Exception):
    pass


class ContactRateThrottle(SimpleRateThrottle):
    """Limit this public route by IP. Other API routes are unchanged."""

    scope = "contact"

    def get_rate(self):
        try:
            return api_settings.DEFAULT_THROTTLE_RATES[self.scope]
        except KeyError:
            raise ImproperlyConfigured("No contact throttle rate is configured.") from None

    def get_cache_key(self, request, view):
        return self.cache_format % {"scope": self.scope, "ident": self.get_ident(request)}


def contact_delivery_configured():
    sender = str(getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()
    recipient = str(getattr(settings, "CONTACT_TO_EMAIL", "") or "").strip()
    if not sender or not recipient:
        return False
    backend = str(getattr(settings, "EMAIL_BACKEND", "") or "")
    if backend == "django.core.mail.backends.locmem.EmailBackend":
        return True
    return bool(
        str(getattr(settings, "EMAIL_HOST", "") or "").strip()
        and str(getattr(settings, "EMAIL_HOST_USER", "") or "").strip()
        and str(getattr(settings, "EMAIL_HOST_PASSWORD", "") or "").strip()
    )


def _text(data, key):
    value = data.get(key, "")
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ContactValidation(f"{key.replace('_', ' ').capitalize()} must be text.")
    if "\x00" in value:
        raise ContactValidation(NOT_SENT)
    return value.strip() if key != "message" else value.strip()


def parse_contact(data):
    if not isinstance(data, dict):
        raise ContactValidation("The message could not be read.")
    honeypot = _text(data, "company_website")
    if "\r" in honeypot or "\n" in honeypot or len(honeypot) > LIMITS["company_website"]:
        raise ContactValidation(NOT_SENT)
    if honeypot:
        return None

    fields = {}
    for key in ("first_name", "last_name", "email", "phone", "company", "interest", "message"):
        value = _text(data, key)
        if key != "message" and ("\r" in value or "\n" in value):
            raise ContactValidation(NOT_SENT)
        if key != "interest" and len(value) > LIMITS[key]:
            raise ContactValidation(f"{key.replace('_', ' ').capitalize()} is too long.")
        fields[key] = value

    if not fields["first_name"]:
        raise ContactValidation("Enter your first name.")
    if not fields["last_name"]:
        raise ContactValidation("Enter your last name.")
    if not fields["email"]:
        raise ContactValidation("Enter your email address.")
    try:
        EMAIL_VALIDATOR(fields["email"])
    except ValidationError:
        raise ContactValidation("Enter a valid email address.") from None
    if fields["phone"] and PHONE_PATTERN.fullmatch(fields["phone"]) is None:
        raise ContactValidation("Enter a valid phone number or leave it blank.")
    if not fields["company"]:
        raise ContactValidation("Enter your company.")
    if fields["interest"] not in INTERESTS:
        raise ContactValidation("Choose an interest from the list.")
    if not fields["message"]:
        raise ContactValidation("Enter a message.")
    return fields


def send_contact(fields):
    phone = fields["phone"] or "Not provided"
    body = "\n".join((
        f"Name: {fields['first_name']} {fields['last_name']}",
        f"Email: {fields['email']}",
        f"Phone: {phone}",
        f"Company: {fields['company']}",
        f"Interest: {fields['interest']}",
        "",
        fields["message"],
    ))
    message = EmailMessage(
        subject=f"NexaERP contact: {fields['interest']}",
        body=body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[settings.CONTACT_TO_EMAIL],
        reply_to=[fields["email"]],
    )
    message.send(fail_silently=False)


class ContactSubmissionView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ContactRateThrottle]

    def post(self, request):
        if not contact_delivery_configured():
            return Response({"detail": DELIVERY_UNAVAILABLE}, status=503)
        try:
            fields = parse_contact(request.data)
        except ContactValidation as exc:
            return Response({"detail": str(exc)}, status=400)
        if fields is None:
            logger.info("Contact submission rejected before delivery.")
            return Response({"detail": NOT_SENT}, status=400)
        try:
            send_contact(fields)
        except (OSError, SMTPException, BadHeaderError) as exc:
            logger.error(
                "Contact email delivery failed. exception_class=%s",
                exc.__class__.__name__,
            )
            return Response({"detail": DELIVERY_FAILED}, status=503)
        return Response({"status": "sent"}, status=200)
