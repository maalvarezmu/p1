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
from sqlalchemy.orm import selectinload

from app.models import (
    Reservation,
    ReservationSeat,
    ReservationStatus,
    Seat,
    SeatStatus,
    Showtime,
    Order,
)

# How long a hold lasts before it can be reclaimed
HOLD_DURATION = timedelta(minutes=1)


class SeatsUnavailable(Exception):
    """Raised when one or more requested seats cannot be held.

    `seat_ids` lists the offending seats so the UI can highlight them.
    """

    def __init__(self, seat_ids: list[int]):
        self.seat_ids = seat_ids
        super().__init__(f"Seats unavailable: {seat_ids}")


class ShowtimeNotSellable(Exception):
    """Raised when the showtime is missing or its sales window is closed."""

class ReservationNotActionable(Exception):
    """Raised when a reservation can't be confirmed/cancelled (wrong state or expired)."""

class NotReservationOwner(Exception):
    """Raised when a user tries to act on a reservation that isn't theirs."""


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


async def confirm_reservation(
    session: AsyncSession,
    *,
    user_id: int,
    reservation_id: int,
) -> tuple[Order, Reservation]:
    """Confirm payment: held -> confirmed, seats -> sold, create the Order.

    Locks the reservation and its seats, revalidates under the lock (the
    sweeper may be expiring this same reservation concurrently), then commits.
    """

    # lock the reservation row first
    reservation = (
        await session.execute(
            select(Reservation).where(Reservation.id == reservation_id).with_for_update()
        )
    ).scalar_one_or_none()
    if reservation is None:
        raise ReservationNotActionable("Reservation not found")
    if reservation.user_id != user_id:
        raise NotReservationOwner("Not your reservation")
    if reservation.status != ReservationStatus.held:
        raise ReservationNotActionable(f"Reservation is {reservation.status.value}")
    # expired in time even if the sweeper hasn't run yet
    now = datetime.now(timezone.utc)
    if reservation.expires_at is not None and reservation.expires_at < now:
        raise ReservationNotActionable("Reservation has expired")

    # lock the seats tied to this reservation, in stable order
    seats = (
        await session.execute(
            select(Seat)
            .join(ReservationSeat, ReservationSeat.seat_id == Seat.id)
            .where(ReservationSeat.reservation_id == reservation_id)
            .order_by(Seat.id)
            .with_for_update()
        )
    ).scalars().all()

    # seats must still be held by this user (sweeper could have freed them)
    bad = [s.id for s in seats if s.status != SeatStatus.held or s.held_by_user_id != user_id]
    if bad:
        raise ReservationNotActionable("Some seats are no longer held")

    # all good: sell the seats and record the order
    reservation.status = ReservationStatus.confirmed
    for seat in seats:
        seat.status = SeatStatus.sold
        seat.held_until = None  # sold seats have no hold deadline

    order = Order(user_id=user_id, reservation_id=reservation_id)
    session.add(order)
    await session.flush()  # assign order.id

    await session.commit()
    return order, reservation

async def cancel_reservation(
    session: AsyncSession,
    *,
    user_id: int,
    reservation_id: int,
) -> tuple[Reservation, list[int]]:
    """Cancel a held reservation: held -> cancelled, release its seats."""
    reservation = (
        await session.execute(
            select(Reservation).where(Reservation.id == reservation_id).with_for_update()
        )
    ).scalar_one_or_none()
    if reservation is None:
        raise ReservationNotActionable("Reservation not found")
    if reservation.user_id != user_id:
        raise NotReservationOwner("Not your reservation")
    if reservation.status != ReservationStatus.held:
        raise ReservationNotActionable(f"Reservation is {reservation.status.value}")

    seats = (
        await session.execute(
            select(Seat)
            .join(ReservationSeat, ReservationSeat.seat_id == Seat.id)
            .where(ReservationSeat.reservation_id == reservation_id)
            .order_by(Seat.id)
            .with_for_update()
        )
    ).scalars().all()

    reservation.status = ReservationStatus.cancelled
    released = []
    for seat in seats:
        # only release seats still held (don't touch ones already sold/freed)
        if seat.status == SeatStatus.held:
            seat.status = SeatStatus.available
            seat.held_by_user_id = None
            seat.held_until = None
            released.append(seat.id)

    await session.commit()
    return reservation, released


async def get_reservation_detail(
    session: AsyncSession, *, reservation_id: int
) -> tuple[Reservation, list[Seat], int | None] | None:
    """Load a reservation with its seats and order id, or None if missing."""
    reservation = await session.get(Reservation, reservation_id)
    if reservation is None:
        return None


    seats = (
        await session.execute(
            select(Seat)
            .join(ReservationSeat, ReservationSeat.seat_id == Seat.id)
            .where(ReservationSeat.reservation_id == reservation_id)
            .order_by(Seat.id)
        )
    ).scalars().all()

    order = await session.scalar(
        select(Order).where(Order.reservation_id == reservation_id)
    )
    return reservation, [seat for seat in seats], (order.id if order else None)

async def list_user_orders(
    session: AsyncSession, *, user_id: int
) -> list[tuple[Order, Reservation, Showtime, list[Seat]]]:
    """Return a user's orders (newest first) with reservation, showtime and seats."""
    rows = (
        await session.execute(
            select(Order, Reservation, Showtime)
            .join(Reservation, Reservation.id == Order.reservation_id)
            .join(Showtime, Showtime.id == Reservation.showtime_id)
            .where(Order.user_id == user_id)
            .order_by(Order.created_at.desc())
            .options(
                selectinload(Showtime.movie),
                selectinload(Showtime.auditorium),
            )
        )
    ).all()

    reservation_ids = [reservation.id for _, reservation, _ in rows]

    seats_by_reservation: dict[int, list[Seat]] = {rid: [] for rid in reservation_ids}
    if reservation_ids:
        seat_rows = (
            await session.execute(
                select(ReservationSeat.reservation_id, Seat)
                .join(Seat, Seat.id == ReservationSeat.seat_id)
                .where(ReservationSeat.reservation_id.in_(reservation_ids))
                .order_by(Seat.row_label, Seat.seat_number)
            )
        ).all()
        for reservation_id, seat in seat_rows:
            seats_by_reservation[reservation_id].append(seat)

    return [
        (order, reservation, showtime, seats_by_reservation.get(reservation.id, []))
        for order, reservation, showtime in rows
    ]
