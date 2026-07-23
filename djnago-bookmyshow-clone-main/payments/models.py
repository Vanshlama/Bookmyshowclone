import uuid

from django.conf import settings
from django.db import models


class PaymentStatus(models.TextChoices):
    CREATED = 'created', 'Created'
    SUCCEEDED = 'succeeded', 'Succeeded'
    FAILED = 'failed', 'Failed'
    CANCELLED = 'cancelled', 'Cancelled'
    TIMED_OUT = 'timed_out', 'Timed out'
    REFUND_REQUIRED = 'refund_required', 'Refund required'


class Payment(models.Model):
    """One row per checkout attempt. `idempotency_key` is what a client
    (or a retried request from a flaky network) uses to guarantee we never
    create two orders / charge twice for the same checkout intent -- see
    payments/services.py:create_order()."""

    idempotency_key = models.CharField(max_length=100, unique=True, db_index=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='payments')
    theater = models.ForeignKey('movies.Theater', on_delete=models.CASCADE)
    seat_ids = models.JSONField(default=list)  # snapshot of seats this payment covers
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=8, default='INR')

    gateway = models.CharField(max_length=20, default='razorpay')
    gateway_order_id = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    gateway_payment_id = models.CharField(max_length=100, blank=True, null=True)

    status = models.CharField(max_length=20, choices=PaymentStatus.choices, default=PaymentStatus.CREATED, db_index=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Payment {self.idempotency_key} ({self.status})'


class WebhookEvent(models.Model):
    """Records every payment-provider webhook event we've processed, keyed
    by the provider's own event id. This is the second half of our
    idempotency story: `Payment.idempotency_key` prevents duplicate
    *charges*, this table prevents duplicate *side effects* (e.g. double-
    confirming a booking) if the provider retries the same webhook
    delivery (which Razorpay/Stripe both do by design)."""

    provider = models.CharField(max_length=20)
    event_id = models.CharField(max_length=150)
    event_type = models.CharField(max_length=60)
    payload = models.JSONField(default=dict)
    received_at = models.DateTimeField(auto_now_add=True)
    processed = models.BooleanField(default=False)

    class Meta:
        unique_together = ('provider', 'event_id')

    def __str__(self):
        return f'{self.provider}:{self.event_type}:{self.event_id}'
