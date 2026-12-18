from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.orders import DB_INT_MAX

StrictInt = Annotated[int, Field(strict=True)]


class ReservationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Annotated[StrictInt, Field(ge=1, le=DB_INT_MAX)]
    quantity: Annotated[StrictInt, Field(ge=1, le=100)]
    ttl_minutes: Annotated[StrictInt, Field(ge=1, le=1440)] = 15


class ReservationOut(BaseModel):
    """`status` is the effective status: an active reservation past expires_at is 'expired'."""

    id: int
    product_id: int
    sku: str
    quantity: int
    status: str
    order_id: int | None
    expires_at: datetime
    created_at: datetime
    created_by_user_id: int


class ReservationList(BaseModel):
    items: list[ReservationOut]
    next_cursor: str | None
