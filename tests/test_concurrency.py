"""Concurrency test: 1000 requests race for the SAME seat, exactly 1 wins.

Requires the full stack running:
  - docker compose up -d   (Postgres reachable on 127.0.0.1:5432)
  - uv run uvicorn app.main:app      (API reachable on 127.0.0.1:8000)

The test resets a target seat on an open showtime, fires the requests with a
bounded in-flight concurrency, then asserts both the HTTP outcome and DB state.
"""

import asyncio
from collections import Counter
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import delete, func, select

from app.core.database import AsyncSessionLocal
from app.models import (
    Reservation,
    ReservationSeat,
    Seat,
    SeatStatus,
    Showtime,
    User,
    UserRole,
)

BASE_URL = "http://127.0.0.1:8000"
TOTAL_REQUESTS = 1000
MAX_IN_FLIGHT = 50  # cap simultaneous connections


async def _pick_target_and_users() -> tuple[int, int, list[int]]:
    """Find an open showtime + one of its seats, reset it cleanly, and list customer ids."""
    now = datetime.now(UTC)
    async with AsyncSessionLocal() as session:
        showtime = await session.scalar(
            select(Showtime)
            .where(Showtime.sales_open_at <= now, Showtime.sales_close_at > now)
            .order_by(Showtime.id)
            .limit(1)
        )
        assert showtime is not None, "No open showtime; run the seed first."

        seat = await session.scalar(
            select(Seat)
            .where(Seat.showtime_id == showtime.id)
            .order_by(Seat.id)
            .limit(1)
        )
        assert seat is not None, "Showtime has no seats; run the seed first."

        # Remove prior links and any parent reservations referencing this seat
        reservation_ids = (
            await session.execute(
                select(ReservationSeat.reservation_id).where(
                    ReservationSeat.seat_id == seat.id
                )
            )
        ).scalars().all()

        await session.execute(
            delete(ReservationSeat).where(ReservationSeat.seat_id == seat.id)
        )
        if reservation_ids:
            await session.execute(
                delete(Reservation).where(Reservation.id.in_(reservation_ids))
            )

        seat.status = SeatStatus.available
        seat.held_by_user_id = None
        seat.held_until = None
        await session.commit()

        customer_ids = (
            await session.execute(
                select(User.id)
                .where(User.role == UserRole.customer)
                .order_by(User.id)
            )
        ).scalars().all()
        assert customer_ids, "No customer users; run the seed first."

        return showtime.id, seat.id, list(customer_ids)

@pytest.mark.e2e
async def test_thousand_requests_one_winner() -> None:
    showtime_id, seat_id, customer_ids = await _pick_target_and_users()

    semaphore = asyncio.Semaphore(MAX_IN_FLIGHT)
    limits = httpx.Limits(
        max_connections=MAX_IN_FLIGHT,
        max_keepalive_connections=MAX_IN_FLIGHT,
    )

    async def attempt(client: httpx.AsyncClient, i: int) -> int:
        """Fire one reservation attempt; return the HTTP status code."""
        user_id = customer_ids[i % len(customer_ids)]
        async with semaphore:
            resp = await client.post(
                f"/api/showtimes/{showtime_id}/reservations",
                headers={"X-User-Id": str(user_id)},
                json={"seat_ids": [seat_id]},
            )
        return resp.status_code

    async with httpx.AsyncClient(
        base_url=BASE_URL,
        timeout=30.0,
        limits=limits,
    ) as client:
        results = await asyncio.gather(
            *(attempt(client, i) for i in range(TOTAL_REQUESTS))
        )

    counts = Counter(results)
    winners = counts[200] + counts[201]
    losers = counts[409]
    others = {k: v for k, v in counts.items() if k not in (200, 201, 409)}

    # 1. Exactly one winner, remaining 409s, no unexpected statuses
    assert winners == 1, f"expected 1 winner, got breakdown={dict(counts)}"
    assert losers == TOTAL_REQUESTS - 1, f"unexpected breakdown={dict(counts)}"
    assert not others, f"unexpected status codes: {others}"

    # 2. DB truth: seat is held once, linked to a matching Reservation
    async with AsyncSessionLocal() as session:
        seat = await session.get(Seat, seat_id)
        assert seat is not None
        assert seat.status == SeatStatus.held
        assert seat.held_by_user_id is not None

        links = (
            await session.execute(
                select(ReservationSeat).where(ReservationSeat.seat_id == seat_id)
            )
        ).scalars().all()
        assert len(links) == 1, f"oversold: {len(links)} reservations hold this seat"

        reservation = await session.get(Reservation, links[0].reservation_id)
        assert reservation is not None, "orphaned ReservationSeat link"
        assert reservation.user_id == seat.held_by_user_id

        link_count = await session.scalar(
            select(func.count())
            .select_from(ReservationSeat)
            .where(ReservationSeat.seat_id == seat_id)
        )
        assert link_count == 1
