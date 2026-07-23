import json
import logging
import uuid

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from movies.models import Theater
from . import gateway
from .models import Payment, PaymentStatus
from .services import (
    CheckoutError, confirm_booking_for_payment, create_payment_order,
    mark_payment_failed, record_webhook_event,
)

logger = logging.getLogger("payments")


@login_required
@require_POST
def create_order(request, theater_id):
    theater = get_object_or_404(Theater, id=theater_id)
    seat_ids = request.POST.getlist("seat_ids") or json.loads(request.body or "{}").get("seat_ids", [])
    seat_ids = [int(s) for s in seat_ids]
    if not seat_ids:
        return JsonResponse({"error": "No seats selected."}, status=400)

    # Idempotency key: client should reuse the same key on retry (e.g.
    # stored in a hidden form field / sessionStorage keyed by theater+seats)
    # so a double-submit or a retried request after a network blip can't
    # create two separate charges. If none is supplied we mint one, which
    # still protects against *our own* retries within this request.
    idempotency_key = request.POST.get("idempotency_key") or f"{request.user.id}:{theater_id}:{','.join(map(str, sorted(seat_ids)))}"

    try:
        payment = create_payment_order(request.user, theater, seat_ids, idempotency_key)
    except CheckoutError as exc:
        return JsonResponse({"error": str(exc)}, status=409)

    return JsonResponse({
        "payment_id": payment.id,
        "idempotency_key": payment.idempotency_key,
        "order_id": payment.gateway_order_id,
        "amount": str(payment.amount),
        "currency": payment.currency,
        "key_id": settings.RAZORPAY_KEY_ID or "mock_key",
        "mock_mode": settings.PAYMENTS_MOCK_MODE,
    })


@login_required
def checkout_page(request, theater_id):
    theater = get_object_or_404(Theater, id=theater_id)
    seat_ids = request.GET.get("seats", "")
    return render(request, "payments/checkout.html", {
        "theater": theater,
        "seat_ids": seat_ids,
        "razorpay_key_id": settings.RAZORPAY_KEY_ID or "mock_key",
        "mock_mode": settings.PAYMENTS_MOCK_MODE,
    })


@login_required
@require_POST
def checkout_callback(request):
    """Handles the redirect Razorpay Checkout does back to our site after
    the user pays (or the equivalent simulated POST in mock mode). Signature
    is verified server-side before we ever treat this as a real success."""
    payment_id = request.POST.get("payment_id")
    order_id = request.POST.get("razorpay_order_id")
    razorpay_payment_id = request.POST.get("razorpay_payment_id", "")
    signature = request.POST.get("razorpay_signature", "")

    payment = get_object_or_404(Payment, id=payment_id, user=request.user)

    if settings.PAYMENTS_MOCK_MODE:
        valid = True  # nothing to verify against a real gateway in mock mode
    else:
        valid = gateway.verify_checkout_signature(order_id, razorpay_payment_id, signature)

    if not valid:
        logger.warning("Invalid checkout signature for payment %s", payment.idempotency_key)
        mark_payment_failed(payment)
        return render(request, "payments/failure.html", {"reason": "Payment verification failed."})

    payment.gateway_payment_id = razorpay_payment_id or f"mock_pay_{uuid.uuid4().hex[:12]}"
    payment.save(update_fields=["gateway_payment_id"])

    try:
        bookings = confirm_booking_for_payment(payment)
    except CheckoutError as exc:
        return render(request, "payments/failure.html", {"reason": str(exc)})

    return render(request, "payments/success.html", {"bookings": bookings})


@csrf_exempt
@require_POST
def razorpay_webhook(request):
    """Server-to-server source of truth for payment status. Always
    responds 200 quickly once the event is durably recorded, per Razorpay's
    (and most providers') retry semantics -- returning an error causes the
    provider to retry, so we only 4xx/5xx on genuine failures."""
    raw_body = request.body
    signature = request.headers.get("X-Razorpay-Signature", "")

    if not settings.PAYMENTS_MOCK_MODE and not gateway.verify_webhook_signature(raw_body, signature):
        logger.warning("Rejected webhook with invalid signature")
        return HttpResponse(status=400)

    try:
        event = json.loads(raw_body or "{}")
    except json.JSONDecodeError:
        return HttpResponse(status=400)

    event_id = event.get("id") or request.headers.get("X-Razorpay-Event-Id", "")
    event_type = event.get("event", "unknown")
    if not event_id:
        return HttpResponse(status=400)

    _, created = record_webhook_event("razorpay", event_id, event_type, event)
    if not created:
        # Already processed this exact event before (provider retried the
        # delivery) -- acknowledge without redoing any side effects.
        return HttpResponse(status=200)

    try:
        payload = event.get("payload", {}).get("payment", {}).get("entity", {})
        order_id = payload.get("order_id")
        gw_payment_id = payload.get("id")

        payment = Payment.objects.filter(gateway_order_id=order_id).first()
        if not payment:
            logger.warning("Webhook for unknown order_id=%s", order_id)
            return HttpResponse(status=200)

        if event_type == "payment.captured":
            payment.gateway_payment_id = gw_payment_id
            payment.save(update_fields=["gateway_payment_id"])
            try:
                confirm_booking_for_payment(payment)
            except CheckoutError as exc:
                logger.error("Webhook confirm failed for %s: %s", payment.idempotency_key, exc)
        elif event_type in ("payment.failed",):
            mark_payment_failed(payment)
    except Exception:
        logger.exception("Error while processing webhook event %s", event_id)
        return HttpResponse(status=500)

    return HttpResponse(status=200)
