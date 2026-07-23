# BookMySeat — Feature Implementation Report

This report documents the six features implemented on top of the original
Django BookMyShow-clone, the design decisions behind each, and the
trade-offs made.

> ⚠️ **Important — read before running**: this code was written and
> syntax-checked in a sandbox with no internet access, so it has **not**
> been run against a live Django server or database. Before using it,
> follow the "Setup & verification" section below and read
> `python manage.py check` / test output carefully. Treat this as a
> thorough, complete first implementation that needs a normal local
> QA pass, not as pre-verified production code.

## 0. Security fix (unrelated to the 6 features, but critical)

The original `bookmyseat/settings.py` had a **live Postgres connection
string, including its password, committed in plaintext**:

```
DATABASES['default'] = dj_database_url.parse('postgresql://django_bookmyshow_user:uF7eu2Gn...@dpg-.../django_bookmyshow')
```

This has been removed and replaced with `DATABASE_URL` read from an
environment variable (falls back to local SQLite if unset). **That
credential should be treated as compromised — rotate/revoke it on the
database provider immediately if it's still live.** Never commit real
credentials again; use a `.env` file (git-ignored) or your host's secrets
manager.

## 1. Scalable genre/language filtering with query optimization

* `Genre` is a normalized, indexed table joined to `Movie` via a
  many-to-many, rather than a comma-separated string column — this keeps
  filtering a real indexed join instead of a `LIKE '%genre%'` scan.
* `Movie.language` is a single indexed `CharField` with a fixed choice
  list, so the whole set of possible facet values is known without a
  `DISTINCT` query.
* Composite indexes (`movie_lang_rating_idx`, `movie_lang_created_idx`)
  support the two most common query shapes: filter-by-language +
  sort-by-rating, and filter-by-language + sort-by-newest.
* Pagination uses Django's `Paginator` (SQL `LIMIT`/`OFFSET`) applied
  *after* filtering, so only one page of rows is ever materialized —
  correct behaviour at 5,000+ or 500,000+ movies alike.
* Facet counts (movies-per-genre, movies-per-language) are computed with
  `.annotate(Count(...))` GROUP BY queries scoped to "every filter except
  this dimension," so picking a language doesn't zero out that language's
  own checkbox count. This costs 2 extra small aggregate queries per page
  load — a deliberate trade-off: flexible, accurate live counts in
  exchange for a bounded, small number of extra indexed queries, instead
  of pre-computing/caching counts (which would need cache invalidation
  logic and would go stale between bookings).
* `.distinct()` is applied only when a genre filter is active, since only
  the M2M join can duplicate rows — avoiding an unnecessary `DISTINCT`
  sort/hash step in the common case.

Code: `movies/models.py`, `movies/views.py::movie_list`,
`templates/movies/movie_list.html`.

## 2. Automated ticket email confirmation with a template engine

* Uses Django's own template engine (`render_to_string`) for both a plain
  text and an HTML version of the confirmation email —
  `templates/email/booking_confirmation.{txt,html}`.
* **Non-blocking**: `notifications/emailer.py::queue_booking_confirmation_email()`
  does one fast DB insert (`EmailLog`, status `pending`) and hands off the
  actual SMTP call to a daemon thread — the booking/payment HTTP response
  is never blocked on mail delivery.
* **Background queue**: `EmailLog` *is* the queue. In addition to the
  best-effort thread, `python manage.py process_pending_emails --loop`
  drains any still-pending rows on a schedule — this is the durable
  backstop if the webserver process restarts before the thread finishes.
* **Retry logic**: failed sends get exponential backoff
  (`EMAIL_QUEUE_BASE_BACKOFF_SECONDS * 2^(attempt-1)`) up to
  `EMAIL_QUEUE_MAX_RETRIES`, after which the row is marked `failed`.
* **Logging/monitoring**: every attempt (success or failure) is logged to
  the `notifications` logger (console + rotating file, see
  `LOGGING` in `settings.py`), and `EmailLog` is fully visible/filterable
  in `/admin/`.
* **No sensitive data exposure**: we never see or store card numbers (the
  gateway handles PCI-scope data) — the email only contains booking
  details, seat numbers, amount, and a payment *id* (not a raw payment
  credential).

Trade-off: a Celery + Redis/RabbitMQ queue would be the production-grade
choice; this in-process-thread + DB-table approach was chosen because it
needs zero extra infrastructure to demonstrate the same guarantees
(non-blocking, retryable, monitorable) in this environment. Swapping to
Celery later only touches `queue_booking_confirmation_email()` — nothing
about when/why emails are triggered would change.

## 3. Secure YouTube trailer embedding with performance controls

