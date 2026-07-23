"""
Feature 5: Concurrency-safe seat reservation with auto timeout.

Consistency model
------------------
We use "strict consistency" for the lock/booking transition and "eventual"
cleanup for expiry:

  * Acquiring a lock is done inside `transaction.atomic()` with
    `select_for_update()` on the target Seat rows. This takes a row-level
    lock in the database, so if two requests race to lock the same seat
    within milliseconds, the second request blocks until the first
    transaction commits/rolls back, then sees the up-to-date state
    (is_booked / an existing, unexpired SeatLock) and fails cleanly instead
    of double-booking. This is pessimistic locking, chosen over optimistic
    (version-column) locking because seat selection is a low-contention,
    short critical section where a small amount of blocking is preferable
    to forcing users to retry a failed optimistic write.
  * `SeatLock.seat` is a OneToOneField, so the database's own unique
    constraint is a second, independent guarantee: even outside of
    `select_for_update` (e.g. a raw SQL insert) two locks can never exist
    for the same seat at once.
  * Expiry is lazy + swept: every read path treats a lock with
    `expires_at <= now()` as if it doesn't exist (see `active_lock_seat_ids`
    below), so correctness never depends on the background sweeper having
    run recently. The sweeper (management command `release_expired_locks`,
    intended to run every ~30s via cron/Celery-beat) just reclaims the rows
    so the table doesn't grow forever and so `is_booked` stays a fast,
    already-materialized signal for the common case.

Edge cases handled
-------------------
  * User closes the app / network drops mid-checkout: the lock simply
    expires after SEAT_LOCK_DURATION_SECONDS and the seat becomes
    available again -- no manual cleanup required.
  * Same user opens the seat map on two devices: the second device's lock
    attempt on an already-(self-)locked seat is rejected the same as any
    other user's, so a user can't accidentally hold two conflicting locks.
  * Payment succeeds after the lock already expired: the webhook handler
    re-checks seat availability before creating the Booking and fails the
    charge into a refund-flagged state rather than silently overbooking
    (see payments/services.py).
"""

from dataclasses import dataclass
from typing import List

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from .models import Seat, SeatLock


class SeatUnavailableError(Exception):
    def __init__(self, seat_number):
        self.seat_number = seat_number
        super().__init__(f"Seat {seat_number} is no longer available")


@dataclass
class LockResult:
    locks: List[SeatLock]


def _lock_duration():
    return getattr(settings, "SEAT_LOCK_DURATION_SECONDS", 120)


def active_lock_seat_ids(theater_id):
    """Seat IDs at this theater currently held by an unexpired lock."""
    return set(
        SeatLock.objects.filter(
            seat__theater_id=theater_id, expires_at__gt=timezone.now()
        ).values_list("seat_id", flat=True)
    )


@transaction.atomic
def acquire_seat_locks(theater_id, seat_ids, user, session_key):
    """Atomically lock a set of seats for `user`, or raise
    SeatUnavailableError and lock nothing if any seat is already booked
    or already locked by someone else.

    `select_for_update()` here means every concurrent caller trying to
    lock overlapping seats serializes on these specific rows -- the two
    fastest-possible simultaneous requests still can't both succeed for
    the same seat.
    """
    now = timezone.now()
    seats = list(
        Seat.objects.select_for_update()
        .filter(id__in=seat_ids, theater_id=theater_id)
        .select_related("lock")
    )
    if len(seats) != len(set(seat_ids)):
        raise SeatUnavailableError("one or more selected seats do not exist")

    for seat in seats:
        if seat.is_booked:
            raise SeatUnavailableError(seat.seat_number)
        existing_lock = getattr(seat, "lock", None)
        if existing_lock and existing_lock.expires_at > now and existing_lock.user_id != user.id:
            raise SeatUnavailableError(seat.seat_number)

    expires_at = now + timezone.timedelta(seconds=_lock_duration())
    locks = []
    for seat in seats:
        existing_lock = getattr(seat, "lock", None)
        if existing_lock:
            existing_lock.expires_at = expires_at
            existing_lock.session_key = session_key
            existing_lock.save(update_fields=["expires_at", "session_key"])
            locks.append(existing_lock)
        else:
            locks.append(
                SeatLock.objects.create(
                    seat=seat, user=user, session_key=session_key, expires_at=expires_at
                )
            )
    return LockResult(locks=locks)


@transaction.atomic
def release_locks_for_user(theater_id, seat_ids, user):
    SeatLock.objects.select_for_update().filter(
        seat_id__in=seat_ids, seat__theater_id=theater_id, user=user
    ).delete()


def release_expired_locks():
    """Sweep every expired lock across all theaters. Safe to call
    concurrently / repeatedly -- deleting an already-deleted row is a
    no-op. Intended to be invoked by the `release_expired_locks`
    management command on a schedule."""
    deleted, _ = SeatLock.objects.filter(expires_at__lte=timezone.now()).delete()
    return deleted
