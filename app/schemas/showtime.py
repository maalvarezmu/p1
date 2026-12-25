from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class ShowtimeRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    auditorium_id: int
    starts_at: datetime
    sales_open_at: datetime
    sales_close_at: datetime
    price_economy: Decimal
    price_standard: Decimal
    price_premium: Decimal
