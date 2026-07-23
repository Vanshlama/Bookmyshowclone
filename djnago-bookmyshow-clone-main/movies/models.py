import uuid

from django.conf import settings
from django.db import models
from django.contrib.auth.models import User
from django.utils import timezone


class Genre(models.Model):
    """Normalized genre table so multi-select genre filtering can use a
    simple, well-indexed join instead of scanning a comma-separated string
    column (which cannot be indexed usefully)."""

    name = models.CharField(max_length=50, unique=True, db_index=True)
    slug = models.SlugField(max_length=60, unique=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


# Kept as a constrained choice list (rather than free text) so the filter
# panel can enumerate every possible value cheaply, and so `language`
# remains a single indexed column instead of a second M2M/join -- languages
# rarely combine per-movie in this domain the way genres do.
LANGUAGE_CHOICES = [
    ("en", "English"),
    ("hi", "Hindi"),
    ("ta", "Tamil"),
    ("te", "Telugu"),
    ("kn", "Kannada"),
    ("ml", "Malayalam"),
    ("mr", "Marathi"),
    ("pa", "Punjabi"),
    ("bn", "Bengali"),
    ("other", "Other"),
]


class Movie(models.Model):
    name = models.CharField(max_length=255, db_index=True)
    image = models.ImageField(upload_to="movies/", blank=True, null=True)
    rating = models.DecimalField(max_digits=3, decimal_places=1, db_index=True)
    cast = models.TextField()
    description = models.TextField(blank=True, null=True)

    genres = models.ManyToManyField(Genre, related_name='movies', blank=True)
    language = models.CharField(
        max_length=10, choices=LANGUAGE_CHOICES, default="en", db_index=True
    )

    # Feature 3: YouTube trailer embedding. We only ever store the raw URL
    # here -- validation/sanitization (domain allow-list, ID extraction)
    # happens in movies/utils.py:get_safe_youtube_embed(), never by trusting
    # this field directly in a template.
    trailer_url = models.URLField(max_length=500, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        indexes = [
            # Supports the common "filter by language + sort by rating" and
            # "filter by language + newest first" query shapes without a
            # full-table scan, per feature 1's requirement.
            models.Index(fields=['language', '-rating'], name='movie_lang_rating_idx'),
            models.Index(fields=['language', '-created_at'], name='movie_lang_created_idx'),
        ]

    def __str__(self):
        return self.name


class Theater(models.Model):
    name = models.CharField(max_length=255)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE, related_name='theaters')
    time = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['movie', 'time'], name='theater_movie_time_idx'),
        ]

    def __str__(self):
        return f'{self.name} - {self.movie.name} at {self.time}'


class Seat(models.Model):
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE, related_name='seats')
    seat_number = models.CharField(max_length=10)
    is_booked = models.BooleanField(default=False, db_index=True)
    price = models.DecimalField(max_digits=8, decimal_places=2, default=200)

    class Meta:
        unique_together = ('theater', 'seat_number')
        indexes = [
            models.Index(fields=['theater', 'is_booked'], name='seat_theater_booked_idx'),
        ]

    def __str__(self):
        return f'{self.seat_number} in {self.theater.name}'

    def is_locked(self):
        lock = getattr(self, 'lock', None)
        return bool(lock and lock.expires_at > timezone.now())


class SeatLock(models.Model):
    """Feature 5: a temporary, atomic hold on a seat while a user is
    checking out. A row here + the OneToOneField's implicit unique
    constraint is what makes "two users grab the same seat at the same
    millisecond" impossible at the database level (see movies/services.py
    for how it's created inside `select_for_update`)."""

    seat = models.OneToOneField(Seat, on_delete=models.CASCADE, related_name='lock')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='seat_locks')
    session_key = models.CharField(max_length=40)
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=['expires_at'], name='seatlock_expires_idx'),
        ]

    def is_expired(self):
        return timezone.now() >= self.expires_at

    def __str__(self):
        return f'Lock on {self.seat} by {self.user} until {self.expires_at}'


class BookingStatus(models.TextChoices):
    PENDING_PAYMENT = 'pending_payment', 'Pending payment'
    CONFIRMED = 'confirmed', 'Confirmed'
    CANCELLED = 'cancelled', 'Cancelled'
    FAILED = 'failed', 'Failed'


class Booking(models.Model):
    booking_ref = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='bookings')
    seat = models.OneToOneField(Seat, on_delete=models.CASCADE)
    movie = models.ForeignKey(Movie, on_delete=models.CASCADE)
    theater = models.ForeignKey(Theater, on_delete=models.CASCADE)
    amount = models.DecimalField(max_digits=8, decimal_places=2, default=0)
    status = models.CharField(
        max_length=20, choices=BookingStatus.choices, default=BookingStatus.PENDING_PAYMENT,
        db_index=True,
    )
    payment = models.ForeignKey(
        'payments.Payment', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='bookings',
    )
    booked_at = models.DateTimeField(auto_now_add=True, db_index=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(fields=['theater', 'status'], name='booking_theater_status_idx'),
            models.Index(fields=['booked_at'], name='booking_booked_at_idx'),
        ]

    def __str__(self):
        return f'Booking by {self.user.username} for {self.seat.seat_number} at {self.theater.name}'
