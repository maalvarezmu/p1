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
    Showtime,
)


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
SHOWTIME_DAYS = 3  # generate showtimes for the next N days
SHOWTIME_HOURS = [14, 17, 20, 22]  

# base price per tier in COP; a small random delta is added per showtime
BASE_PRICE_ECONOMY = 25000
BASE_PRICE_STANDARD = 35000
BASE_PRICE_PREMIUM = 50000
PRICE_JITTER = 5000  # +/- random variation applied to each tier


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
    """Generate random showtimes for the next few days."""
    async with AsyncSessionLocal() as session:
        movies = (await session.execute(select(Movie))).scalars().all()
        auditoriums = (await session.execute(select(Auditorium))).scalars().all()

        if not movies or not auditoriums:
            raise RuntimeError("Seed movies and auditoriums before showtimes.")

        # skip if showtimes already exist 
        existing_count = await session.scalar(
            select(Showtime).with_only_columns(Showtime.id).limit(1)
        )
        if existing_count is not None:
            print("Showtimes seeded: 0 inserted, already present.")
            return

        now = datetime.now(timezone.utc)
        today = now.replace(hour=0, minute=0, second=0, microsecond=0)

        created = 0
        all_slots: list[datetime] = []
        for day in range(SHOWTIME_DAYS):
            for hour in SHOWTIME_HOURS:
                all_slots.append(today + timedelta(days=day, hours=hour))

        for starts_at in all_slots:
            movie = random.choice(movies)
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
                sales_open_at=starts_at - timedelta(days=5), 
                sales_close_at=starts_at + timedelta(minutes=10),
                price_economy=price_economy,
                price_standard=price_standard,
                price_premium=price_premium,
            )
            session.add(showtime)
            created += 1

        # force a couple of showtimes to be already closed, to demo the
        # "sales window" logic (sales_close_at in the past)
        closed_slots = [
            today - timedelta(days=1) + timedelta(hours=20),
            today - timedelta(days=2) + timedelta(hours=17),
        ]

        for starts_at in closed_slots:
            movie = random.choice(movies)
            auditorium = random.choice(auditoriums)
            prices = sorted(
                [
                    _jittered_price(BASE_PRICE_ECONOMY),
                    _jittered_price(BASE_PRICE_STANDARD),
                    _jittered_price(BASE_PRICE_PREMIUM),
                ]
            )
            price_economy, price_standard, price_premium = prices
            session.add(
                Showtime(
                    movie_id=movie.id,
                    auditorium_id=auditorium.id,
                    starts_at=starts_at,
                    sales_open_at=starts_at - timedelta(days=5),
                    sales_close_at=starts_at + timedelta(minutes=10),
                    price_economy=price_economy,
                    price_standard=price_standard,
                    price_premium=price_premium,
                )
            )
            created += 1

        await session.commit()

    print(f"Showtimes seeded: {created} inserted.")


async def main() -> None:
    await seed_movies()
    await seed_auditoriums()
    await seed_showtimes()

if __name__ == "__main__":
    asyncio.run(main())
