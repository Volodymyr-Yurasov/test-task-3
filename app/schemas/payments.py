from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.schemas.orders import PaymentOut


class PayRequest(BaseModel):
    """Mock gateway. Omit `simulate` (or the body) for a successful payment."""

    model_config = ConfigDict(extra="forbid")

    simulate: Literal["decline"] | None = None


class PayResult(BaseModel):
    payment: PaymentOut
    order_status: str
