import json
from decimal import Decimal

from django.http import JsonResponse
from django.shortcuts import render

from .decorators import analytics_access_required
from . import queries


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return float(o)
        return super().default(o)


@analytics_access_required
def dashboard_home(request):
    data = {
        "summary": queries.summary_totals(),
        "revenue": queries.revenue_by_period(),
        "popular_movies": queries.most_popular_movies(),
        "busiest_theaters": queries.busiest_theaters(),
        "peak_hours": queries.peak_booking_hours(),
        "cancellation": queries.cancellation_rate(),
    }
    return render(request, "dashboard/dashboard.html", {
        "data_json": json.dumps(data, cls=DecimalEncoder, default=str),
        "data": data,
    })


@analytics_access_required
def dashboard_api(request):
    """JSON endpoint for the same data, in case a JS-heavy frontend or an
    external tool wants to poll it directly. Protected by the same
    role-based check as the HTML page."""
    data = {
        "summary": queries.summary_totals(),
        "revenue": queries.revenue_by_period(),
        "popular_movies": queries.most_popular_movies(),
        "busiest_theaters": queries.busiest_theaters(),
        "peak_hours": queries.peak_booking_hours(),
        "cancellation": queries.cancellation_rate(),
    }
    return JsonResponse(data, encoder=DecimalEncoder, safe=True)
