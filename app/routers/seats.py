from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.models import Seat, Showtime
from app.schemas.seat import SeatRead

router = APIRouter(prefix="/showtimes", tags=["showtimes"])

@router.get("/{showtime_id}/seats", response_model=list[SeatRead])
async def list_showtime_seats(
    showtime_id: int, session: AsyncSession = Depends(get_session)
):
    showtime = await session.get(Showtime, showtime_id)
    if showtime is None:
        raise HTTPException(status_code=404, detail="Showtime not found")

    result = await session.execute(
        select(Seat)
        .where(Seat.showtime_id == showtime_id)
        .order_by(Seat.row_label, Seat.seat_number)
    )
    return result.scalars().all()
