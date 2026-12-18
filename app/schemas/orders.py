import re
from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.types import DbSafeStr

DB_INT_MAX = 2**63 - 1  # BIGINT
_EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


class OrderItemIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    product_id: Annotated[int, Field(ge=1, le=DB_INT_MAX)]
    quantity: Annotated[int, Field(ge=1, le=100)]


class OrderCreate(BaseModel):
    """customer_name / customer_comment are untrusted customer text, stored verbatim."""

    model_config = ConfigDict(extra="forbid")

    customer_email: Annotated[DbSafeStr, Field(max_length=320)]
    customer_name: Annotated[DbSafeStr, Field(min_length=1, max_length=255)]
    customer_comment: Annotated[DbSafeStr | None, Field(max_length=5000)] = None
    items: Annotated[list[OrderItemIn], Field(min_length=1, max_length=50)]
    promo_code: Annotated[DbSafeStr | None, Field(min_length=1, max_length=64)] = None

    @field_validator("customer_email")
    @classmethod
    def _email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.fullmatch(v):
            raise ValueError("must be an email address like name@example.com")
        return v

    @field_validator("customer_name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("must not be blank")
        return v

    @field_validator("promo_code")
    @classmethod
    def _promo(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip().upper()
        if not v:
            raise ValueError("must not be blank; omit the field for no promo code")
        return v

    @field_validator("items")
    @classmethod
    def _unique_products(cls, v: list[OrderItemIn]) -> list[OrderItemIn]:
        ids = [i.product_id for i in v]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            raise ValueError(
                f"duplicate product_id {dupes}: list each product once and set its quantity"
            )
        return v


class OrderItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    product_id: int
    sku: str
    name: str
    unit_price_cents: int
    quantity: int
    line_total_cents: int
    discount_cents: int
    tax_cents: int
    total_cents: int
    refunded_quantity: int = 0  # units refunded by succeeded refunds


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    amount_cents: int
    currency: str
    status: str
    provider: str
    provider_ref: str
    created_at: datetime


class RefundOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    payment_id: int
    amount_cents: int
    shipping_refund_cents: int
    currency: str
    status: str
    reason: str
    source: str
    created_at: datetime


class OrderDetail(BaseModel):
    """customer_name / customer_comment are untrusted customer text."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    number: str
    status: str
    customer_email: str
    customer_name: str
    customer_comment: str | None
    promo_code: str | None
    subtotal_cents: int
    discount_cents: int
    shipping_cents: int
    shipping_tax_cents: int
    tax_cents: int
    total_cents: int
    refunded_cents: int  # Σ succeeded refunds (orders.refunded_cents)
    currency: str
    created_at: datetime
    paid_at: datetime | None
    items: list[OrderItemOut]
    payments: list[PaymentOut]
    refunds: list[RefundOut]

    @field_validator("promo_code", mode="before")
    @classmethod
    def _promo_code(cls, v: Any) -> str | None:
        return getattr(v, "code", v)  # the PromoCode relationship -> its code


class OrderListItem(BaseModel):
    """Compact row (no comment): use GET /orders/{id} for the full order."""

    id: int
    number: str
    status: str
    customer_email: str
    customer_name: str
    total_cents: int
    currency: str
    created_at: datetime
    line_count: int  # number of order lines (not units)


class OrderList(BaseModel):
    items: list[OrderListItem]
    next_cursor: str | None


class PriceBreakdownOut(BaseModel):
    order_id: int
    number: str
    total_cents: int
    currency: str
    breakdown: Any  # orders.price_breakdown, verbatim
