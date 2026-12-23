"""Seed script: populate the database with demo data.

Run with: uv run python -m scripts.seed
"""

import asyncio
import random
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import (
    Auditorium,
    CreditType,
    Genre,
    Movie,
    MovieCredit,
    MovieGenre,
    Person,
    Seat,
    Showtime,
    User,
)

from app.models.user import UserRole
from app.services.seating import assign_seats


TMDB_BASE_URL = "https://api.themoviedb.org/3"

# how many popular movies to pull (first page returns 20)
MOVIES_TO_SEED = 12
CAST_LIMIT = 10  # keep the top-billed cast members per movie

# fixed auditoriums: (name, rows, columns)
AUDITORIUMS = [
    ("Small", 6, 10),
    ("Standard", 8, 12),
    ("IMAX", 9, 29),
]

# showtime generation
SHOWTIME_DAYS = 7  # generate showtimes for the next N days
SHOWTIME_HOURS = [8, 10, 14, 17, 20, 22]  

# base price per tier in COP; a small random delta is added per showtime
BASE_PRICE_ECONOMY = 25000
BASE_PRICE_STANDARD = 35000
BASE_PRICE_PREMIUM = 50000
PRICE_JITTER = 5000  # +/- random variation applied to each tier

# how many showtimes each movie gets per day
SHOWTIMES_PER_MOVIE_PER_DAY = 3

DEMO_USERS = [
    ("admin@cinedemo.test", "Demo Admin", UserRole.admin),
    ("customer1@cinedemo.test", "Customer One", UserRole.customer),
    ("customer2@cinedemo.test", "Customer Two", UserRole.customer),
    ("customer3@cinedemo.test", "Customer Three", UserRole.customer),
    ("customer4@cinedemo.test", "Customer Four", UserRole.customer),
    ("customer5@cinedemo.test", "Customer Five", UserRole.customer),
]

async def fetch_popular_movies(client: httpx.AsyncClient) -> list[dict]:
    """Fetch one page of popular movies from TMDB."""
    response = await client.get("/movie/popular", params={"page": 1})
    response.raise_for_status()
    return response.json()["results"][:MOVIES_TO_SEED]


async def fetch_movie_detail(client: httpx.AsyncClient, tmdb_id: int) -> dict:
    """Fetch full detail for a movie (genres, runtime, ...)."""
    response = await client.get(f"/movie/{tmdb_id}")
    response.raise_for_status()
    return response.json()


async def fetch_movie_credits(client: httpx.AsyncClient, tmdb_id: int) -> dict:
    """Fetch cast and crew for a movie."""
    response = await client.get(f"/movie/{tmdb_id}/credits")
    response.raise_for_status()
    return response.json()


async def _get_or_create_genre(session, tmdb_id: int, name: str) -> Genre:
    """Return the genre for this tmdb_id, creating it if needed."""
    genre = await session.scalar(select(Genre).where(Genre.tmdb_id == tmdb_id))
    if genre is None:
        genre = Genre(tmdb_id=tmdb_id, name=name)
        session.add(genre)
        await session.flush()  
    return genre


async def _get_or_create_person(session, tmdb_id: int, name: str) -> Person:
    """Return the person for this tmdb_id, creating it if needed."""
    person = await session.scalar(select(Person).where(Person.tmdb_id == tmdb_id))
    if person is None:
        person = Person(tmdb_id=tmdb_id, name=name)
        session.add(person)
        await session.flush()
    return person


async def seed_movies() -> None:
    """Upsert popular movies with their genres, director and cast from TMDB."""
    if not settings.tmdb_access_token:
        raise RuntimeError("TMDB_ACCESS_TOKEN is not set in your .env")

    headers = {
        "Authorization": f"Bearer {settings.tmdb_access_token}",
        "accept": "application/json",
    }

    async with httpx.AsyncClient(
        base_url=TMDB_BASE_URL, headers=headers, timeout=20.0
    ) as client:
        popular = await fetch_popular_movies(client)

        async with AsyncSessionLocal() as session:
            inserted, skipped = 0, 0

            for item in popular:
                tmdb_id = item["id"]

                existing = await session.scalar(
                    select(Movie).where(Movie.tmdb_id == tmdb_id)
                )
                if existing is not None:
                    skipped += 1
                    continue

                detail = await fetch_movie_detail(client, tmdb_id)
                credits = await fetch_movie_credits(client, tmdb_id)

                movie = Movie(
                    tmdb_id=tmdb_id,
                    title=detail["title"],
                    overview=detail.get("overview"),
                    poster_path=detail.get("poster_path"),
                    runtime_minutes=detail.get("runtime"), 
                )
                session.add(movie)
                await session.flush()  # get movie.id for the link rows

                # genres
                for g in detail.get("genres", []):
                    genre = await _get_or_create_genre(session, g["id"], g["name"])
                    session.add(MovieGenre(movie_id=movie.id, genre_id=genre.id))

                # director
                for member in credits.get("crew", []):
                    if member.get("job") == "Director":
                        person = await _get_or_create_person(
                            session, member["id"], member["name"]
                        )
                        session.add(
                            MovieCredit(
                                movie_id=movie.id,
                                person_id=person.id,
                                credit_type=CreditType.director,
                                billing_order=None,
                            )
                        )

                # top-billed cast
                cast = sorted(
                    credits.get("cast", []), key=lambda c: c.get("order", 9999)
                )[:CAST_LIMIT]
                for member in cast:
                    person = await _get_or_create_person(
                        session, member["id"], member["name"]
                    )
                    session.add(
                        MovieCredit(
                            movie_id=movie.id,
                            person_id=person.id,
                            credit_type=CreditType.cast,
                            billing_order=member.get("order"),
                        )
                    )

                inserted += 1

            await session.commit()

    print(f"Movies seeded: {inserted} inserted, {skipped} already existed.")