* `movies/utils.py::extract_youtube_id()` is the only code path allowed to
  turn a stored `trailer_url` into something rendered in HTML. It:
  1. Rejects any URL whose host isn't on an explicit YouTube allow-list.
  2. Extracts an 11-character video ID with a strict regex.
  3. Discards everything else about the original URL.
* The template then builds a **brand new** `youtube-nocookie.com/embed/<id>`
  URL from that validated ID — the original (attacker-controllable) string
  never reaches the page. This is what prevents `javascript:` URLs, stray
  HTML/script injection, or embedding of an unrelated/malicious site,
  independent of (in addition to) Django's normal autoescaping.
* The `<iframe>` uses `loading="lazy"` (native browser lazy-loading — it
  won't even establish a connection to YouTube until the frame nears the
  viewport) and a restrictive `sandbox` attribute.
* If `trailer_url` is missing or fails validation, the template shows a
  plain "trailer unavailable" fallback instead of erroring.
* Admin input is additionally validated at save time (`movies/forms.py`)
  so an editor gets immediate feedback instead of a silently-broken
  trailer showing up later.

## 4. Payment gateway integration (Razorpay) with idempotency & webhook security

Full lifecycle, implemented in `payments/`:

1. **Create order** (`views.create_order`) — client has already locked
   seats (Feature 5). We create/reuse a `Payment` row keyed by a supplied
   `idempotency_key`; a retried/duplicated request with the same key
   returns the *existing* order instead of creating a second charge.
2. **Client callback** (`views.checkout_callback`) — Razorpay Checkout
   posts back an order id, payment id, and signature. We verify the
   signature **server-side** with our own HMAC-SHA256 computation
   (`payments/gateway.py::verify_checkout_signature`) — a "success" claim
   from the browser alone is never trusted.
