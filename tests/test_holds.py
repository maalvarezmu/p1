"""Tests for the expired-hold sweeper (release_expired_holds).

The sweeper uses a conditional bulk UPDATE keyed on the database clock
(func.now()): seats still 'held' past their held_until go back to
'available', and their reservations are marked 'expired'. Rather than wait
out the real HOLD_DURATION, these tests fabricate the state directly: one
hold already in the past, one still in the future, and assert only the past
one is reclaimed.
"""

from datetime import UTC, datetime, timedelta

from app.models import (
    Reservation,
    ReservationSeat,
    ReservationStatus,
    Seat,
    SeatStatus,
    SeatTier,
)
from app.services.reservation import release_expired_holds


async def _make_held_seat(
    session,
    *,
    showtime_id: int,
    user_id: int,
    row_label: str,
    seat_number: int,
    held_until: datetime,
) -> tuple[Seat, Reservation]:
    """Create a seat already in the 'held' state with a given deadline,
    plus the reservation that holds it. Mirrors what hold_seats would leave
    behind, but with a deadline we control."""
    reservation = Reservation(
        user_id=user_id,
        showtime_id=showtime_id,
        status=ReservationStatus.held,
        expires_at=held_until,
        total_amount=20,
    )
    session.add(reservation)
    await session.flush()

    seat = Seat(
        showtime_id=showtime_id,
        row_label=row_label,
        seat_number=seat_number,
        status=SeatStatus.held,
        price_tier=SeatTier.standard,
        price=20,
        held_by_user_id=user_id,
        held_until=held_until,
    )
    session.add(seat)
    await session.flush()

    session.add(ReservationSeat(reservation_id=reservation.id, seat_id=seat.id))
    await session.commit()
    return seat, reservation

async def test_sweeper_releases_only_expired_holds(session, open_showtime, customer):
    now = datetime.now(UTC)

    expired_seat, expired_res = await _make_held_seat(
        session,
        showtime_id=open_showtime.id,
        user_id=customer.id,
        row_label="A",
        seat_number=1,
        held_until=now - timedelta(minutes=5),  # already past
    )
    live_seat, live_res = await _make_held_seat(
        session,
        showtime_id=open_showtime.id,
        user_id=customer.id,
        row_label="A",
        seat_number=2,
        held_until=now + timedelta(minutes=5),  # still valid
    )

    freed = await release_expired_holds(session)

    # Exactly one seat was reclaimed.
    assert freed == 1

    # Re-read fresh state from the database.
    expired_seat = await session.get(Seat, expired_seat.id)
    live_seat = await session.get(Seat, live_seat.id)
    expired_res = await session.get(Reservation, expired_res.id)
    live_res = await session.get(Reservation, live_res.id)

    # The expired hold went back to the pool, fully cleared.
    assert expired_seat.status == SeatStatus.available
    assert expired_seat.held_by_user_id is None
    assert expired_seat.held_until is None
    assert expired_res.status == ReservationStatus.expired

    # The live hold is untouched.
    assert live_seat.status == SeatStatus.held
    assert live_seat.held_by_user_id == customer.id
    assert live_res.status == ReservationStatus.held

async def test_sweeper_noop_when_nothing_expired(session, open_showtime, customer):
    now = datetime.now(UTC)
    await _make_held_seat(
        session,
        showtime_id=open_showtime.id,
        user_id=customer.id,
        row_label="B",
        seat_number=1,
        held_until=now + timedelta(minutes=10),
    )

    freed = await release_expired_holds(session)
    assert freed == 0
