from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Numeric, func
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base

from typing import TYPE_CHECKING

from sqlalchemy.orm import relationship

if TYPE_CHECKING:
    from app.models.auditorium import Auditorium
    from app.models.movie import Movie


class Showtime(Base):
    __tablename__ = "showtimes"

    id: Mapped[int] = mapped_column(primary_key=True)
    movie_id: Mapped[int] = mapped_column(
        ForeignKey("movies.id", ondelete="RESTRICT"), nullable=False
    )
    auditorium_id: Mapped[int] = mapped_column(
        ForeignKey("auditoriums.id", ondelete="RESTRICT"), nullable=False
    )
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sales_open_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sales_close_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    price_premium: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    price_standard: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    price_economy: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    # relationships
    movie: Mapped["Movie"] = relationship()
    auditorium: Mapped["Auditorium"] = relationship()