async def seed_users() -> None:
    """Upsert the fixed set of demo users (simulated auth via X-User-Id)."""
    async with AsyncSessionLocal() as session:
        inserted, skipped = 0, 0
        for email, display_name, role in DEMO_USERS:
            existing = await session.scalar(select(User).where(User.email == email))
            if existing is not None:
                skipped += 1
                continue

            session.add(User(email=email, display_name=display_name, role=role))
            inserted += 1

        await session.commit()

    print(f"Users seeded: {inserted} inserted, {skipped} already existed.")



async def seed_auditoriums() -> None:
    """Upsert the fixed set of auditoriums."""
    async with AsyncSessionLocal() as session:
        inserted, skipped = 0, 0
        for name, rows, columns in AUDITORIUMS:
            existing = await session.scalar(
                select(Auditorium).where(Auditorium.name == name)
            )
            if existing is not None:
                skipped += 1
                continue

            session.add(Auditorium(name=name, rows=rows, columns=columns))
            inserted += 1

        await session.commit()

    print(f"Auditoriums seeded: {inserted} inserted, {skipped} already existed.")


def _jittered_price(base: int) -> Decimal:
    """Return base +/- a random jitter, rounded to the nearest 500 COP."""
    delta = random.randint(-PRICE_JITTER, PRICE_JITTER)
    value = base + delta
    value = round(value / 500) * 500
    return Decimal(value)


async def seed_showtimes() -> None:
    """Generate showtimes so every movie has a few per day.

    Depends on movies and auditoriums already being seeded.
    """
    async with AsyncSessionLocal() as session:
        movies = (await session.execute(select(Movie))).scalars().all()
        auditoriums = (await session.execute(select(Auditorium))).scalars().all()

        if not movies or not auditoriums:
            raise RuntimeError("Seed movies and auditoriums before showtimes.")

        existing = await session.scalar(select(Showtime).limit(1))
        if existing is not None:
            print("Showtimes seeded: 0 inserted, already present.")
            return

        now = datetime.now(timezone.utc)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        created = 0
        for day in range(SHOWTIME_DAYS):
            for movie in movies:
                # pick a few distinct time slots for this movie on this day
                slots = random.sample(
                    SHOWTIME_HOURS,
                    k=min(SHOWTIMES_PER_MOVIE_PER_DAY, len(SHOWTIME_HOURS)),
                )
                for hour in sorted(slots):
                    starts_at = today + timedelta(days=day, hours=hour)
                    auditorium = random.choice(auditoriums)

                    prices = sorted(
                        [
                            _jittered_price(BASE_PRICE_ECONOMY),
                            _jittered_price(BASE_PRICE_STANDARD),
                            _jittered_price(BASE_PRICE_PREMIUM),
                        ]
                    )
                    price_economy, price_standard, price_premium = prices

                    showtime = Showtime(
                        movie_id=movie.id,
                        auditorium_id=auditorium.id,
                        starts_at=starts_at,
                        sales_open_at=starts_at - timedelta(days=10),
                        sales_close_at=starts_at,
                        price_economy=price_economy,
                        price_standard=price_standard,
                        price_premium=price_premium,
                    )
                    session.add(showtime)
                    await session.flush()

                    _create_seats_for_showtime(
                        session,
                        showtime,
                        auditorium,
                        price_premium,
                        price_standard,
                        price_economy,
                    )
                    created += 1

        # keep one closed showtime to demo the sales-window logic
        closed_movie = random.choice(movies)
        closed_auditorium = random.choice(auditoriums)
        closed_start = today - timedelta(days=1) + timedelta(hours=20)
        prices = sorted(
            [
                _jittered_price(BASE_PRICE_ECONOMY),
                _jittered_price(BASE_PRICE_STANDARD),
                _jittered_price(BASE_PRICE_PREMIUM),
            ]
        )
        pe, ps, pp = prices
        closed = Showtime(
            movie_id=closed_movie.id,
            auditorium_id=closed_auditorium.id,
            starts_at=closed_start,
            sales_open_at=closed_start - timedelta(days=10),
            sales_close_at=closed_start,
            price_economy=pe,
            price_standard=ps,
            price_premium=pp,
        )
        session.add(closed)
        await session.flush()
        _create_seats_for_showtime(session, closed, closed_auditorium, pp, ps, pe)
        created += 1

        await session.commit()

    print(f"Showtimes seeded: {created} inserted.")


# map each tier to the matching showtime price
def _price_for_tier(tier, price_premium, price_standard, price_economy):
    from app.models import SeatTier

    return {
        SeatTier.premium: price_premium,
        SeatTier.standard: price_standard,
        SeatTier.economy: price_economy,
    }[tier]


def _create_seats_for_showtime(
    session, showtime, auditorium, price_premium, price_standard, price_economy
) -> None:
    """Generate the seat grid for a showtime using the seating algorithm."""
    positions = assign_seats(auditorium.rows, auditorium.columns)
    for pos in positions:
        session.add(
            Seat(
                showtime_id=showtime.id,
                row_label=pos.row_label,
                seat_number=pos.seat_number,
                status="available",
                price_tier=pos.tier,
                price=_price_for_tier(
                    pos.tier, price_premium, price_standard, price_economy
                ),
            )
        )


async def main() -> None:
    await seed_users()
    await seed_movies()
    await seed_auditoriums()
    await seed_showtimes()

if __name__ == "__main__":
    asyncio.run(main())
