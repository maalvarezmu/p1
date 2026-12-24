from datetime import datetime, timezone
from collections import defaultdict

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from app.core.database import AsyncSessionLocal
from app.services.reservation import release_expired_holds

from app.core.config import settings
from app.core.database import get_session
from app.models import (
    Auditorium, 
    Movie, 
    Showtime, 
    MovieCredit, 
    MovieGenre, 
    CreditType,
    Seat,
)
from app.routers import movies, seats, reservations

logger = logging.getLogger("hold_sweeper")
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(levelname)s:     %(name)s - %(message)s")
    )
    logger.addHandler(handler)
logger.propagate = False


# how often the background sweeper runs, in seconds
SWEEP_INTERVAL_SECONDS = 30

async def _sweep_expired_holds_loop() -> None:
    """Background loop: periodically release expired holds."""
    while True:
        try:
            async with AsyncSessionLocal() as session:
                freed = await release_expired_holds(session)
            if freed:
                logger.info("Released %d expired seat hold(s).", freed)
        except Exception:  # keep the loop alive even if one pass fails
            logger.exception("Hold sweeper pass failed.")
        await asyncio.sleep(SWEEP_INTERVAL_SECONDS)

@asynccontextmanager
async def lifespan(app: FastAPI):
    # start the sweeper when the app boots
    sweeper = asyncio.create_task(_sweep_expired_holds_loop())
    yield
    # cancel it cleanly on shutdown
    sweeper.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await sweeper


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

templates = Jinja2Templates(directory="app/templates")

app.include_router(movies.router, prefix="/api")
app.include_router(seats.router, prefix="/api")
app.include_router(reservations.router, prefix="/api")
app.include_router(reservations.reservations_router, prefix="/api")  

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

@app.get("/showtimes/{showtime_id}", response_class=HTMLResponse)
async def showtime_seats(
    showtime_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    showtime = await session.scalar(
        select(Showtime)
        .where(Showtime.id == showtime_id)
        .options(
            selectinload(Showtime.movie),
            selectinload(Showtime.auditorium),
        )
    )
    if showtime is None:
        raise HTTPException(status_code=404, detail="Showtime not found")

    result = await session.execute(
        select(Seat)
        .where(Seat.showtime_id == showtime_id)
        .order_by(Seat.row_label, Seat.seat_number)
    )
    seats = result.scalars().all()

    rows: dict[str, list] = defaultdict(list)
    for seat in seats:
        rows[seat.row_label].append(seat)
    seat_rows = [rows[label] for label in sorted(rows.keys())]

    # widest row, to render the column-number header
    max_cols = max((len(r) for r in seat_rows), default=0)

    return templates.TemplateResponse(
        request=request,
        name="seats.html",
        context={
            "showtime": showtime,
            "seat_rows": seat_rows,
            "max_cols": max_cols,
            "active_step": 2,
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
