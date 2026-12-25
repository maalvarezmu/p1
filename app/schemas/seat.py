from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class SeatRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    row_label: str
    seat_number: int
    status: str
    price_tier: str
    price: Decimal
