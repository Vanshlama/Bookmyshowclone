"""
Generates a large, realistic dataset so the filtering (Feature 1) and
analytics (Feature 6) query paths can actually be exercised/benchmarked at
the scale the assignment calls for, without needing 5,000 real movie
posters. Uses bulk_create in batches (not one INSERT per row) to keep
seeding itself fast.

Usage:
    python manage.py seed_demo_data --movies 5000 --bookings 50000
"""

import random
from datetime import timedelta

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from movies.models import (
    Booking, BookingStatus, Genre, LANGUAGE_CHOICES, Movie, Seat, Theater,
)

GENRE_NAMES = [
    "Action", "Comedy", "Drama", "Thriller", "Romance", "Horror",
    "Sci-Fi", "Fantasy", "Animation", "Documentary", "Musical", "Crime",
]


class Command(BaseCommand):
    help = "Seed a large demo dataset for load-testing filters and analytics."

    def add_arguments(self, parser):
        parser.add_argument("--movies", type=int, default=5000)
        parser.add_argument("--bookings", type=int, default=50000)
        parser.add_argument("--batch-size", type=int, default=1000)

    def handle(self, *args, **options):
        n_movies = options["movies"]
        n_bookings = options["bookings"]
        batch = options["batch_size"]

        genres = [Genre.objects.get_or_create(name=n, defaults={"slug": n.lower()})[0] for n in GENRE_NAMES]
        demo_user, _ = User.objects.get_or_create(username="demo_seed_user", defaults={"email": "seed@example.com"})

        self.stdout.write(f"Seeding {n_movies} movies...")
        existing = Movie.objects.count()
        to_create = max(0, n_movies - existing)
        movies_batch = []
        created_movies = []
        for i in range(to_create):
            m = Movie(
                name=f"Demo Movie {existing + i + 1}",
                image="movies/placeholder.jpg",
                rating=round(random.uniform(1, 10), 1),
                cast="Various Actors",
                language=random.choice(LANGUAGE_CHOICES)[0],
            )
            movies_batch.append(m)
            if len(movies_batch) >= batch:
                Movie.objects.bulk_create(movies_batch)
                created_movies.extend(movies_batch)
                movies_batch = []
        if movies_batch:
            Movie.objects.bulk_create(movies_batch)
            created_movies.extend(movies_batch)

        # Re-fetch to get PKs (bulk_create on sqlite/postgres w/ Django 3.2+
        # populates PKs, but re-query to be safe across backends).
        all_movies = list(Movie.objects.all()[:n_movies])
        self.stdout.write("Assigning genres...")
        through_rows = []
        MovieGenres = Movie.genres.through
        for m in all_movies:
            if m.genres.exists():
                continue
            for g in random.sample(genres, k=random.randint(1, 3)):
                through_rows.append(MovieGenres(movie_id=m.id, genre_id=g.id))
        if through_rows:
            MovieGenres.objects.bulk_create(through_rows, ignore_conflicts=True, batch_size=batch)

        self.stdout.write(f"Seeding theaters + seats for up to {min(len(all_movies), 200)} movies...")
        theaters = list(Theater.objects.all())
        if not theaters:
            theater_batch = []
            for m in all_movies[:200]:
                for slot in range(2):
                    theater_batch.append(Theater(
                        name=f"Screen {slot + 1}", movie=m,
                        time=timezone.now() + timedelta(days=random.randint(0, 14), hours=random.randint(10, 22)),
                    ))
            Theater.objects.bulk_create(theater_batch, batch_size=batch)
            theaters = list(Theater.objects.all())

            seat_batch = []
            for t in theaters:
                for row in "ABCDEFGHIJ":
                    for num in range(1, 11):
                        seat_batch.append(Seat(theater=t, seat_number=f"{row}{num}", price=random.choice([150, 200, 300])))
            Seat.objects.bulk_create(seat_batch, batch_size=batch)

        self.stdout.write(f"Seeding {n_bookings} confirmed bookings...")
        seats = list(Seat.objects.select_related("theater__movie").all())
        if not seats:
            self.stdout.write(self.style.WARNING("No seats available to book; skipping booking seed."))
            return

        existing_bookings = Booking.objects.count()
        to_create_bookings = max(0, n_bookings - existing_bookings)
        booking_batch = []
        now = timezone.now()
        for i in range(to_create_bookings):
            seat = random.choice(seats)
            when = now - timedelta(days=random.randint(0, 90), hours=random.randint(0, 23))
            status = random.choices(
                [BookingStatus.CONFIRMED, BookingStatus.CANCELLED],
                weights=[92, 8],
            )[0]
            booking_batch.append(Booking(
                user=demo_user,
                seat_id=seat.id,
                movie_id=seat.theater.movie_id,
                theater_id=seat.theater_id,
                amount=seat.price,
                status=status,
            ))
            if len(booking_batch) >= batch:
                Booking.objects.bulk_create(booking_batch, batch_size=batch)
                booking_batch = []
        if booking_batch:
            Booking.objects.bulk_create(booking_batch, batch_size=batch)

        # booked_at has auto_now_add so bulk_create sets it to "now" for all
        # rows; backfill with varied timestamps so analytics charts aren't flat.
        self.stdout.write("Randomizing booking timestamps for realistic analytics...")
        recent = list(Booking.objects.order_by('-id')[:to_create_bookings])
        for b in recent:
            b.booked_at = now - timedelta(days=random.randint(0, 90), hours=random.randint(0, 23))
        with transaction.atomic():
            Booking.objects.bulk_update(recent, ["booked_at"], batch_size=batch)

        self.stdout.write(self.style.SUCCESS(
            f"Done. Movies={Movie.objects.count()} Theaters={Theater.objects.count()} "
            f"Seats={Seat.objects.count()} Bookings={Booking.objects.count()}"
        ))
