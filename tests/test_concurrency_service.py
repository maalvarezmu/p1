"""Concurrency test at the service layer: 1000 coroutines race for the SAME
seat, exactly one wins. Autonomous — no running server, no seed, test DB only.

Each coroutine opens its own AsyncSession (a session cannot be shared across
concurrent coroutines), mirroring what one HTTP request would do in
production. This is what actually exercises the pessimistic SELECT ... FOR
UPDATE lock across independent connections.
"""

import asyncio
from collections import Counter

from sqlalchemy import func, select

from app.models import (
    Reservation,
    ReservationSeat,
    Seat,
    SeatStatus,
    SeatTier,
    User,
    UserRole,
)
from app.services.reservation import SeatsUnavailable, hold_seats

TOTAL_ATTEMPTS = 1000
MAX_IN_FLIGHT = 50  # cap simultaneous DB connections

async def test_thousand_service_calls_one_winner(session, open_showtime, sessionmaker):
    # One contested seat on the open showtime.
    seat = Seat(
        showtime_id=open_showtime.id,
        row_label="A",
        seat_number=1,
        status=SeatStatus.available,
        price_tier=SeatTier.standard,
        price=20,
    )
    # A pool of customers so winners aren't all the same user.
    users = [
        User(
            email=f"racer{i}@test.local",
            display_name=f"Racer {i}",
            role=UserRole.customer,
        )
        for i in range(MAX_IN_FLIGHT)
    ]
    session.add(seat)
    session.add_all(users)
    await session.commit()

    seat_id = seat.id
    showtime_id = open_showtime.id
    user_ids = [u.id for u in users]

    semaphore = asyncio.Semaphore(MAX_IN_FLIGHT)

    async def attempt(i: int) -> str:
        """One reservation attempt in its own session; return the outcome tag."""
        user_id = user_ids[i % len(user_ids)]
        async with semaphore:
            async with sessionmaker() as s:
                try:
                    await hold_seats(
                        s,
                        user_id=user_id,
                        showtime_id=showtime_id,
                        seat_ids=[seat_id],
                    )
                    return "won"
                except SeatsUnavailable:
                    return "lost"
                except Exception as exc:  # surface anything unexpected
                    return f"error:{type(exc).__name__}"

    results = await asyncio.gather(*(attempt(i) for i in range(TOTAL_ATTEMPTS)))
    counts = Counter(results)

    # 1. Exactly one winner, the rest cleanly lost, nothing unexpected.
    assert counts["won"] == 1, f"breakdown={dict(counts)}"
    assert counts["lost"] == TOTAL_ATTEMPTS - 1, f"breakdown={dict(counts)}"
    unexpected = {k: v for k, v in counts.items() if k not in ("won", "lost")}
    assert not unexpected, f"unexpected outcomes: {unexpected}"

    # 2. DB truth: the seat is held exactly once, by exactly one reservation.
    session.expire_all()
    fresh_seat = await session.get(Seat, seat_id)
    assert fresh_seat.status == SeatStatus.held
    assert fresh_seat.held_by_user_id is not None

    link_count = await session.scalar(
        select(func.count())
        .select_from(ReservationSeat)
        .where(ReservationSeat.seat_id == seat_id)
    )
    assert link_count == 1, f"oversold: {link_count} reservations hold this seat"

    # The holding reservation belongs to the winning user.
    link = await session.scalar(
        select(ReservationSeat).where(ReservationSeat.seat_id == seat_id)
    )
    reservation = await session.get(Reservation, link.reservation_id)
    assert reservation.user_id == fresh_seat.held_by_user_id
