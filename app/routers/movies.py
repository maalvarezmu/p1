from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.models import Movie
from app.schemas.movie import MovieRead

router = APIRouter(prefix="/movies", tags=["movies"])

@router.get("", response_model=list[MovieRead])
async def list_movies(session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Movie).order_by(Movie.title))
    movies = result.scalars().all()
    return movies
