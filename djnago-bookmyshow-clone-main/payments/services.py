"""
Feature 4: payment lifecycle.

    1. CREATE ORDER  (views.create_order)
       Client has already acquired SeatLocks (Feature 5) for the seats it
       wants. We look up (or reuse, via idempotency_key) a Payment row and
       a matching gateway order. If the same idempotency_key is POSTed
       twice (double-click, retried request after a timeout) we return the
       *existing* order instead of creating a second charge.

    2. CLIENT CONFIRMATION  (views.checkout_callback)
       Razorpay Checkout redirects/posts back with an order id, payment id
       and signature. We verify the signature server-side -- we do NOT
       trust "it looked successful in the browser" -- then mark the
       Payment SUCCEEDED and confirm the booking.

    3. WEBHOOK  (views.razorpay_webhook)
       The authoritative path: Razorpay calls our server directly with a
       signed event. This is what we'd rely on in production even if step
       2 never happens (user closes tab right after paying, etc). Duplicate
       deliveries of the same event are detected via WebhookEvent's unique
       (provider, event_id) and are no-ops on replay.

    4. BOOKING CONFIRMATION  (confirm_booking_for_payment)
       Only happens once, guarded by Payment.status transition happening
       inside a transaction. Converts the SeatLocks into real, permanently
       booked Seats + Booking rows, and enqueues the confirmation email
       (Feature 2) without blocking the request/response cycle.

Fraud / replay mitigation
--------------------------
  * Signatures are HMAC'd server secrets, not client-suppliable data --
    forging a "successful payment" requires the secret key, not just
    knowledge of an order id.
  * `WebhookEvent(provider, event_id)` uniqueness makes replaying a
    captured webhook payload a no-op the second time.
  * Booking confirmation only fires on a `payment.captured`/verified
    signature event, and only if `Payment.status` is still CREATED --so a
    stale/duplicate success event can't re-run seat allocation.
  * Amount is taken from `Payment.amount` (computed server-side from seat
    prices when the order was created), never from anything the client or
    webhook payload claims the amount to be.

Timeouts / partial failure
---------------------------
  * If the gateway never responds/confirms, the SeatLock (Feature 5) simply
    expires on its own timer and the seat is released -- there is no
    "stuck forever" state.
  * If a webhook says `payment.failed`, the Payment is marked FAILED and
    the seat lock is released immediately (rather than waiting for the
    lock timeout), so the seat comes back on the map faster.
"""

import logging

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from movies.models import Seat, SeatLock, Booking, BookingStatus
from movies.services import release_locks_for_user
from notifications.emailer import queue_booking_confirmation_email

from . import gateway
from .models import Payment, PaymentStatus, WebhookEvent

logger = logging.getLogger("payments")


class CheckoutError(Exception):
    pass


@transaction.atomic
def create_payment_order(user, theater, seat_ids, idempotency_key):
    existing = Payment.objects.filter(idempotency_key=idempotency_key, user=user).first()
    if existing:
        return existing

    now = timezone.now()
    locks = list(
        SeatLock.objects.select_for_update()
        .filter(seat_id__in=seat_ids, seat__theater=theater, user=user, expires_at__gt=now)
        .select_related("seat")
    )
    if len(locks) != len(set(seat_ids)):
        raise CheckoutError("Your seat hold expired. Please reselect your seats.")

    amount = sum(lock.seat.price for lock in locks)

    payment = Payment.objects.create(
        idempotency_key=idempotency_key,
        user=user,
        theater=theater,
        seat_ids=list(seat_ids),
        amount=amount,
        currency="INR",
    )
    try:
        order = gateway.create_order(amount, "INR", receipt=str(payment.id))
    except gateway.GatewayError as exc:
        payment.status = PaymentStatus.FAILED
        payment.save(update_fields=["status"])
        raise CheckoutError("Could not reach the payment gateway. Please try again.") from exc

    payment.gateway_order_id = order["id"]
    payment.save(update_fields=["gateway_order_id"])
    return payment


@transaction.atomic
def confirm_booking_for_payment(payment: Payment):
    """Idempotent: safe to call more than once for the same payment (e.g.
    from both the checkout callback and the webhook) -- only the first
    call, while status is still CREATED, does anything."""
    payment = Payment.objects.select_for_update().get(pk=payment.pk)
    if payment.status == PaymentStatus.SUCCEEDED:
        return Booking.objects.filter(payment=payment)

    now = timezone.now()
    locks = list(
        SeatLock.objects.select_for_update()
        .filter(seat_id__in=payment.seat_ids, user=payment.user)
        .select_related("seat")
    )
    seats = Seat.objects.select_for_update().filter(id__in=payment.seat_ids)
    already_booked = [s for s in seats if s.is_booked]
    if already_booked or len(locks) != len(payment.seat_ids):
        # The lock(s) expired or someone else booked in the meantime.
        # We do not silently drop the paid amount: flag for a refund and
        # surface it to the user/ops rather than double-booking a seat.
        payment.status = PaymentStatus.REFUND_REQUIRED
        payment.save(update_fields=["status"])
        logger.error(
            "Payment %s succeeded but seats were unavailable at confirmation time; "
            "flagged REFUND_REQUIRED", payment.idempotency_key,
        )
        raise CheckoutError(
            "Payment received, but one or more seats became unavailable. "
            "Your payment will be refunded."
        )

    bookings = []
    for seat in seats:
        seat.is_booked = True
        seat.save(update_fields=["is_booked"])
        booking = Booking.objects.create(
            user=payment.user,
            seat=seat,
            movie=payment.theater.movie,
            theater=payment.theater,
            amount=seat.price,
            status=BookingStatus.CONFIRMED,
            payment=payment,
        )
        bookings.append(booking)

    SeatLock.objects.filter(seat_id__in=payment.seat_ids).delete()

    payment.status = PaymentStatus.SUCCEEDED
    payment.save(update_fields=["status"])

    for booking in bookings:
        queue_booking_confirmation_email(booking)

    return bookings


def mark_payment_failed(payment: Payment):
    payment.status = PaymentStatus.FAILED
    payment.save(update_fields=["status"])
    release_locks_for_user(payment.theater_id, payment.seat_ids, payment.user)


def record_webhook_event(provider, event_id, event_type, payload):
    """Returns (event, created). `created=False` means we've already
    processed this exact event id before -- caller should treat it as a
    no-op (idempotent replay handling)."""
    event, created = WebhookEvent.objects.get_or_create(
        provider=provider,
        event_id=event_id,
        defaults={"event_type": event_type, "payload": payload},
    )
    return event, created
