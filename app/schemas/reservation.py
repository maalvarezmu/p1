from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ReservationCreate(BaseModel):
    """Payload to hold a set of seats within one showtime."""

    seat_ids: list[int] = Field(..., min_length=1)

    @field_validator("seat_ids")
    @classmethod
    def dedupe(cls, v: list[int]) -> list[int]:
        # drop duplicates while preserving order; [5, 5, 7] -> [5, 7]
        return list(dict.fromkeys(v))

class ReservedSeat(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    row_label: str
    seat_number: int
    price: Decimal

class ReservationRead(BaseModel):
    """Successful hold: the reservation and the seats it locked."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    expires_at: datetime | None
    seats: list[ReservedSeat]
    total_amount: Decimal

class OrderRead(BaseModel):
    """Result of a successful payment confirmation."""

    model_config = ConfigDict(from_attributes=True)

    order_id: int
    reservation_id: int
    status: str
    total_amount: Decimal

class CancelRead(BaseModel):
    """Result of a cancellation."""

    model_config = ConfigDict(from_attributes=True)

    reservation_id: int
    status: str
    released_seat_ids: list[int]


class ReservationStatusRead(BaseModel):
    """Current persisted state of a reservation (for status pages)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    total_amount: Decimal
    expires_at: datetime | None
    seats: list[ReservedSeat]
    order_id: int | None

class OrderSummary(BaseModel):
    """One order in the user's history, with its showtime and seats."""

    model_config = ConfigDict(from_attributes=True)

    order_id: int
    reservation_id: int
    created_at: datetime
    movie_title: str
    auditorium_name: str
    starts_at: datetime
    total_amount: Decimal
    seats: list[ReservedSeat]

class OrderListRead(BaseModel):
    """A user's orders, newest first."""

    orders: list[OrderSummary]
