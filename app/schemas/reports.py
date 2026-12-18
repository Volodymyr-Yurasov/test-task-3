from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ReceiptResendOut(BaseModel):
    order_id: int
    outbox_id: int
    to_email: str
    queued_at: datetime


class SalesDay(BaseModel):
    date: str
    orders_paid: int
    gross_cents: int
    refunds_cents: int


class TopProduct(BaseModel):
    product_id: int
    sku: str
    name: str
    units: int
    line_total_cents: int


class PromoUsage(BaseModel):
    code: str
    orders: int
    discount_cents: int


class SalesReport(BaseModel):
    period: dict[str, str]
    currency: str
    orders_paid: int
    gross_cents: int
    discount_cents: int
    shipping_cents: int
    tax_cents: int
    refunds_count: int
    refunds_cents: int
    net_cents: int
    average_order_cents: int
    by_day: list[SalesDay]
    top_products: list[TopProduct]
    promo_usage: list[PromoUsage]


class AuditEntry(BaseModel):
    id: int
    created_at: datetime
    action: str
    entity_type: str
    entity_id: int
    actor_user_id: int | None
    source: str
    request_id: str | None
    payload: dict[str, Any]


class AuditList(BaseModel):
    items: list[AuditEntry]
    next_cursor: str | None


class HistoryEvent(BaseModel):
    id: int
    created_at: datetime
    action: str
    actor_user_id: int | None
    actor_role: str | None
    source: str
    request_id: str | None
    details: dict[str, Any]


class OrderHistory(BaseModel):
    order_id: int
    events: list[HistoryEvent]
    next_cursor: str | None
