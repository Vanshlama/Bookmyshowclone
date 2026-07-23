"""
Feature 2: automated ticket confirmation email.

    queue_booking_confirmation_email(booking)
        Called synchronously from the booking-confirmation code path
        (payments/services.py) right after a Booking is created. It does
        two cheap things only -- render nothing, hit no network -- it just
        writes an EmailLog(status=PENDING) row (a single fast DB insert)
        and then hands off delivery to a background thread. This is what
        keeps the booking API response fast: the HTTP response to the user
        does not wait on SMTP.

    _deliver(email_log_id)
        Runs off the request thread. Renders the templated email (subject
        + HTML + plain-text via Django's template engine), sends it, and
        updates the EmailLog row with the outcome. On failure it applies
        exponential backoff and leaves the row PENDING (so the
        `process_pending_emails` management command -- meant to run every
        minute via cron/Celery-beat -- will retry it later even if the
        webserver process that first tried has since restarted). After
        EMAIL_QUEUE_MAX_RETRIES attempts it's marked FAILED and logged at
        ERROR level for monitoring/alerting.

Sensitive data handling
------------------------
The email includes booking-specific details (seats, showtime, theater,
payment id, amount) because the task requires that -- but never includes
full card numbers or gateway secrets (we never have them: Razorpay/Stripe
handle PCI-scope card data, we only ever see a payment id). Email
rendering also relies on Django's autoescaping (no `|safe`), so booking
data can't be used to inject HTML into the message body.
"""

import logging
import threading

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.utils import timezone

logger = logging.getLogger("notifications")


def queue_booking_confirmation_email(booking):
    from .models import EmailLog  # local import to avoid app-loading order issues

    if not booking.user.email:
        logger.warning("Booking %s has no user email; skipping confirmation email.", booking.booking_ref)
        return None

    email_log = EmailLog.objects.create(
        booking=booking,
        to_email=booking.user.email,
        subject=f"Your booking is confirmed - {booking.movie.name}",
    )
    # Fire-and-forget background delivery so the booking response doesn't
    # block on SMTP. `daemon=True` so a stray thread never prevents process
    # shutdown; if the process dies before this completes, the row stays
    # PENDING and `process_pending_emails` picks it up on its next run.
    thread = threading.Thread(target=_deliver, args=(email_log.id,), daemon=True)
    thread.start()
    return email_log


def _render_booking_context(booking):
    return {
        "user": booking.user,
        "movie": booking.movie,
        "theater": booking.theater,
        "seat": booking.seat,
        "booking": booking,
        "payment": booking.payment,
        "amount": booking.amount,
    }


def _deliver(email_log_id):
    from .models import EmailLog, EmailStatus

    try:
        email_log = EmailLog.objects.select_related(
            "booking__user", "booking__movie", "booking__theater", "booking__seat", "booking__payment"
        ).get(id=email_log_id)
    except EmailLog.DoesNotExist:
        return

    attempt_delivery(email_log)


def attempt_delivery(email_log):
    from .models import EmailStatus

    booking = email_log.booking
    context = _render_booking_context(booking)

    try:
        text_body = render_to_string(f"{email_log.template_name}.txt", context)
        html_body = render_to_string(f"{email_log.template_name}.html", context)

        msg = EmailMultiAlternatives(
            subject=email_log.subject,
            body=text_body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[email_log.to_email],
        )
        msg.attach_alternative(html_body, "text/html")
        msg.send(fail_silently=False)

        email_log.status = EmailStatus.SENT
        email_log.sent_at = timezone.now()
        email_log.attempts += 1
        email_log.last_error = None
        email_log.save(update_fields=["status", "sent_at", "attempts", "last_error"])
        logger.info("Sent booking confirmation email to %s for booking %s", email_log.to_email, booking.booking_ref)

    except Exception as exc:  # noqa: BLE001 - want to catch & log any SMTP/template error
        email_log.attempts += 1
        email_log.last_error = str(exc)[:2000]
        max_retries = getattr(settings, "EMAIL_QUEUE_MAX_RETRIES", 5)

        if email_log.attempts >= max_retries:
            email_log.status = EmailStatus.FAILED
            logger.error(
                "Email delivery permanently failed for booking %s to %s after %s attempts: %s",
                booking.booking_ref, email_log.to_email, email_log.attempts, exc,
            )
        else:
            base = getattr(settings, "EMAIL_QUEUE_BASE_BACKOFF_SECONDS", 30)
            backoff = base * (2 ** (email_log.attempts - 1))  # exponential backoff
            email_log.next_attempt_at = timezone.now() + timezone.timedelta(seconds=backoff)
            logger.warning(
                "Email delivery attempt %s failed for booking %s: %s (retrying in %ss)",
                email_log.attempts, booking.booking_ref, exc, backoff,
            )
        email_log.save(update_fields=["status", "attempts", "last_error", "next_attempt_at"])
