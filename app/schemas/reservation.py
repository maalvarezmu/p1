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
