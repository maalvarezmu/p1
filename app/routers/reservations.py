from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.idempotency import get_stored_response, store_response
from app.core.security import get_current_user
from app.models import User
from app.schemas.reservation import (
    CancelRead,
    OrderListRead,
    OrderSummary,
    ReservationCreate,
    ReservationRead,
    ReservationStatusRead,
    ReservedSeat,
)
from app.services.reservation import (
    NotReservationOwner,
    ReservationNotActionable,
    SeatsUnavailable,
    ShowtimeNotSellable,
    cancel_reservation,
    confirm_reservation,
    get_reservation_detail,
    hold_seats,
    list_user_orders,
)

router = APIRouter(prefix="/showtimes", tags=["reservations"])

@router.post("/{showtime_id}/reservations", response_model=ReservationRead)
async def create_reservation(
    showtime_id: int,
    payload: ReservationCreate,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        reservation, seats = await hold_seats(
            session=session,
            user_id=user.id,
            showtime_id=showtime_id,
            seat_ids=payload.seat_ids,
        )
    except ShowtimeNotSellable as exc:
        await session.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except SeatsUnavailable as exc:
        await session.rollback()
        # 409 Conflict + the offending seat ids so the UI can redirect/highlight
        raise HTTPException(
            status_code=409,
            detail={"message": "Some seats are no longer available",
                    "unavailable_seat_ids": exc.seat_ids},
        ) from exc

    return ReservationRead(
        id=reservation.id,
        status=reservation.status.value,
        expires_at=reservation.expires_at,
        seats=[
            ReservedSeat(
                id=seat.id,
                row_label=seat.row_label,
                seat_number=seat.seat_number,
                price=seat.price,
            )
            for seat in seats
        ],
        total_amount=reservation.total_amount,
    )

reservations_router = APIRouter(prefix="/reservations", tags=["reservations"])

@reservations_router.post("/{reservation_id}/confirm")
async def confirm(
    reservation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    # replay a stored response if this exact operation was already done
    if idempotency_key:
        stored = await get_stored_response("confirm", user.id, idempotency_key)
        if stored is not None:
            return JSONResponse(status_code=stored["status"], content=stored["body"])

    try:
        order, reservation = await confirm_reservation(
            session, user_id=user.id, reservation_id=reservation_id
        )
    except NotReservationOwner as exc:
        await session.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ReservationNotActionable as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    body = {
        "order_id": order.id,
        "reservation_id": reservation.id,
        "status": reservation.status.value,
        "total_amount": str(reservation.total_amount),  # Decimal -> str for JSON
    }

    # store only successful results, so a retry replays the success
    if idempotency_key:
        await store_response("confirm", user.id, idempotency_key, 200, body)

    return JSONResponse(status_code=200, content=body)


@reservations_router.post("/{reservation_id}/cancel", response_model=CancelRead)
async def cancel(
    reservation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    try:
        reservation, released = await cancel_reservation(
            session, user_id=user.id, reservation_id=reservation_id
        )
    except NotReservationOwner as exc:
        await session.rollback()
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ReservationNotActionable as exc:
        await session.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    return CancelRead(
        reservation_id=reservation.id,
        status=reservation.status.value,
        released_seat_ids=released,
    )

@reservations_router.get("/orders", response_model=OrderListRead)
async def list_orders(
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    """List the authenticated user's orders, newest first."""
    rows = await list_user_orders(session, user_id=user.id)
    return OrderListRead(
        orders=[
            OrderSummary(
                order_id=order.id,
                reservation_id=reservation.id,
                created_at=order.created_at,
                movie_title=showtime.movie.title,
                auditorium_name=showtime.auditorium.name,
                starts_at=showtime.starts_at,
                total_amount=reservation.total_amount,
                seats=[
                    ReservedSeat(
                        id=s.id,
                        row_label=s.row_label,
                        seat_number=s.seat_number,
                        price=s.price,
                    )
                    for s in seats
                ],
            )
            for order, reservation, showtime, seats in rows
        ]
    )


@reservations_router.get("/{reservation_id}", response_model=ReservationStatusRead)
async def get_reservation(
    reservation_id: int,
    user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_session),
):
    result = await get_reservation_detail(session, reservation_id=reservation_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Reservation not found")
    reservation, seats, order_id = result

    if reservation.user_id != user.id:
        raise HTTPException(status_code=403, detail="Not your reservation")

    return ReservationStatusRead(
        id=reservation.id,
        status=reservation.status.value,
        total_amount=reservation.total_amount,
        expires_at=reservation.expires_at,
        seats=[
            ReservedSeat(
                id=s.id, row_label=s.row_label, seat_number=s.seat_number, price=s.price
            )
            for s in seats
        ],
        order_id=order_id,
    )

