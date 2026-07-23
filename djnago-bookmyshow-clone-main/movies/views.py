import json
import logging

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Movie, Theater, Seat, SeatLock, Genre, LANGUAGE_CHOICES
from .services import acquire_seat_locks, release_locks_for_user, SeatUnavailableError
from .utils import get_safe_youtube_embed_url

logger = logging.getLogger("movies")

PAGE_SIZE = 12


def movie_list(request):
    """Feature 1: scalable genre/language filtering with query optimization.

    Query-performance notes (see also movies/models.py Meta.indexes):
      * Genre/language filters and the base search all translate to a
        single indexed WHERE clause each (name__icontains on an indexed
        `name` column, `language__in` on the indexed `language` column,
        and `genres__slug__in` which hits Genre's unique/indexed slug and
        joins through the M2M's own PK-indexed through table) -- there is
        no full scan of the Movie table itself for any of these.
      * `.distinct()` is only applied when a genre filter is active (an
        M2M join can multiply rows); we avoid it otherwise since DISTINCT
        forces an extra sort/hash step the DB doesn't need for the common
        no-genre-filter case.
      * Pagination uses Django's Paginator (`LIMIT/OFFSET` under the hood)
        applied *after* filtering, not by slicing an already-evaluated
        Python list, so only one page's worth of rows is ever pulled into
        memory even against a 5,000+ row catalog.
      * Facet counts (how many movies match each genre/language) are each
        one more GROUP BY query -- still O(distinct facet values), not
        O(movies) -- and are computed against "all filters except this
        facet's own dimension" so picking a language never zeroes out that
        language's own checkbox count.

    Trade-off: facet counts cost up to 2 extra queries per request beyond
    the main listing query. For a catalog this size that's a good trade
    (a handful of fast, indexed GROUP BY queries) versus computing counts
    in Python, which would require pulling every matching row.
    """
    search_query = request.GET.get('search', '').strip()
    selected_genres = [g for g in request.GET.getlist('genre') if g]
    selected_languages = [l for l in request.GET.getlist('language') if l]
    sort = request.GET.get('sort', 'name')
    page_number = request.GET.get('page', 1)

    movies = Movie.objects.all()
    if search_query:
        movies = movies.filter(name__icontains=search_query)
    if selected_languages:
        movies = movies.filter(language__in=selected_languages)
    if selected_genres:
        movies = movies.filter(genres__slug__in=selected_genres).distinct()

    sort_map = {
        'name': 'name', '-name': '-name',
        'rating': '-rating', 'newest': '-created_at',
    }
    movies = movies.order_by(sort_map.get(sort, 'name')).prefetch_related('genres')

    paginator = Paginator(movies, PAGE_SIZE)
    page_obj = paginator.get_page(page_number)

    # --- dynamic facet counts (each is its own small aggregate query) ---
    lang_scope = Movie.objects.all()
    if search_query:
        lang_scope = lang_scope.filter(name__icontains=search_query)
    if selected_genres:
        lang_scope = lang_scope.filter(genres__slug__in=selected_genres).distinct()
    lang_count_rows = {
        row['language']: row['count']
        for row in lang_scope.values('language').annotate(count=Count('id', distinct=True))
    }
    language_facets = [
        {"code": code, "label": label, "count": lang_count_rows.get(code, 0)}
        for code, label in LANGUAGE_CHOICES
    ]

    genre_scope = Movie.objects.all()
    if search_query:
        genre_scope = genre_scope.filter(name__icontains=search_query)
    if selected_languages:
        genre_scope = genre_scope.filter(language__in=selected_languages)
    genre_facets = list(
        Genre.objects.annotate(
            count=Count('movies', filter=Q(movies__in=genre_scope), distinct=True)
        ).order_by('name')
    )

    return render(request, 'movies/movie_list.html', {
        'movies': page_obj,
        'page_obj': page_obj,
        'language_facets': language_facets,
        'genre_facets': genre_facets,
        'selected_genres': selected_genres,
        'selected_languages': selected_languages,
        'sort': sort,
        'search_query': search_query,
    })


def theater_list(request, movie_id):
    movie = get_object_or_404(Movie.objects.prefetch_related('genres'), id=movie_id)
    theaters = Theater.objects.filter(movie=movie).order_by('time')
    trailer_embed_url = get_safe_youtube_embed_url(movie.trailer_url)
    return render(request, 'movies/theater_list.html', {
        'movie': movie,
        'theaters': theaters,
        'trailer_embed_url': trailer_embed_url,  # None -> template shows fallback
    })


@login_required(login_url='/login/')
def book_seats(request, theater_id):
    """Feature 5: seat map + reservation entry point.

    GET shows the seat map. A seat renders as:
      * sold      -> Seat.is_booked
      * held      -> an unexpired SeatLock by *someone else*
      * yours     -> an unexpired SeatLock by *this* user (resuming checkout)
      * available -> anything else
    """
    theater = get_object_or_404(Theater.objects.select_related('movie'), id=theater_id)
    seats = Seat.objects.filter(theater=theater).select_related('lock').order_by('seat_number')

    now = timezone.now()
    seat_states = []
    for seat in seats:
        lock = getattr(seat, 'lock', None)
        active_lock = lock and lock.expires_at > now
        if seat.is_booked:
            state = 'sold'
        elif active_lock and lock.user_id == request.user.id:
            state = 'yours'
        elif active_lock:
            state = 'held'
        else:
            state = 'available'
        seat_states.append({'seat': seat, 'state': state})

    return render(request, 'movies/seat_selection.html', {
        'theater': theater,
        'seat_states': seat_states,
        'lock_seconds': _lock_duration(),
    })


def _lock_duration():
    from django.conf import settings
    return getattr(settings, 'SEAT_LOCK_DURATION_SECONDS', 120)


@login_required(login_url='/login/')
@require_POST
def lock_seats(request, theater_id):
    """AJAX endpoint: atomically hold the requested seats for this user for
    SEAT_LOCK_DURATION_SECONDS (see movies/services.py for the concurrency
    guarantees). Returns the lock expiry so the frontend can run a
    countdown timer."""
    theater = get_object_or_404(Theater, id=theater_id)
    try:
        seat_ids = [int(s) for s in json.loads(request.body or "{}").get("seat_ids", [])]
    except (ValueError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid request."}, status=400)

    if not seat_ids:
        return JsonResponse({"error": "No seats selected."}, status=400)

    if not request.session.session_key:
        request.session.save()

    try:
        result = acquire_seat_locks(theater.id, seat_ids, request.user, request.session.session_key)
    except SeatUnavailableError as exc:
        return JsonResponse({"error": f"Seat {exc.seat_number} is no longer available."}, status=409)

    expires_at = result.locks[0].expires_at.isoformat() if result.locks else None
    return JsonResponse({"ok": True, "expires_at": expires_at, "seat_ids": seat_ids})


@login_required(login_url='/login/')
@require_POST
def release_seats(request, theater_id):
    """AJAX endpoint used when the user cancels/leaves checkout early --
    frees the seats immediately instead of waiting for the lock timeout."""
    try:
        seat_ids = [int(s) for s in json.loads(request.body or "{}").get("seat_ids", [])]
    except (ValueError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid request."}, status=400)
    release_locks_for_user(theater_id, seat_ids, request.user)
    return JsonResponse({"ok": True})
