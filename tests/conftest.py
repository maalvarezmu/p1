"""Shared pytest fixtures: a real Postgres test database."""

from datetime import UTC, datetime, timedelta

import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings
from app.models import (
    Auditorium,
    Base,
    Movie,
    Seat,
    SeatStatus,
    SeatTier,
    Showtime,
    User,
    UserRole,
)

TEST_DATABASE_URL = settings.test_database_url

# Tables we wipe between tests, child-first; CASCADE also covers the rest.
_MUTABLE_TABLES = [
    "orders",
    "reservation_seats",
    "reservations",
    "seats",
    "showtimes",
    "auditoriums",
    "movies",
    "users",
]

# Build the schema exactly once per test process, not per test.
_schema_ready = False

# Redis database 15 is reserved for tests; never the app's default db 0.
def _test_redis_url() -> str:
    base = settings.redis_url  # e.g. redis://localhost:6379/0
    head, _, _ = base.rpartition("/")
    return f"{head}/15"

@pytest_asyncio.fixture
async def redis(monkeypatch):
    """A Redis client on db 15, flushed before the test, patched into the
    idempotency module so the code under test talks to this instance."""
    import app.core.idempotency as idempotency_module

    client = Redis.from_url(_test_redis_url(), decode_responses=True)
    await client.flushdb()
    monkeypatch.setattr(idempotency_module, "redis_client", client)
    yield client
    await client.flushdb()
    await client.aclose()

@pytest_asyncio.fixture
async def engine():
    """A function-scoped engine. The schema is (re)built once per process."""
    global _schema_ready
    engine = create_async_engine(TEST_DATABASE_URL, pool_pre_ping=True)
    if not _schema_ready:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
            await conn.run_sync(Base.metadata.create_all)
        _schema_ready = True
    yield engine
    await engine.dispose()

@pytest_asyncio.fixture
async def sessionmaker(engine):
    """Session factory bound to the test engine."""
    return async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)

@pytest_asyncio.fixture(autouse=True)
async def clean_tables(engine):
    """Truncate mutable tables before each test so tests never leak state."""
    async with engine.begin() as conn:
        await conn.execute(
            text(f"TRUNCATE {', '.join(_MUTABLE_TABLES)} RESTART IDENTITY CASCADE")
        )
    yield

@pytest_asyncio.fixture
async def session(sessionmaker) -> AsyncSession:
    """A plain session for setup and assertions inside a test."""
    async with sessionmaker() as s:
        yield s

# ---- data builders -------------------------------------------------------

@pytest_asyncio.fixture
async def customer(session) -> User:
    """A single customer to act as the buyer."""
    user = User(
        email="buyer@test.local",
        display_name="Test Buyer",
        role=UserRole.customer,
    )
    session.add(user)
    await session.commit()
    return user

@pytest_asyncio.fixture
async def customers(session) -> list[User]:
    """A pool of customers for the concurrency test."""
    users = [
        User(
            email=f"buyer{i}@test.local",
            display_name=f"Buyer {i}",
            role=UserRole.customer,
        )
        for i in range(20)
    ]
    session.add_all(users)
    await session.commit()
    return users

@pytest_asyncio.fixture
async def open_showtime(session) -> Showtime:
    """A showtime whose sales window is open right now."""
    movie = Movie(
        tmdb_id=1,
        title="Test Movie",
        overview="For tests.",
        runtime_minutes=120,
    )
    auditorium = Auditorium(name="Test Hall", rows=1, columns=5)
    session.add_all([movie, auditorium])
    await session.flush()

    now = datetime.now(UTC)
    showtime = Showtime(
        movie_id=movie.id,
        auditorium_id=auditorium.id,
        starts_at=now + timedelta(hours=1),
        sales_open_at=now - timedelta(hours=1),
        sales_close_at=now + timedelta(hours=1),
        price_premium=30,
        price_standard=20,
        price_economy=10,
    )
    session.add(showtime)
    await session.commit()
    return showtime

@pytest_asyncio.fixture
async def one_seat(session, open_showtime) -> Seat:
    """A single available seat on the open showtime."""
    seat = Seat(
        showtime_id=open_showtime.id,
        row_label="A",
        seat_number=1,
        status=SeatStatus.available,
        price_tier=SeatTier.standard,
        price=20,
    )
    session.add(seat)
    await session.commit()
    return seat
