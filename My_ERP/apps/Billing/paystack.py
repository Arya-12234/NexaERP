import hashlib
import hmac
from urllib.parse import quote, urlparse

import requests
from django.conf import settings


class PaystackError(Exception):
    """Paystack did not confirm a charge. The message is a short code, never a secret or payload."""


class PaystackUnavailable(PaystackError):
    pass


class PaystackRejected(PaystackError):
    pass


def payments_configured():
    return bool(_secret())


def signature_ok(raw_body, header):
    secret = _secret()
    if not secret or not header or not isinstance(raw_body, (bytes, bytearray)):
        return False
    expected = hmac.new(secret.encode("utf-8"), bytes(raw_body), hashlib.sha512).hexdigest()
    provided = header.strip().lower()
    return hmac.compare_digest(expected, provided)


def initialize_transaction(*, email, amount_minor, reference, callback_url, metadata):
    code, body = _request(
        "POST",
        "/transaction/initialize",
        json={
            "email": email,
            "amount": amount_minor,
            "currency": "KES",
            "reference": reference,
            "callback_url": callback_url,
            "metadata": metadata,
        },
    )
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    echoed = data.get("reference")
    if code >= 400 or not body.get("status") or (echoed and echoed != reference):
        raise PaystackRejected("initialize_rejected")
    return _hosted_checkout_url(data.get("authorization_url"))


def fetch_transaction(reference):
    code, body = _request("GET", f"/transaction/verify/{quote(reference, safe='')}")
    if code == 404:
        return None
    data = body.get("data")
    if code >= 400 or not body.get("status") or not isinstance(data, dict):
        raise PaystackRejected("verify_rejected")
    return data


def _secret():
    return str(getattr(settings, "PAYSTACK_SECRET_KEY", "") or "").strip()


def _request(method, path, json=None):
    secret = _secret()
    if not secret:
        raise PaystackUnavailable("not_configured")
    base = str(getattr(settings, "PAYSTACK_API_BASE", "https://api.paystack.co") or "").rstrip("/")
    try:
        response = requests.request(
            method,
            f"{base}{path}",
            json=json,
            headers={
                "Authorization": f"Bearer {secret}",
                "Content-Type": "application/json",
            },
            timeout=20,
            allow_redirects=False,
        )
    except requests.RequestException as exc:
        raise PaystackUnavailable("transport") from exc
    if response.status_code >= 500:
        raise PaystackUnavailable("upstream")
    try:
        body = response.json()
    except ValueError as exc:
        raise PaystackUnavailable("invalid_response") from exc
    if not isinstance(body, dict):
        raise PaystackUnavailable("invalid_response")
    return response.status_code, body


def _hosted_checkout_url(value):
    if not isinstance(value, str):
        raise PaystackRejected("unexpected_url")
    parsed = urlparse(value)
    if parsed.scheme != "https" or parsed.hostname != "checkout.paystack.com":
        raise PaystackRejected("unexpected_url")
    if parsed.username or parsed.password:
        raise PaystackRejected("unexpected_url")
    return value
