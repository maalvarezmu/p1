from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.core.security import get_current_user
from app.models import User
from app.schemas.reservation import ReservationRead, ReservedSeat
from app.schemas.reservation import ReservationCreate
from app.services.reservation import (
    SeatsUnavailable,
    ShowtimeNotSellable,
    hold_seats,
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
        raise HTTPException(status_code=403, detail=str(exc))
    except SeatsUnavailable as exc:
        await session.rollback()
        # 409 Conflict + the offending seat ids so the UI can redirect/highlight
        raise HTTPException(
            status_code=409,
            detail={"message": "Some seats are no longer available",
                    "unavailable_seat_ids": exc.seat_ids},
        )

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
