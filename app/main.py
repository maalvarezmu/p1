from datetime import datetime, timezone
from collections import defaultdict
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text, or_, exists, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager

from app.core.database import AsyncSessionLocal
from app.models.order import Order
from app.models.reservation import Reservation
from app.services.reservation import get_reservation_detail, release_expired_holds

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
    ReservationStatus,
    ReservationSeat,
    Genre,
    Person,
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

# Hardcoded demo user
DEMO_USER_ID = 2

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
async def home(
    request: Request,
    q: str | None = None,
    session: AsyncSession = Depends(get_session),
):
    stmt = select(Movie).order_by(Movie.title)

    # Optional search: match movies whose title, one of their genres, or one
    # of their credited people contains the query (case-insensitive).
    term = (q or "").strip()
    if term:
        pattern = f"%{term}%"

        genre_match = (
            select(MovieGenre.id)
            .join(Genre, Genre.id == MovieGenre.genre_id)
            .where(MovieGenre.movie_id == Movie.id, Genre.name.ilike(pattern))
        )
        person_match = (
            select(MovieCredit.id)
            .join(Person, Person.id == MovieCredit.person_id)
            .where(MovieCredit.movie_id == Movie.id, Person.name.ilike(pattern))
        )

        stmt = stmt.where(
            or_(
                Movie.title.ilike(pattern),
                exists(genre_match),
                exists(person_match),
            )
        )

    result = await session.execute(stmt)
    movies_list = result.scalars().all()
    return templates.TemplateResponse(
        request=request,
        name="movies.html",
        context={"movies": movies_list, "query": term},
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
    unavailable: str = "",
    cancelled: str = "",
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
            "unavailable_seats": unavailable,
            "cancelled": cancelled,
            "active_step": 2,
        },
    )


@app.get("/showtimes/{showtime_id}/summary", response_class=HTMLResponse)
async def showtime_summary(
    showtime_id: int,
    request: Request,
    seats: str = "",
    session: AsyncSession = Depends(get_session),
):
    # parse the comma-separated ids from the URL defensively
    seat_ids: list[int] = []
    for part in seats.split(","):
        part = part.strip()
        if part.isdigit():
            seat_ids.append(int(part))
    seat_ids = list(dict.fromkeys(seat_ids))  

    if not seat_ids:
        return RedirectResponse(url=f"/showtimes/{showtime_id}", status_code=303)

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

    # load the chosen seats, but only those that really belong to this showtime
    result = await session.execute(
        select(Seat)
        .where(Seat.id.in_(seat_ids), Seat.showtime_id == showtime_id)
        .order_by(Seat.row_label, Seat.seat_number)
    )
    found = {s.id: s for s in result.scalars().all()}

    # preserve the user's selection order; drop ids that don't belong here
    chosen = [found[sid] for sid in seat_ids if sid in found]
    if not chosen:
        return RedirectResponse(url=f"/showtimes/{showtime_id}", status_code=303)

    total = sum((s.price for s in chosen), Decimal("0"))

    return templates.TemplateResponse(
        request=request,
        name="summary.html",
        context={
            "showtime": showtime,
            "chosen_seats": chosen,
            "total": total,
            "seat_ids_csv": ",".join(str(s.id) for s in chosen),
            "active_step": 3,
        },
    )

@app.get("/reservations/{reservation_id}/payment", response_class=HTMLResponse)
async def reservation_payment(
    reservation_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    result = await get_reservation_detail(session, reservation_id=reservation_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    reservation, seats, order_id = result

    # robust against reloads: route by current state
    if reservation.status == ReservationStatus.confirmed:
        return RedirectResponse(url=f"/reservations/{reservation_id}/success", status_code=303)
    if reservation.status != ReservationStatus.held:
        # cancelled or expired -> nothing to pay, back to the map
        return RedirectResponse(url=f"/showtimes/{reservation.showtime_id}", status_code=303)

    showtime = await session.scalar(
        select(Showtime)
        .where(Showtime.id == reservation.showtime_id)
        .options(selectinload(Showtime.movie), selectinload(Showtime.auditorium))
    )

    return templates.TemplateResponse(
        request=request,
        name="payment.html",
        context={
            "showtime": showtime,
            "reservation": reservation,
            "chosen_seats": seats,
            "total": reservation.total_amount,
            "active_step": 3,
        },
    )

@app.get("/reservations/{reservation_id}/success", response_class=HTMLResponse)
async def reservation_success(
    reservation_id: int,
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    result = await get_reservation_detail(session, reservation_id=reservation_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    reservation, seats, order_id = result

    # only confirmed reservations have a success screen
    if reservation.status != ReservationStatus.confirmed:
        return RedirectResponse(url=f"/showtimes/{reservation.showtime_id}", status_code=303)

    showtime = await session.scalar(
        select(Showtime)
        .where(Showtime.id == reservation.showtime_id)
        .options(selectinload(Showtime.movie), selectinload(Showtime.auditorium))
    )

    return templates.TemplateResponse(
        request=request,
        name="success.html",
        context={
            "showtime": showtime,
            "reservation": reservation,
            "chosen_seats": seats,
            "total": reservation.total_amount,
            "order_id": order_id,
            "active_step": 3,
        },
    )

@app.get("/orders", response_class=HTMLResponse)
async def my_orders(
    request: Request,
    session: AsyncSession = Depends(get_session),
):
    #   1. orders joined to reservation + showtime + movie + auditorium
    rows = (
        await session.execute(
            select(Order, Reservation, Showtime, Movie, Auditorium)
            .join(Reservation, Reservation.id == Order.reservation_id)
            .join(Showtime, Showtime.id == Reservation.showtime_id)
            .join(Movie, Movie.id == Showtime.movie_id)
            .join(Auditorium, Auditorium.id == Showtime.auditorium_id)
            .where(Order.user_id == DEMO_USER_ID)
            .order_by(Order.created_at.desc())
        )
    ).all()

    reservation_ids = [reservation.id for _, reservation, _, _, _ in rows]

    #   2. every seat for those reservations in one shot
    seats_by_reservation: dict[int, list[Seat]] = {rid: [] for rid in reservation_ids}
    if reservation_ids:
        seat_rows = (
            await session.execute(
                select(ReservationSeat.reservation_id, Seat)
                .join(Seat, Seat.id == ReservationSeat.seat_id)
                .where(ReservationSeat.reservation_id.in_(reservation_ids))
                .order_by(Seat.row_label, Seat.seat_number)
            )
        ).all()
        for reservation_id, seat in seat_rows:
            seats_by_reservation[reservation_id].append(seat)

    order_views = [
        {
            "order_id": order.id,
            "created_at": order.created_at,
            "showtime": showtime,
            "movie": movie,
            "auditorium": auditorium,
            "seats": seats_by_reservation.get(reservation.id, []),
            "total": reservation.total_amount,
            "reservation_id": reservation.id,
        }
        for order, reservation, showtime, movie, auditorium in rows
    ]

    return templates.TemplateResponse(
        request=request,
        name="orders.html",
        context={"orders": order_views, "demo_user_id": DEMO_USER_ID},
    )

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/health/db")
async def health_check_db(session: AsyncSession = Depends(get_session)):
    result = await session.execute(text("SELECT 1"))
    value = result.scalar_one()
    return {"database": "ok", "result": value}
