"""
Drains the EmailLog "queue": picks up PENDING rows whose next_attempt_at
has arrived (i.e. respects the exponential backoff set by a previous
failed attempt) and retries delivery. Meant to run on a schedule (cron
every minute, or Celery beat) as the durable backstop to the best-effort
in-process thread kicked off at booking time in notifications/emailer.py.
"""

import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from notifications.emailer import attempt_delivery
from notifications.models import EmailLog, EmailStatus


class Command(BaseCommand):
    help = "Retry any pending/failed-but-retryable booking confirmation emails."

    def add_arguments(self, parser):
        parser.add_argument("--loop", action="store_true")
        parser.add_argument("--interval", type=int, default=30)

    def handle(self, *args, **options):
        if options["loop"]:
            self.stdout.write(self.style.SUCCESS("Starting email queue worker loop. Ctrl+C to stop."))
            try:
                while True:
                    self._drain()
                    time.sleep(options["interval"])
            except KeyboardInterrupt:
                pass
        else:
            self._drain()

    def _drain(self):
        pending = EmailLog.objects.filter(
            status=EmailStatus.PENDING, next_attempt_at__lte=timezone.now()
        ).select_related("booking__user", "booking__movie", "booking__theater", "booking__seat", "booking__payment")

        processed = 0
        for email_log in pending:
            attempt_delivery(email_log)
            processed += 1

        if processed:
            self.stdout.write(self.style.SUCCESS(f"Processed {processed} queued email(s)."))
