import enum
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SeatStatus(str, enum.Enum):
    available = "available"
    held = "held"
    sold = "sold"

class SeatTier(str, enum.Enum):
    premium = "premium"
    standard = "standard"
    economy = "economy"

class Seat(Base):
    __tablename__ = "seats"
    __table_args__ = (
        # a seat position is unique within a showtime
        UniqueConstraint(
            "showtime_id", "row_label", "seat_number", name="uq_seat_position"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    showtime_id: Mapped[int] = mapped_column(
        ForeignKey("showtimes.id", ondelete="CASCADE"), nullable=False, index=True
    )
    row_label: Mapped[str] = mapped_column(String(2), nullable=False)
    seat_number: Mapped[int] = mapped_column(Integer, nullable=False)

    status: Mapped[SeatStatus] = mapped_column(
        Enum(SeatStatus, name="seat_status"),
        nullable=False,
        default=SeatStatus.available,
        server_default=SeatStatus.available.value,
    )

    price_tier: Mapped[SeatTier] = mapped_column(
        Enum(SeatTier, name="seat_tier"), nullable=False
    )
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    # hold tracking (null unless the seat is currently held)
    held_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    held_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
