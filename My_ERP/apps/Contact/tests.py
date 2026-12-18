from smtplib import SMTPException
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.settings import api_settings
from rest_framework.test import APIClient

LOCALLY_DELIVERED = {
    "EMAIL_BACKEND": "django.core.mail.backends.locmem.EmailBackend",
    "DEFAULT_FROM_EMAIL": "nexaerp.contact@gmail.com",
    "CONTACT_TO_EMAIL": "nexaerp.contact@gmail.com",
}

VALID = {
    "first_name": "Jane",
    "last_name": "Kariuki",
    "email": "jane@company.com",
    "phone": "+254 712 345 678",
    "company": "Acme Ltd",
    "interest": "Product Demo",
    "message": "We need payroll and inventory.",
    "company_website": "",
}


@override_settings(
    **LOCALLY_DELIVERED,
    REST_FRAMEWORK={
        "DEFAULT_AUTHENTICATION_CLASSES": (
            "apps.Users.session.NexaJWTAuthentication",
        ),
        "DEFAULT_RENDERER_CLASSES": [
            "rest_framework.renderers.JSONRenderer",
        ],
        "DEFAULT_THROTTLE_RATES": {"contact": "100/minute"},
        "EXCEPTION_HANDLER": "apps.Users.exceptions.nexa_exception_handler",
    },
)
class ContactSubmissionTests(TestCase):
    def setUp(self):
        api_settings.reload()
        cache.clear()
        self.client = APIClient()

    def tearDown(self):
        cache.clear()
        api_settings.reload()

    def test_valid_submission_reaches_the_business_mailbox(self):
        response = self.client.post("/api/contact/", VALID, format="json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["status"], "sent")
        from django.core import mail

        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["nexaerp.contact@gmail.com"])
        self.assertEqual(sent.from_email, "nexaerp.contact@gmail.com")
        self.assertEqual(sent.reply_to, ["jane@company.com"])
        self.assertNotIn("jane@company.com", sent.from_email)
        self.assertIn("Jane Kariuki", sent.body)
        self.assertIn("jane@company.com", sent.body)
        self.assertIn("+254 712 345 678", sent.body)
        self.assertIn("Acme Ltd", sent.body)
        self.assertIn("Product Demo", sent.body)
        self.assertIn("We need payroll and inventory.", sent.body)
        self.assertNotIn("password", response.content.decode().lower())

    def test_validation_errors_do_not_send_mail(self):
        from django.core import mail

        cases = [
            {**VALID, "email": "not-an-email"},
            {**VALID, "interest": "Something else"},
            {**VALID, "first_name": ""},
            {**VALID, "message": "x" * 4001},
            {**VALID, "phone": "call me"},
            [],
        ]
        for payload in cases:
            response = self.client.post("/api/contact/", payload, format="json")
            self.assertEqual(response.status_code, 400, payload)
            self.assertIn("detail", response.data)
            self.assertNotEqual(response.data.get("status"), "sent")
        self.assertEqual(len(mail.outbox), 0)

    def test_honeypot_does_not_send_mail(self):
        from django.core import mail

        response = self.client.post(
            "/api/contact/",
            {**VALID, "company_website": "https://spam.example"},
            format="json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data["detail"], "Your message was not sent.")
        self.assertNotEqual(response.data.get("status"), "sent")
        self.assertEqual(len(mail.outbox), 0)

    def test_missing_smtp_does_not_claim_success(self):
        with override_settings(
            EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
            EMAIL_HOST="",
            EMAIL_HOST_USER="",
            EMAIL_HOST_PASSWORD="",
        ):
            with patch("apps.Contact.views.EmailMessage") as mailer:
                response = self.client.post("/api/contact/", VALID, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertIn("not sent", response.data["detail"].lower())
        self.assertNotIn("smtp", response.data["detail"].lower())
        self.assertNotEqual(response.data.get("status"), "sent")
        mailer.assert_not_called()

    def test_delivery_failure_does_not_claim_success(self):
        with patch("apps.Contact.views.EmailMessage.send", side_effect=SMTPException("mailbox unavailable")):
            response = self.client.post("/api/contact/", VALID, format="json")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.data["detail"], "Your message was not sent. Email delivery failed.")
        self.assertNotIn("mailbox unavailable", response.content.decode())
        self.assertNotEqual(response.data.get("status"), "sent")


@override_settings(
    **LOCALLY_DELIVERED,
    REST_FRAMEWORK={
        "DEFAULT_AUTHENTICATION_CLASSES": (
            "apps.Users.session.NexaJWTAuthentication",
        ),
        "DEFAULT_RENDERER_CLASSES": [
            "rest_framework.renderers.JSONRenderer",
        ],
        "DEFAULT_THROTTLE_RATES": {"contact": "1/minute"},
        "EXCEPTION_HANDLER": "apps.Users.exceptions.nexa_exception_handler",
    },
)
class ContactRateLimitTests(TestCase):
    def setUp(self):
        api_settings.reload()
        cache.clear()
        self.client = APIClient()

    def tearDown(self):
        cache.clear()
        api_settings.reload()

    def test_repeated_submissions_from_one_address_are_limited(self):
        first = self.client.post("/api/contact/", VALID, format="json")
        second = self.client.post("/api/contact/", VALID, format="json")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertNotEqual(second.data.get("status"), "sent")