3. **Webhook** (`views.razorpay_webhook`) — the authoritative,
   server-to-server path. Verifies `X-Razorpay-Signature` against
   `RAZORPAY_WEBHOOK_SECRET` (a *different* secret from the checkout one,
   so a leaked checkout signature can't be replayed at the webhook).
   Every event is recorded in `WebhookEvent` keyed by
   `(provider, event_id)` — a duplicate delivery of the same event
   (which providers do intentionally, "at least once" delivery) is
   detected and treated as a no-op.
4. **Booking confirmation** (`services.confirm_booking_for_payment`) —
   wrapped in `transaction.atomic()` and guarded by `Payment.status`, so
   it's safe to be called from both the callback and the webhook without
   double-booking or double-sending the confirmation email.

**Fraud / replay mitigation**: forging "payment succeeded" requires the
provider's secret key, not just an order id; replayed webhook payloads are
no-ops; the charged amount is always computed server-side from seat prices
at order-creation time, never taken from anything the client/webhook
claims.

**Timeouts / partial failures**: if the gateway never responds, the
underlying `SeatLock` (Feature 5) simply expires on its own — there's no
"stuck" state. If a webhook reports `payment.failed`, we mark the payment
failed and release the seat lock immediately rather than waiting out the
lock timeout. If a payment succeeds but the seat lock has meanwhile
expired (e.g. a very slow gateway), we do **not** silently overbook —
`Payment.status` becomes `refund_required` and it's logged at `ERROR` for
an operator to action.

Runs in **mock mode** automatically if `RAZORPAY_KEY_ID`/`SECRET` aren't
set, so the entire flow (idempotency, webhook processing, signature
checks against a mock secret) is exercisable without a live merchant
account — see `settings.PAYMENTS_MOCK_MODE`.

## 5. Concurrency-safe seat reservation with auto timeout

* `SeatLock` is a `OneToOneField` to `Seat` — the database's own unique
  constraint makes two simultaneous locks on the same seat structurally
  impossible, independent of application logic.
* `movies/services.py::acquire_seat_locks()` wraps the whole
  check-then-lock sequence in `transaction.atomic()` with
  `Seat.objects.select_for_update()`. This takes a row-level lock, so if
  two users click "book" on the same seat within milliseconds, the second
  request **blocks** until the first transaction commits, then re-checks
  seat state and fails cleanly — this is what prevents double booking
  under real concurrency, not just a naive `if not is_booked` check.
* **Consistency model**: pessimistic (lock-then-check) rather than
  optimistic (version column + retry), chosen because seat selection is a
  short, low-contention critical section — a brief block is preferable to
  forcing users through a retry loop.
* **Auto timeout**: locks carry `expires_at`; every read path (seat map,
  order creation, booking confirmation) treats an expired lock as if it
  doesn't exist, so correctness never depends on a sweeper having run
  recently. `python manage.py release_expired_locks --loop` (or a cron
  entry) reclaims expired rows so the table doesn't grow unbounded.
* **Edge cases handled**: app closed / network dropped mid-checkout → lock
  just expires, seat frees itself automatically; same user on two devices
  → second device is treated the same as any other user for lock
  contention; payment succeeds after the lock already expired → flagged
  for refund rather than silently double-booking (see Feature 4).

## 6. Advanced admin analytics dashboard with aggregation optimization

* **Role-based access** (`dashboard/decorators.py`): requires
  authentication, then either `is_superuser` or (`is_staff` **and**
  membership in the "Analytics Viewers" group) — so read-only analytics
  access can be delegated without granting full Django-admin rights.
  Unauthenticated users are redirected to login rather than shown a 403
  that would confirm the URL exists.
* **All queries are DB-level aggregations** (`dashboard/queries.py`):
  revenue by day/week/month (`TruncDay/Week/Month` + `Sum`), most popular
  movies (`Count` + `Sum`, grouped), busiest theaters/occupancy rate
  (`Count` with a `filter=Q(...)` + a computed `ExpressionWrapper`
  division, entirely in SQL), peak booking hours (`ExtractHour` + `Count`),
  cancellation rate (`aggregate` with conditional `Count`). None of these
  ever pull individual `Booking`/`Seat` rows into Python — only the
  already-reduced group results, which is what keeps this correct at
  50,000+ bookings instead of degrading linearly with table size.
* Every aggregate query filters first on the indexed `status` and
  `booked_at` columns (see `movies/models.py` `Meta.indexes`) so the
  database can use an index range scan rather than a full table scan.
* **Caching**: every query function is wrapped by `dashboard/queries.py::cached_query`,
  which memoizes results in Django's cache framework for
  `ANALYTICS_CACHE_TTL_SECONDS` (default 5 minutes). Configured as
  `LocMemCache` for zero-dependency local development; swapping to Redis
  for a real multi-process deployment is a one-line `CACHES` change
  documented in `settings.py`. Trade-off: dashboard numbers can lag live
  activity by up to the TTL — acceptable for a reporting view, and far
  cheaper than re-aggregating the whole table on every page load.
* `python manage.py seed_demo_data --movies 5000 --bookings 50000` seeds a
  realistic dataset (via batched `bulk_create`) so the filtering and
  analytics paths above can actually be run/benchmarked at the scale the
  assignment specifies.

### Admin credentials (as required: "Admin password must be shared in report")

Run `python manage.py create_demo_admin` to create this account (also adds
it to the "Analytics Viewers" group and grants `is_staff`/`is_superuser`):

| Field    | Value                      |
|----------|----------------------------|
| Username | `admin`                    |
| Password | `BookMySeat!Admin2026`     |
| Email    | `admin@bookmyseat.local`   |

This is a **local/demo credential only**. Rotate it
(`python manage.py changepassword admin`) before deploying anywhere real,
and never reuse it for any other system. Passwords are stored using
Django's default `PBKDF2` password hasher (never in plaintext) —
`AUTH_PASSWORD_VALIDATORS` in `settings.py` also enforces minimum
strength/similarity/commonality checks on any future password change.

## Setup & verification

This code has **not** been executed (no internet access / no Django
install in the environment it was written in). To verify locally:

```bash
python -m venv venv && source venv/bin/activate
pip install -r requirements.txt

# .env (or export directly) — at minimum:
export DJANGO_SECRET_KEY="generate-a-real-one"
export DJANGO_DEBUG=True
# DATABASE_URL is optional; defaults to local sqlite if unset

python manage.py makemigrations movies payments notifications dashboard users
python manage.py migrate
python manage.py create_demo_admin
python manage.py seed_demo_data --movies 200 --bookings 2000   # small smoke-test size first
python manage.py runserver
```

Then in a second terminal, for the background workers:

```bash
python manage.py release_expired_locks --loop     # Feature 5 scheduler
python manage.py process_pending_emails --loop    # Feature 2 queue drainer
```

Visit `/movies/` (filters), pick a movie → theater → seats (lock + timer),
`/payments/.../checkout/` (mock-mode pay button works with no Razorpay
account), `/dashboard/` while logged in as `admin`.

### Known gaps to close during that pass

* No automated test suite was added for the new apps (the original repo
  had empty `tests.py` stubs) — worth adding `pytest-django` coverage for
  `movies/services.py` (concurrent lock acquisition) and
  `payments/services.py` (idempotency/webhook replay) especially.
* `MEDIA_ROOT/movies/placeholder.jpg` referenced by `seed_demo_data` won't
  exist until you add a placeholder image, or seeded demo movies will 404
  on their image — real movie uploads are unaffected.
* Genre/language admin UI could use `django-select2` or similar if the
  genre list grows very large; a plain `filter_horizontal` widget is used
  for now.
