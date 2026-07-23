from django.conf import settings
from django.db import models


class EmailStatus(models.TextChoices):
    PENDING = 'pending', 'Pending'
    SENT = 'sent', 'Sent'
    FAILED = 'failed', 'Failed (retries exhausted)'


class EmailLog(models.Model):
    """Durable record of every transactional email we attempt to send.

    This *is* the "background queue": rows are inserted immediately (fast,
    non-blocking) by queue_booking_confirmation_email(), then a worker --
    either the best-effort in-process thread kicked off right after
    insert, or the `process_pending_emails` management command run on a
    schedule -- picks up PENDING rows and attempts delivery, with
    exponential backoff between attempts. This table is also exactly what
    "logging and monitoring for failed deliveries" means in practice: an
    admin can filter EmailLog by status=failed in /admin/.

    In a larger production deployment this table + polling command would
    be swapped for Celery + Redis/RabbitMQ as the queue backend without
    changing anything about *when* emails get queued (see emailer.py) --
    only how they get *drained*.
    """

    booking = models.ForeignKey('movies.Booking', on_delete=models.CASCADE, related_name='email_logs')
    to_email = models.EmailField()
    subject = models.CharField(max_length=255)
    template_name = models.CharField(max_length=100, default='email/booking_confirmation')

    status = models.CharField(max_length=10, choices=EmailStatus.choices, default=EmailStatus.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.TextField(blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    next_attempt_at = models.DateTimeField(auto_now_add=True, db_index=True)
    sent_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['status', 'next_attempt_at'], name='email_status_next_idx'),
        ]

    def __str__(self):
        return f'Email to {self.to_email} ({self.status}, attempt {self.attempts})'
