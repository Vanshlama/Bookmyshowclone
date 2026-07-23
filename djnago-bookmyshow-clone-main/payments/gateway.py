"""
Thin Razorpay client built directly on `requests` + stdlib `hmac` (no SDK
dependency needed). Two things matter for correctness here:

1. Order creation is a plain authenticated REST call.
2. Verification of *both* the client-side checkout callback AND the
   server-side webhook is done by recomputing an HMAC-SHA256 signature
   ourselves and comparing with `hmac.compare_digest` (constant-time, to
   avoid timing side-channels) -- we never trust `payment_status=success`
   sent by the browser on its own. See payments/views.py for how these are
   used; this module intentionally has no view/session/DB knowledge.

If RAZORPAY_KEY_ID / SECRET aren't configured, `PAYMENTS_MOCK_MODE` is on
and `create_order` fabricates an order locally (and `verify_signature`
recomputes against the same fake secret) so the entire flow -- including
idempotency and webhook handling -- is still testable without a live
merchant account.
"""

import hashlib
import hmac
import logging
import uuid

import requests
from django.conf import settings

logger = logging.getLogger("payments")

RAZORPAY_API_BASE = "https://api.razorpay.com/v1"


class GatewayError(Exception):
    pass


def create_order(amount_rupees, currency, receipt):
    """Create a Razorpay order for `amount_rupees` (converted to paise).
    Returns dict with at least {'id', 'amount', 'currency'}.
    """
    amount_paise = int(round(float(amount_rupees) * 100))

    if settings.PAYMENTS_MOCK_MODE:
        order_id = f"order_mock_{uuid.uuid4().hex[:16]}"
        logger.info("PAYMENTS_MOCK_MODE active - fabricated order %s for receipt %s", order_id, receipt)
        return {"id": order_id, "amount": amount_paise, "currency": currency, "receipt": receipt}

    try:
        resp = requests.post(
            f"{RAZORPAY_API_BASE}/orders",
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET),
            json={
                "amount": amount_paise,
                "currency": currency,
                "receipt": receipt,
                "payment_capture": 1,
            },
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()
    except requests.RequestException as exc:
        logger.error("Razorpay order creation failed: %s", exc)
        raise GatewayError(str(exc)) from exc


def verify_checkout_signature(order_id, payment_id, signature):
    """Verify the signature Razorpay Checkout returns to the browser after
    a successful charge (`razorpay_order_id|razorpay_payment_id` signed
    with the key secret). This is what stops someone from forging a
    'payment succeeded' callback from the frontend alone."""
    secret = settings.RAZORPAY_KEY_SECRET or "mock-secret"
    payload = f"{order_id}|{payment_id}".encode()
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")


def verify_webhook_signature(raw_body: bytes, signature: str) -> bool:
    """Verify the `X-Razorpay-Signature` header on an incoming webhook
    request against RAZORPAY_WEBHOOK_SECRET. Webhook and checkout secrets
    are deliberately different so a leaked checkout signature can't be
    replayed against the webhook endpoint."""
    secret = settings.RAZORPAY_WEBHOOK_SECRET or "mock-webhook-secret"
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature or "")
