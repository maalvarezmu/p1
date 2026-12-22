from datetime import datetime, timezone
from collections import defaultdict

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_session
from app.models import Auditorium, Movie, Showtime, MovieCredit, MovieGenre, CreditType
from app.routers import movies


app = FastAPI(title=settings.app_name)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

templates = Jinja2Templates(directory="app/templates")

app.include_router(movies.router, prefix="/api")

@app.get("/", response_class=HTMLResponse)
async def home(request: Request, session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Movie).order_by(Movie.title))
    movies_list = result.scalars().all()
    return templates.TemplateResponse(
        request=request,
        name="movies.html",
        context={"movies": movies_list},
    )


@app.get("/movies/{movie_id}", response_class=HTMLResponse)
async def movie_detail(
    movie_id: int,
    request: Request,
    date: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    # load the movie with its genres and credits
    movie = await session.scalar(
        select(Movie)
        .where(Movie.id == movie_id)
        .options(
            selectinload(Movie.genres).selectinload(MovieGenre.genre),
            selectinload(Movie.credits).selectinload(MovieCredit.person),
        )
    )
    if movie is None:
        raise HTTPException(status_code=404, detail="Movie not found")

    director_names = [
        c.person.name for c in movie.credits if c.credit_type == CreditType.director
    ]
    cast = sorted(
        [c for c in movie.credits if c.credit_type == CreditType.cast],
        key=lambda c: c.billing_order if c.billing_order is not None else 9999,
    )
    cast_names = [c.person.name for c in cast]
    genre_names = [mg.genre.name for mg in movie.genres]

    # only sellable showtimes: sales window open right now
    now = datetime.now(timezone.utc)
    result = await session.execute(
        select(Showtime, Auditorium)
        .join(Auditorium, Auditorium.id == Showtime.auditorium_id)
        .where(
            Showtime.movie_id == movie_id,
            Showtime.sales_open_at <= now,
            Showtime.sales_close_at > now,
        )
        .order_by(Showtime.starts_at)
    )
    rows = result.all()

    # available dates (unique day of each showtime)
    dates_seen: dict[str, datetime] = {}
    for showtime, _ in rows:
        key = showtime.starts_at.strftime("%Y-%m-%d")
        dates_seen.setdefault(key, showtime.starts_at)
    available_dates = sorted(dates_seen.items())

    # selected date: query param if valid, else the first available day
    selected_date = date if date in dates_seen else (
        available_dates[0][0] if available_dates else None
    )

    # group the selected day's showtimes by auditorium
    grouped: dict[str, list] = defaultdict(list)
    for showtime, auditorium in rows:
        if showtime.starts_at.strftime("%Y-%m-%d") == selected_date:
            grouped[auditorium.name].append(showtime)

    return templates.TemplateResponse(
        request=request,
        name="movie_detail.html",
        context={
            "movie": movie,
            "director_names": director_names,
            "cast_names": cast_names,
            "genre_names": genre_names,
            "available_dates": available_dates,
            "selected_date": selected_date,
            "grouped_showtimes": dict(grouped),
            "active_step": 1,
        },
    )


@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/health/db")
async def health_check_db(session: AsyncSession = Depends(get_session)):
    result = await session.execute(text("SELECT 1"))
    value = result.scalar_one()
    return {"database": "ok", "result": value}
