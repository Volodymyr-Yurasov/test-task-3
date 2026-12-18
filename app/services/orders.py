"""Order service: create (pricing + promo use + audit), read, search."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.orm import Session, joinedload, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.auth import RequestContext
from app.errors import APIError
from app.models import Order, OrderItem, Product, PromoCode, Refund
from app.models.enums import OrderStatus, PromoKind
from app.models.order import order_number_seq
from app.schemas.orders import OrderCreate, OrderDetail
from app.services import audit
from app.services.cursor import decode_cursor, encode_cursor
from app.services.pricing import (
    PriceLine,
    PriceResult,
    Promo,
    PromoMinOrderNotMet,
    format_eur,
    price_order,
)

ORDER_NUMBER_PREFIX = "DA-"


def format_order_number(n: int) -> str:
    """'DA-' + at least 6 digits (zero-padded; longer numbers are never truncated)."""
    return f"{ORDER_NUMBER_PREFIX}{n:06d}"


def next_order_number(session: Session) -> str:
    return format_order_number(session.execute(select(order_number_seq.next_value())).scalar_one())


def promo_from_model(promo: PromoCode) -> Promo:
    return Promo(
        code=promo.code,
        kind=PromoKind(promo.kind),
        percent_bp=promo.percent_bp,
        amount_cents=promo.amount_cents,
        min_order_cents=promo.min_order_cents,
    )


def build_order(
    priced: PriceResult,
    *,
    status: OrderStatus = OrderStatus.PENDING,
    promo_code: PromoCode | None = None,
    **fields: Any,
) -> Order:
    """Unsaved Order + OrderItems holding every amount and the breakdown from `priced`.

    `fields` are the remaining Order columns (number, customer_*, ...); they may also
    override computed columns (tests use this to build deliberately unusual rows).
    """
    items = [
        OrderItem(
            product_id=li.product_id,
            sku=li.sku,
            name=li.name,
            unit_price_cents=li.unit_price_cents,
            quantity=li.quantity,
            line_total_cents=li.line_total_cents,
            discount_cents=li.discount_cents,
            tax_cents=li.tax_cents,
            total_cents=li.total_cents,
        )
        for li in priced.lines
    ]
    columns: dict[str, Any] = {
        "status": status,
        "promo_code": promo_code,
        "subtotal_cents": priced.subtotal_cents,
        "discount_cents": priced.discount_cents,
        "shipping_cents": priced.shipping_cents,
        "tax_cents": priced.tax_cents,
        "shipping_tax_cents": priced.shipping_tax_cents,
        "total_cents": priced.total_cents,
        "price_breakdown": priced.breakdown,
        "items": items,
    }
    return Order(**{**columns, **fields})


# --- create ---------------------------------------------------------------------------------


def _promo_error(code: str, message: str, hint: str, promo_code: str, **details: Any) -> APIError:
    return APIError(422, code, message, hint=hint, details={"promo_code": promo_code, **details})


def _load_products(db: Session, data: OrderCreate) -> dict[int, Product]:
    ids = [i.product_id for i in data.items]
    found = {p.id: p for p in db.scalars(select(Product).where(Product.id.in_(ids)))}
    unavailable = sorted(i for i in ids if i not in found or not found[i].is_active)
    if unavailable:
        raise APIError(
            422,
            "product_unavailable",
            f"Product(s) {unavailable} do not exist or are no longer sold.",
            hint="Use GET /products to list available products.",
            details={"product_ids": unavailable},
        )
    return found


def _now() -> datetime:
    return datetime.now(UTC)


def _check_promo(promo: PromoCode, now: datetime) -> None:
    """Raise the API error explaining why `promo` cannot be used at `now`, if any."""
    code = promo.code
    if not promo.is_active:
        raise _promo_error(
            "promo_inactive",
            f"Promo code {code} has been deactivated.",
            "Create the order without a promo code.",
            code,
        )
    if now < promo.valid_from:
        raise _promo_error(
            "promo_not_yet_valid",
            f"Promo code {code} is valid only from {promo.valid_from.isoformat()}.",
            "Create the order without it, or wait until the code becomes valid.",
            code,
            valid_from=promo.valid_from.isoformat(),
        )
    if promo.valid_to is not None and now >= promo.valid_to:
        raise _promo_error(
            "promo_expired",
            f"Promo code {code} expired at {promo.valid_to.isoformat()}.",
            "Create the order without a promo code.",
            code,
            valid_to=promo.valid_to.isoformat(),
        )
    if promo.max_uses is not None and promo.used_count >= promo.max_uses:
        raise _exhausted(code, promo.max_uses)


def _usable_promo(db: Session, code: str, now: datetime) -> PromoCode:
    """Look up a promo code (codes are stored upper-case) and pre-check it for a friendly
    error. The atomic UPDATE in _consume_promo is the authority."""
    promo = db.scalars(select(PromoCode).where(PromoCode.code == code)).first()
    if promo is None:
        raise _promo_error(
            "promo_not_found",
            f"Promo code {code} does not exist.",
            "Check the spelling with the customer (codes are case-insensitive), or create the "
            "order without a promo code.",
            code,
        )
    _check_promo(promo, now)
    return promo


def _exhausted(code: str, max_uses: int | None) -> APIError:
    return _promo_error(
        "promo_exhausted",
        f"Promo code {code} has reached its usage limit.",
        "Create the order without a promo code.",
        code,
        max_uses=max_uses,
    )


def _consume_promo(db: Session, promo: PromoCode) -> None:
    """Atomically count one use, re-checking every rule with the DB clock.

    The row lock serialises concurrent orders on this code; a concurrent change to the code
    (deactivated, used up) or the clock passing valid_to is caught here.
    """
    db_now = func.now()
    used = db.execute(
        update(PromoCode)
        .where(
            PromoCode.id == promo.id,
            PromoCode.is_active,
            PromoCode.valid_from <= db_now,
            PromoCode.valid_to.is_(None) | (PromoCode.valid_to > db_now),
            PromoCode.max_uses.is_(None) | (PromoCode.used_count < PromoCode.max_uses),
        )
        .values(used_count=PromoCode.used_count + 1)
        .returning(PromoCode.used_count)
        .execution_options(synchronize_session=False)
    ).scalar_one_or_none()
    if used is None:
        db.refresh(promo)  # report the current reason, judged by the same DB clock
        _check_promo(promo, db.execute(select(func.now())).scalar_one())
        raise _exhausted(promo.code, promo.max_uses)  # not reachable unless rules drift
    set_committed_value(promo, "used_count", used)  # in sync, no extra UPDATE on flush


def create_order(db: Session, ctx: RequestContext, data: OrderCreate) -> int:
    """Validate, price and persist a pending order in one transaction; returns its id.

    Stock is neither checked nor changed here (reservations, step 6).
    """
    products = _load_products(db, data)
    promo = _usable_promo(db, data.promo_code, _now()) if data.promo_code else None
    lines = [
        PriceLine(
            product_id=p.id,
            sku=p.sku,
            name=p.name,
            unit_price_cents=p.unit_price_cents,
            quantity=item.quantity,
        )
        for item in data.items
        for p in [products[item.product_id]]
    ]
    try:
        priced = price_order(lines, promo_from_model(promo) if promo else None)
    except PromoMinOrderNotMet as exc:
        raise _promo_error(
            "promo_min_order_not_met",
            str(exc),
            f"Add items worth at least {format_eur(exc.min_order_cents - exc.subtotal_cents)} "
            "or create the order without the promo code.",
            exc.code,
            min_order_cents=exc.min_order_cents,
            subtotal_cents=exc.subtotal_cents,
            missing_cents=exc.min_order_cents - exc.subtotal_cents,
        ) from exc

    try:
        if promo is not None:
            _consume_promo(db, promo)
        order = build_order(
            priced,
            promo_code=promo,
            number=next_order_number(db),
            customer_email=data.customer_email,
            customer_name=data.customer_name,
            customer_comment=data.customer_comment,
        )
        db.add(order)
        db.flush()
        audit.record(
            db,
            ctx,
            "order.created",
            "order",
            order.id,
            {
                "number": order.number,
                "total_cents": order.total_cents,
                "line_count": len(order.items),
                "promo_code": promo.code if promo else None,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return order.id


# --- read -----------------------------------------------------------------------------------


def _not_found(order_id: int) -> APIError:
    return APIError(
        404,
        "order_not_found",
        f"Order {order_id} does not exist.",
        hint="Use GET /orders?number=DA-… or GET /orders?email=… to search for the order.",
        details={"order_id": order_id},
    )


def lock_order(db: Session, order_id: int) -> Order:
    """Load the order row with SELECT … FOR UPDATE (held until commit/rollback); 404 if absent.

    populate_existing: the locked, current row wins over anything cached in the session.
    """
    order = db.scalars(
        select(Order)
        .where(Order.id == order_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).first()
    if order is None:
        raise _not_found(order_id)
    return order


def get_order(db: Session, order_id: int) -> Order:
    order = db.scalars(
        select(Order)
        .where(Order.id == order_id)
        .options(
            joinedload(Order.promo_code),
            selectinload(Order.items),
            selectinload(Order.payments),
            selectinload(Order.refunds).selectinload(Refund.items),
        )
        .execution_options(populate_existing=True)
    ).first()
    if order is None:
        raise _not_found(order_id)
    return order


def get_order_detail(db: Session, order_id: int) -> OrderDetail:
    """Order detail; refunded_cents (order) and refunded_quantity (lines) are the
    service-maintained columns orders.refunded_cents / order_items.refunded_quantity."""
    return OrderDetail.model_validate(get_order(db, order_id))


@dataclass(frozen=True)
class OrderBreakdown:
    order_id: int
    number: str
    total_cents: int
    currency: str
    breakdown: Any


def get_price_breakdown(db: Session, order_id: int) -> OrderBreakdown:
    row = db.execute(
        select(
            Order.id, Order.number, Order.total_cents, Order.currency, Order.price_breakdown
        ).where(Order.id == order_id)
    ).first()
    if row is None:
        raise _not_found(order_id)
    return OrderBreakdown(*row)


# --- search ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class OrderFilters:
    email: str | None = None
    number: str | None = None
    status: OrderStatus | None = None
    date_from: date | None = None
    date_to: date | None = None


def _day_start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


def search_orders(
    db: Session, filters: OrderFilters, limit: int, cursor: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """Compact rows, newest first (created_at DESC, id DESC), keyset-paginated. One query."""
    if filters.date_from and filters.date_to and filters.date_from > filters.date_to:
        raise APIError(
            422,
            "invalid_date_range",
            "date_from must be on or before date_to.",
            hint="Both dates are inclusive whole UTC days; swap them or widen the range.",
            details={
                "date_from": filters.date_from.isoformat(),
                "date_to": filters.date_to.isoformat(),
            },
        )
    after = decode_cursor(cursor) if cursor is not None else None

    line_count = (
        select(func.count(OrderItem.id))
        .where(OrderItem.order_id == Order.id)
        .correlate(Order)
        .scalar_subquery()
    )
    q = select(
        Order.id,
        Order.number,
        Order.status,
        Order.customer_email,
        Order.customer_name,
        Order.total_cents,
        Order.currency,
        Order.created_at,
        line_count.label("line_count"),
    )
    if filters.email is not None:
        q = q.where(Order.customer_email == filters.email.strip().lower())
    if filters.number is not None:
        q = q.where(Order.number == filters.number.strip().upper())
    if filters.status is not None:
        q = q.where(Order.status == filters.status.value)
    if filters.date_from is not None:
        q = q.where(Order.created_at >= _day_start(filters.date_from))
    if filters.date_to is not None:
        q = q.where(Order.created_at < _day_start(filters.date_to + timedelta(days=1)))
    if after is not None:
        q = q.where(tuple_(Order.created_at, Order.id) < tuple_(*after))
    q = q.order_by(Order.created_at.desc(), Order.id.desc()).limit(limit + 1)

    rows = [dict(r._mapping) for r in db.execute(q)]
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = encode_cursor(rows[-1]["created_at"], rows[-1]["id"])
    return rows, next_cursor
