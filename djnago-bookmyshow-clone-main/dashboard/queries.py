"""
Feature 6: analytics queries.

Design principles applied throughout this module (important for the
"50,000+ bookings, don't load the dataset into memory" requirement):

  * Every function does its work with `.aggregate()` / `.annotate()` +
    `Count`/`Sum`/`Avg`, which Django compiles into a single SQL query
    (GROUP BY / aggregate functions) executed by the database. We only ever
    pull back the *already-reduced* result rows (a handful of numbers per
    group), never the underlying Booking/Seat rows themselves.
  * Every query filters on an indexed column first (`status`, `booked_at`,
    `theater_id` -- see movies/models.py Meta.indexes) so the database can
    use an index range scan instead of a sequential scan even as the
    bookings table grows into the hundreds of thousands of rows.
  * Each function is wrapped by `cached_query`, which memoizes the result
    in Django's cache framework (LocMemCache locally; swap-in Redis in
    prod, see settings.py) for ANALYTICS_CACHE_TTL_SECONDS. This trades a
    few minutes of staleness for avoiding re-aggregating the whole table on
    every dashboard page view -- the dashboard is read-heavy and eventually
    consistent numbers are acceptable for a reporting view.
"""

from django.core.cache import cache
from django.conf import settings
from django.db.models import Count, Sum, Q, F, ExpressionWrapper, FloatField
from django.db.models.functions import TruncDay, TruncWeek, TruncMonth, ExtractHour
from django.utils import timezone

from movies.models import Booking, BookingStatus, Theater


def cached_query(cache_key):
    def decorator(func):
        def wrapper(*args, **kwargs):
            key = f"dashboard:{cache_key}"
            value = cache.get(key)
            if value is None:
                value = func(*args, **kwargs)
                cache.set(key, value, timeout=getattr(settings, "ANALYTICS_CACHE_TTL_SECONDS", 300))
            return value
        return wrapper
    return decorator


@cached_query("revenue_by_period")
def revenue_by_period(days=90):
    """Daily/weekly/monthly revenue over the trailing `days` window, each
    computed as one GROUP BY query against the (status, booked_at) index."""
    since = timezone.now() - timezone.timedelta(days=days)
    base = Booking.objects.filter(status=BookingStatus.CONFIRMED, booked_at__gte=since)

    daily = list(
        base.annotate(period=TruncDay('booked_at')).values('period')
        .annotate(revenue=Sum('amount'), bookings=Count('id')).order_by('period')
    )
    weekly = list(
        base.annotate(period=TruncWeek('booked_at')).values('period')
        .annotate(revenue=Sum('amount'), bookings=Count('id')).order_by('period')
    )
    monthly = list(
        base.annotate(period=TruncMonth('booked_at')).values('period')
        .annotate(revenue=Sum('amount'), bookings=Count('id')).order_by('period')
    )
    return {"daily": daily, "weekly": weekly, "monthly": monthly}


@cached_query("most_popular_movies")
def most_popular_movies(limit=10):
    return list(
        Booking.objects.filter(status=BookingStatus.CONFIRMED)
        .values('movie_id', 'movie__name')
        .annotate(total_bookings=Count('id'), total_revenue=Sum('amount'))
        .order_by('-total_bookings')[:limit]
    )


@cached_query("busiest_theaters")
def busiest_theaters(limit=10):
    """Occupancy rate computed entirely in SQL via annotate + a computed
    expression, rather than fetching every Seat row into Python."""
    qs = (
        Theater.objects.annotate(
            total_seats=Count('seats', distinct=True),
            booked_seats=Count('seats', filter=Q(seats__is_booked=True), distinct=True),
        )
        .filter(total_seats__gt=0)
        .annotate(
            occupancy_rate=ExpressionWrapper(
                F('booked_seats') * 100.0 / F('total_seats'), output_field=FloatField()
            )
        )
        .order_by('-occupancy_rate')
        .values('id', 'name', 'total_seats', 'booked_seats', 'occupancy_rate')[:limit]
    )
    return list(qs)


@cached_query("peak_booking_hours")
def peak_booking_hours():
    return list(
        Booking.objects.filter(status=BookingStatus.CONFIRMED)
        .annotate(hour=ExtractHour('booked_at'))
        .values('hour')
        .annotate(count=Count('id'))
        .order_by('hour')
    )


@cached_query("cancellation_rate")
def cancellation_rate():
    totals = Booking.objects.aggregate(
        total=Count('id'),
        cancelled=Count('id', filter=Q(status=BookingStatus.CANCELLED)),
    )
    total = totals['total'] or 0
    cancelled = totals['cancelled'] or 0
    rate = (cancelled / total * 100) if total else 0
    return {"total": total, "cancelled": cancelled, "rate": round(rate, 2)}


@cached_query("summary_totals")
def summary_totals():
    agg = Booking.objects.filter(status=BookingStatus.CONFIRMED).aggregate(
        total_revenue=Sum('amount'), total_bookings=Count('id')
    )
    return {
        "total_revenue": agg['total_revenue'] or 0,
        "total_bookings": agg['total_bookings'] or 0,
    }


def invalidate_dashboard_cache():
    """Call after data changes you want reflected immediately (rarely
    needed given the short TTL, but handy for tests/demos)."""
    for key in [
        "revenue_by_period", "most_popular_movies", "busiest_theaters",
        "peak_booking_hours", "cancellation_rate", "summary_totals",
    ]:
        cache.delete(f"dashboard:{key}")
