"""
Creates the demo admin account used to access /admin/ and /dashboard/,
plus the "Analytics Viewers" group used for role-based dashboard access
(dashboard/decorators.py).

The password is intentionally documented in report.md as the assignment
requires ("Admin password must be shared in report"). This is a
LOCAL/DEMO credential only -- rotate it (`python manage.py changepassword
admin`) before deploying anywhere real, and never reuse it elsewhere.
"""

from django.contrib.auth.models import User, Group
from django.core.management.base import BaseCommand

DEMO_ADMIN_USERNAME = "admin"
DEMO_ADMIN_EMAIL = "admin@bookmyseat.local"
DEMO_ADMIN_PASSWORD = "BookMySeat!Admin2026"  # noqa: also documented in report.md


class Command(BaseCommand):
    help = "Create the demo admin superuser and Analytics Viewers group."

    def handle(self, *args, **options):
        group, _ = Group.objects.get_or_create(name="Analytics Viewers")

        user, created = User.objects.get_or_create(
            username=DEMO_ADMIN_USERNAME,
            defaults={"email": DEMO_ADMIN_EMAIL, "is_staff": True, "is_superuser": True},
        )
        if created:
            user.set_password(DEMO_ADMIN_PASSWORD)
            user.is_staff = True
            user.is_superuser = True
            user.save()
            user.groups.add(group)
            self.stdout.write(self.style.SUCCESS(
                f"Created admin user '{DEMO_ADMIN_USERNAME}' (password documented in report.md)."
            ))
        else:
            user.groups.add(group)
            self.stdout.write(self.style.WARNING(
                f"User '{DEMO_ADMIN_USERNAME}' already exists; left password unchanged, ensured group membership."
            ))
