import enum

from sqlalchemy import Enum, ForeignKey, Integer, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class CreditType(str, enum.Enum):
    director = "director"
    cast = "cast"

class MovieCredit(Base):
    __tablename__ = "movie_credits"
    __table_args__ = (
        UniqueConstraint(
            "movie_id", "person_id", "credit_type", name="uq_movie_credit"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    movie_id: Mapped[int] = mapped_column(
        ForeignKey("movies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    person_id: Mapped[int] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True
    )
    credit_type: Mapped[CreditType] = mapped_column(
        Enum(CreditType, name="credit_type"), nullable=False
    )
    billing_order: Mapped[int | None] = mapped_column(Integer, nullable=True)

    movie = relationship("Movie", back_populates="credits")
    person = relationship("Person")
