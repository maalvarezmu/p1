from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.models import Movie, Showtime
from app.schemas.movie import MovieRead
from app.schemas.showtime import ShowtimeRead

router = APIRouter(prefix="/movies", tags=["movies"])

@router.get("", response_model=list[MovieRead])
async def list_movies(session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Movie).order_by(Movie.title))
    return result.scalars().all()

@router.get("/{movie_id}", response_model=MovieRead)
async def get_movie(movie_id: int, session: AsyncSession = Depends(get_session)):
    movie = await session.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="Movie not found")
    return movie

@router.get("/{movie_id}/showtimes", response_model=list[ShowtimeRead])
async def list_movie_showtimes(
    movie_id: int, session: AsyncSession = Depends(get_session)
):
    movie = await session.get(Movie, movie_id)
    if movie is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    result = await session.execute(
        select(Showtime)
        .where(Showtime.movie_id == movie_id)
        .order_by(Showtime.starts_at)
    )
    return result.scalars().all()
