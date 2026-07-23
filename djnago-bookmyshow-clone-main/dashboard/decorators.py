"""
Feature 6: role-based authentication for the dashboard.

Two levels are supported so admins can delegate read-only analytics access
without handing out full Django-admin/superuser rights:

  * `is_staff=True` + member of the "Analytics Viewers" group -> can view
    the dashboard.
  * `is_superuser=True` -> can also view (superusers implicitly pass every
    permission check).

Both `login_required` and the staff/group check happen before any query
runs, and `login_required` redirects unauthenticated users to LOGIN_URL
rather than exposing even a 403 (which would confirm the URL exists) --
this plus Django's session auth is what prevents "privilege escalation"
via directly hitting a dashboard URL: there is no code path that reaches
the aggregation queries without first passing this check.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

ANALYTICS_GROUP_NAME = "Analytics Viewers"


def _is_authorized(user):
    if not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if not user.is_staff:
        return False
    return user.groups.filter(name=ANALYTICS_GROUP_NAME).exists()


def analytics_access_required(view_func):
    @login_required
    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not _is_authorized(request.user):
            raise PermissionDenied("You do not have access to the analytics dashboard.")
        return view_func(request, *args, **kwargs)
    return _wrapped
