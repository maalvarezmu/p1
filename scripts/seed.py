"""Seed script: populate the database with demo data.

Run with: uv run python -m scripts.seed
For now it only seeds movies from TMDB. More entities (auditoriums,
showtimes, seats) will be added in later packages.
"""

import asyncio
import random

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.core.database import AsyncSessionLocal
from app.models import Movie

TMDB_BASE_URL = "https://api.themoviedb.org/3"
# how many popular movies to pull (first page returns 20)
MOVIES_TO_SEED = 12

async def fetch_popular_movies() -> list[dict]:
    """Fetch one page of popular movies from TMDB."""
    headers = {
        "Authorization": f"Bearer {settings.tmdb_access_token}",
        "accept": "application/json",
    }
    async with httpx.AsyncClient(base_url=TMDB_BASE_URL, headers=headers) as client:
        response = await client.get("/movie/popular", params={"page": 1})
        response.raise_for_status()
        data = response.json()
    return data["results"][:MOVIES_TO_SEED]

async def seed_movies() -> None:
    """Upsert popular movies into the movies table."""
    if not settings.tmdb_access_token:
        raise RuntimeError("TMDB_ACCESS_TOKEN is not set in your .env")

    results = await fetch_popular_movies()

    async with AsyncSessionLocal() as session:
        inserted, skipped = 0, 0
        for item in results:
            tmdb_id = item["id"]

            # skip if we already have this movie 
            existing = await session.scalar(
                select(Movie).where(Movie.tmdb_id == tmdb_id)
            )
            if existing is not None:
                skipped += 1
                continue

            movie = Movie(
                tmdb_id=tmdb_id,
                title=item["title"],
                overview=item.get("overview"),
                poster_path=item.get("poster_path"),
                runtime_minutes=random.randint(90, 150),
            )
            session.add(movie)
            inserted += 1

        await session.commit()

    print(f"Movies seeded: {inserted} inserted, {skipped} already existed.")

async def main() -> None:
    await seed_movies()

if __name__ == "__main__":
    asyncio.run(main())
