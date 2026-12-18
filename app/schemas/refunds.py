from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.orders import DB_INT_MAX
from app.schemas.types import DbSafeStr

DB_INT4_MAX = 2**31 - 1  # INTEGER (refund_items.quantity)
MAX_REASON_LENGTH = 1000
MAX_IDEMPOTENCY_KEY_LENGTH = 255
# Printable ASCII without spaces (0x21-0x7e), 1-255 characters.
IDEMPOTENCY_KEY_PATTERN = r"^[\x21-\x7e]{1,255}$"


class RefundItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # strict: "1", 1.0 or true are rejected (money-moving input is never coerced).
    order_item_id: Annotated[int, Field(strict=True, ge=1, le=DB_INT_MAX)]
    # Omitted: every unit of the line that is not refunded yet.
    quantity: Annotated[int | None, Field(strict=True, ge=1, le=DB_INT4_MAX)] = None


class RefundRequest(BaseModel):
    """No `items`: refund everything still refundable. With `items`: those lines.

    Amounts are never supplied: they are computed from the order's stored line shares.
    """

    model_config = ConfigDict(extra="forbid")

    reason: Annotated[DbSafeStr, Field(max_length=MAX_REASON_LENGTH)]
    items: Annotated[list[RefundItemIn] | None, Field(min_length=1, max_length=50)] = None

    @field_validator("reason")
    @classmethod
    def _reason(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("must not be blank")
        return v

    @field_validator("items")
    @classmethod
    def _unique_items(cls, v: list[RefundItemIn] | None) -> list[RefundItemIn] | None:
        if v is None:
            return None
        ids = [i.order_item_id for i in v]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(
                f"duplicate order_item_id {dupes}: list each line once and set its quantity"
            )
        return v


class RefundLineOut(BaseModel):
    order_item_id: int
    sku: str
    quantity: int
    amount_cents: int


class RefundResult(BaseModel):
    """A created (201), replayed (200, same Idempotency-Key) or previewed (dry run, id null)
    refund. order_status_after / remaining_refundable_cents describe the order after it.

    status is "preview" for a dry run that would create a refund; replayed is true when the
    result is an earlier refund returned for the same Idempotency-Key (real or dry run)."""

    id: int | None
    order_id: int
    dry_run: bool
    replayed: bool
    status: str
    kind: Literal["full", "items"]
    amount_cents: int
    shipping_refund_cents: int
    currency: str
    reason: str
    source: str
    items: list[RefundLineOut]
    order_status_after: str
    remaining_refundable_cents: int
    created_at: datetime | None


class RefundSummary(BaseModel):
    id: int
    payment_id: int
    status: str
    amount_cents: int
    shipping_refund_cents: int
    currency: str
    reason: str
    source: str
    created_by_user_id: int
    created_at: datetime
    items: list[RefundLineOut]


class RefundList(BaseModel):
    order_id: int
    refunds: list[RefundSummary]
