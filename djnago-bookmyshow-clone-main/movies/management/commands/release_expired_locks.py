"""
Feature 5's "background scheduler that automatically releases expired
seat reservations without manual refresh".

Run continuously in production via one of:
  * cron:            * * * * * cd /app && python manage.py release_expired_locks
  * Celery beat:      task that calls movies.services.release_expired_locks()
  * systemd timer / supervisor loop calling `--loop` mode below.

Because release_expired_locks() is a plain DELETE ... WHERE expires_at <= now(),
it's safe to run this every few seconds with negligible cost, and safe to
run multiple instances concurrently (idempotent).
"""

import time

from django.core.management.base import BaseCommand

from movies.services import release_expired_locks


class Command(BaseCommand):
    help = "Release expired seat locks so seats become bookable again."

    def add_arguments(self, parser):
        parser.add_argument(
            "--loop", action="store_true",
            help="Run forever, sweeping every --interval seconds (for environments without cron).",
        )
        parser.add_argument("--interval", type=int, default=15)

    def handle(self, *args, **options):
        if options["loop"]:
            self.stdout.write(self.style.SUCCESS(
                f"Starting seat-lock sweeper loop (every {options['interval']}s). Ctrl+C to stop."
            ))
            try:
                while True:
                    self._sweep()
                    time.sleep(options["interval"])
            except KeyboardInterrupt:
                pass
        else:
            self._sweep()

    def _sweep(self):
        count = release_expired_locks()
        if count:
            self.stdout.write(self.style.SUCCESS(f"Released {count} expired seat lock(s)."))
