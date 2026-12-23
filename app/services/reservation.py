"""Reservation service: the concurrency-safe core of the project.

Strategy: pessimistic locking with SELECT ... FOR UPDATE, all-or-nothing.
All requested seats are locked in a stable id order (deadlock avoidance),
the whole set is validated, and only then are they held together.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from typing import Any, cast
from sqlalchemy.engine import CursorResult

from sqlalchemy import select, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Reservation,
    ReservationSeat,
    ReservationStatus,
    Seat,
    SeatStatus,
    Showtime,
)

# How long a hold lasts before it can be reclaimed
HOLD_DURATION = timedelta(minutes=10)


class SeatsUnavailable(Exception):
    """Raised when one or more requested seats cannot be held.

    `seat_ids` lists the offending seats so the UI can highlight them.
    """

    def __init__(self, seat_ids: list[int]):
        self.seat_ids = seat_ids
        super().__init__(f"Seats unavailable: {seat_ids}")


class ShowtimeNotSellable(Exception):
    """Raised when the showtime is missing or its sales window is closed."""


async def hold_seats(
    session: AsyncSession,
    *,
    user_id: int,
    showtime_id: int,
    seat_ids: list[int],
) -> tuple[Reservation, list[Seat]]:
    """Atomically hold a set of seats for one user, or fail without side effects."""
    requested_ids = list(dict.fromkeys(seat_ids))
    if not requested_ids:
        raise SeatsUnavailable([])

    now = datetime.now(timezone.utc)

    # 1. Showtime must exist and be inside its sales window
    showtime = await session.get(Showtime, showtime_id)
    if showtime is None:
        raise ShowtimeNotSellable("Showtime not found")
    if not (showtime.sales_open_at <= now < showtime.sales_close_at):
        raise ShowtimeNotSellable("Sales window is closed")

    # 2. Lock every requested seat in a stable order to avoid deadlocks
    seats = (
        await session.execute(
            select(Seat)
            .where(Seat.id.in_(requested_ids), Seat.showtime_id == showtime_id)
            .order_by(Seat.id)
            .with_for_update()
        )
    ).scalars().all()

    # 3. All-or-nothing validation (reclaiming expired holds)
    found_by_id = {s.id: s for s in seats}
    missing = [sid for sid in requested_ids if sid not in found_by_id]
    taken = [
        sid
        for sid in requested_ids
        if sid in found_by_id and found_by_id[sid].status != SeatStatus.available
    ]
    if missing or taken:
        raise SeatsUnavailable(sorted(set(missing + taken)))

    # 4. Hold them all together, freezing the total on the reservation
    expires_at = now + HOLD_DURATION
    ordered_seats = [found_by_id[sid] for sid in requested_ids]
    total = sum((seat.price for seat in ordered_seats), Decimal("0"))

    reservation = Reservation(
        user_id=user_id,
        showtime_id=showtime_id,
        status=ReservationStatus.held,
        expires_at=expires_at,
        total_amount=total,
    )
    session.add(reservation)
    await session.flush()   # assign reservation.id for bridge rows

    for seat in ordered_seats:
        seat.status = SeatStatus.held
        seat.held_by_user_id = user_id
        seat.held_until = expires_at
        session.add(ReservationSeat(reservation_id=reservation.id, seat_id=seat.id))

    await session.commit()   # releases row locks
    return reservation, ordered_seats



async def release_expired_holds(session: AsyncSession) -> int:
    """Return expired holds to the pool. Runs safely alongside hold_seats.

    Uses a conditional bulk UPDATE keyed on the database clock (func.now()):
    rows still held but past their deadline go back to 'available', and the
    matching reservations are marked 'expired'. Postgres locks each row only
    for the duration of its own update, so this cooperates with the
    SELECT ... FOR UPDATE used when holding seats.
    """

    # 1. recycle the seats whose hold has lapsed
    seat_result = cast(
        CursorResult[Any],
        await session.execute(
            update(Seat)
            .where(Seat.status == SeatStatus.held, Seat.held_until < func.now())
            .values(
                status=SeatStatus.available,
                held_by_user_id=None,
                held_until=None,
            )
        ),
    )


    # 2. mark the corresponding reservations as expired (audit trail)
    await session.execute(
        update(Reservation)
        .where(
            Reservation.status == ReservationStatus.held,
            Reservation.expires_at < func.now(),
        )
        .values(status=ReservationStatus.expired)
    )

    await session.commit()
    return seat_result.rowcount or 0  # how many seats were freed this pass

