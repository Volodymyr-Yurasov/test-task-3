"""Sales report (cash basis): sales by paid_at, refunds by the refund's created_at.

Top products count gross units sold in the period (not net of later refunds).
"""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import cast, desc, func, select
from sqlalchemy.orm import Session
from sqlalchemy.types import Date

from app.errors import APIError
from app.models import Order, OrderItem, PromoCode, Refund
from app.models.enums import CURRENCY_EUR, RefundStatus
from app.services.orders import _day_start

MAX_RANGE_DAYS = 366
TOP_PRODUCTS = 5
TOP_PROMOS = 10


def _utc_day(col):
    return cast(func.timezone("UTC", col), Date)


def sales_report(db: Session, date_from: date, date_to: date) -> dict[str, Any]:
    if date_from > date_to or (date_to - date_from).days + 1 > MAX_RANGE_DAYS:
        raise APIError(
            422,
            "invalid_date_range",
            f"date_from must be on or before date_to, at most {MAX_RANGE_DAYS} days apart.",
            hint="Both dates are inclusive whole UTC days; split longer periods.",
            details={"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        )
    start, end = _day_start(date_from), _day_start(date_to + timedelta(days=1))
    in_paid = (Order.paid_at >= start) & (Order.paid_at < end)
    in_refunded = (
        (Refund.created_at >= start)
        & (Refund.created_at < end)
        & (Refund.status == RefundStatus.SUCCEEDED)
    )

    t = db.execute(
        select(
            func.count(Order.id),
            func.coalesce(func.sum(Order.total_cents), 0),
            func.coalesce(func.sum(Order.discount_cents), 0),
            func.coalesce(func.sum(Order.shipping_cents), 0),
            func.coalesce(func.sum(Order.tax_cents), 0),
        ).where(in_paid)
    ).one()
    orders_paid, gross, discount, shipping, tax = (int(v) for v in t)
    refunds_count, refunds_cents = (
        int(v)
        for v in db.execute(
            select(func.count(Refund.id), func.coalesce(func.sum(Refund.amount_cents), 0)).where(
                in_refunded
            )
        ).one()
    )

    days: dict[date, dict[str, Any]] = {}
    paid_day = _utc_day(Order.paid_at)
    for day, n, cents in db.execute(
        select(paid_day, func.count(), func.sum(Order.total_cents))
        .where(in_paid)
        .group_by(paid_day)
    ):
        days.setdefault(day, {"orders_paid": 0, "gross_cents": 0, "refunds_cents": 0})
        days[day].update(orders_paid=int(n), gross_cents=int(cents))
    refund_day = _utc_day(Refund.created_at)
    for day, cents in db.execute(
        select(refund_day, func.sum(Refund.amount_cents)).where(in_refunded).group_by(refund_day)
    ):
        days.setdefault(day, {"orders_paid": 0, "gross_cents": 0, "refunds_cents": 0})
        days[day]["refunds_cents"] = int(cents)

    units = func.sum(OrderItem.quantity)
    line_total = func.sum(OrderItem.line_total_cents)
    top_products = [
        {
            "product_id": pid,
            "sku": sku,
            "name": name,
            "units": int(u),
            "line_total_cents": int(lt),
        }
        for pid, sku, name, u, lt in db.execute(
            # Grouped by product: sku/name are per-order snapshots and may differ.
            select(
                OrderItem.product_id,
                func.max(OrderItem.sku),
                func.max(OrderItem.name),
                units,
                line_total,
            )
            .join(Order, Order.id == OrderItem.order_id)
            .where(in_paid)
            .group_by(OrderItem.product_id)
            .order_by(desc(units), desc(line_total), OrderItem.product_id)
            .limit(TOP_PRODUCTS)
        )
    ]
    promo_usage = [
        {"code": code, "orders": int(n), "discount_cents": int(d)}
        for code, n, d in db.execute(
            select(PromoCode.code, func.count(Order.id), func.sum(Order.discount_cents))
            .join(Order, Order.promo_code_id == PromoCode.id)
            .where(in_paid)
            .group_by(PromoCode.code)
            .order_by(desc(func.count(Order.id)), PromoCode.code)
            .limit(TOP_PROMOS)
        )
    ]
    return {
        "period": {"date_from": date_from.isoformat(), "date_to": date_to.isoformat()},
        "currency": CURRENCY_EUR,
        "orders_paid": orders_paid,
        "gross_cents": gross,
        "discount_cents": discount,
        "shipping_cents": shipping,
        "tax_cents": tax,
        "refunds_count": refunds_count,
        "refunds_cents": refunds_cents,
        "net_cents": gross - refunds_cents,
        # integer half-up division (no float)
        "average_order_cents": (2 * gross + orders_paid) // (2 * orders_paid) if orders_paid else 0,
        "by_day": [{"date": d.isoformat(), **v} for d, v in sorted(days.items())],
        "top_products": top_products,
        "promo_usage": promo_usage,
    }
