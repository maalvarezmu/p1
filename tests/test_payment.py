"""Tests for the payment state machine: confirm and cancel.

Valid transitions:
  held -> confirmed  (seats sold, Order created)
  held -> cancelled  (seats released)

Invalid transitions must be rejected: double confirm, acting on someone
else's reservation, confirming an expired hold, cancelling twice.

The starting state is built by calling hold_seats (the real happy path),
so these tests also exercise holding. Only the "confirm expired" case
forces expires_at into the past by hand.
"""

from datetime import UTC, datetime, timedelta

import pytest

from app.models import (
    ReservationStatus,
    Seat,
    SeatStatus,
    SeatTier,
    User,
    UserRole,
)
from app.services.reservation import (
    NotReservationOwner,
    ReservationNotActionable,
    cancel_reservation,
    confirm_reservation,
    hold_seats,
)


async def _make_seats(session, *, showtime_id: int, count: int) -> list[Seat]:
    """Create `count` available standard seats on a showtime."""
    seats = [
        Seat(
            showtime_id=showtime_id,
            row_label="A",
            seat_number=n + 1,
            status=SeatStatus.available,
            price_tier=SeatTier.standard,
            price=20,
        )
        for n in range(count)
    ]
    session.add_all(seats)
    await session.commit()
    return seats

async def _other_customer(session) -> User:
    user = User(
        email="other@test.local",
        display_name="Other Buyer",
        role=UserRole.customer,
    )
    session.add(user)
    await session.commit()
    return user

# ---- confirm: happy path -------------------------------------------------

async def test_confirm_sells_seats_and_creates_order(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=2)
    seat_ids = [s.id for s in seats]  # capture ids while objects are live
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=seat_ids,
    )

    order, confirmed = await confirm_reservation(
        session, user_id=customer.id, reservation_id=reservation.id
    )

    assert confirmed.status == ReservationStatus.confirmed
    assert order.reservation_id == reservation.id
    assert order.user_id == customer.id

    session.expire_all()
    for seat_id in seat_ids:
        fresh = await session.get(Seat, seat_id)
        assert fresh.status == SeatStatus.sold
        assert fresh.held_until is None

# ---- confirm: rejections -------------------------------------------------

async def test_confirm_twice_is_rejected(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=1)
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=[seats[0].id],
    )
    await confirm_reservation(
        session, user_id=customer.id, reservation_id=reservation.id
    )

    with pytest.raises(ReservationNotActionable):
        await confirm_reservation(
            session, user_id=customer.id, reservation_id=reservation.id
        )

async def test_confirm_by_non_owner_is_rejected(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=1)
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=[seats[0].id],
    )
    intruder = await _other_customer(session)

    with pytest.raises(NotReservationOwner):
        await confirm_reservation(
            session, user_id=intruder.id, reservation_id=reservation.id
        )

async def test_confirm_expired_hold_is_rejected(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=1)
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=[seats[0].id],
    )

    # Force the hold to look expired, without running the sweeper.
    reservation.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    await session.commit()

    with pytest.raises(ReservationNotActionable):
        await confirm_reservation(
            session, user_id=customer.id, reservation_id=reservation.id
        )

# ---- cancel: happy path --------------------------------------------------

async def test_cancel_releases_seats(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=2)
    seat_ids = [s.id for s in seats]  # capture BEFORE any commit expires them
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=seat_ids,
    )

    cancelled, released = await cancel_reservation(
        session, user_id=customer.id, reservation_id=reservation.id
    )

    assert cancelled.status == ReservationStatus.cancelled
    assert sorted(released) == sorted(seat_ids)

    session.expire_all()
    for seat_id in seat_ids:
        fresh = await session.get(Seat, seat_id)
        assert fresh.status == SeatStatus.available
        assert fresh.held_by_user_id is None
        assert fresh.held_until is None


# ---- cancel: rejections --------------------------------------------------

async def test_cancel_twice_is_rejected(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=1)
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=[seats[0].id],
    )
    await cancel_reservation(
        session, user_id=customer.id, reservation_id=reservation.id
    )

    with pytest.raises(ReservationNotActionable):
        await cancel_reservation(
            session, user_id=customer.id, reservation_id=reservation.id
        )

async def test_cancel_by_non_owner_is_rejected(session, open_showtime, customer):
    seats = await _make_seats(session, showtime_id=open_showtime.id, count=1)
    reservation, _ = await hold_seats(
        session,
        user_id=customer.id,
        showtime_id=open_showtime.id,
        seat_ids=[seats[0].id],
    )
    intruder = await _other_customer(session)

    with pytest.raises(NotReservationOwner):
        await cancel_reservation(
            session, user_id=intruder.id, reservation_id=reservation.id
        )
