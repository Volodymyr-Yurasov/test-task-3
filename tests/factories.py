"""Plain helper functions that create valid rows. Each flushes and returns the object.

make_order delegates all amounts to app.services.pricing (one implementation of the PLAN
rules) and takes its number from the DB sequence, like the API.
"""

import hashlib
import itertools
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session

from app.models import (
    ApiToken,
    AuditLog,
    EmailOutbox,
    Order,
    OrderItem,
    Payment,
    Product,
    PromoCode,
    Refund,
    RefundItem,
    Reservation,
    User,
)
from app.models.enums import (
    AuditSource,
    EmailKind,
    OrderStatus,
    PaymentStatus,
    PromoKind,
    RefundStatus,
    RequestSource,
    ReservationStatus,
    UserRole,
)
from app.security.tokens import generate_token
from app.services.orders import build_order, next_order_number, promo_from_model
from app.services.pricing import PriceLine, price_order
from app.services.refunds import refunded_units, unit_share

_seq = itertools.count(1)


def _n() -> int:
    return next(_seq)


def _add(session: Session, obj):
    session.add(obj)
    session.flush()
    return obj


def make_user(session: Session, *, role: UserRole = UserRole.SUPPORT, **kw: Any) -> User:
    n = _n()
    kw.setdefault("email", f"user{n}@example.com")
    kw.setdefault("full_name", f"User {n}")
    return _add(session, User(role=role, **kw))


def make_api_token(
    session: Session, *, user: User | None = None, plaintext: str | None = None, **kw: Any
) -> ApiToken:
    user = user or make_user(session)
    plaintext = plaintext or generate_token()
    kw.setdefault("name", "test")
    token_hash = hashlib.sha256(plaintext.encode()).hexdigest()
    return _add(session, ApiToken(user=user, token_hash=token_hash, **kw))


def make_product(session: Session, **kw: Any) -> Product:
    n = _n()
    kw.setdefault("sku", f"SKU-{n:05d}")
    kw.setdefault("name", f"Product {n}")
    kw.setdefault("unit_price_cents", 1999)
    kw.setdefault("stock", 100)
    return _add(session, Product(**kw))


def make_promo_code(
    session: Session,
    *,
    kind: PromoKind = PromoKind.PERCENT,
    created_by: User | None = None,
    **kw: Any,
) -> PromoCode:
    created_by = created_by or make_user(session, role=UserRole.MANAGER)
    kw.setdefault("code", f"PROMO{_n()}")
    if kind == PromoKind.PERCENT:
        kw.setdefault("percent_bp", 1000)  # 10%
    else:
        kw.setdefault("amount_cents", 500)
    return _add(session, PromoCode(kind=kind, created_by=created_by, **kw))


def make_order(
    session: Session,
    *,
    items: list[tuple[Product, int]] | None = None,
    promo_code: PromoCode | None = None,
    status: OrderStatus = OrderStatus.PENDING,
    **kw: Any,
) -> Order:
    """Order priced by the pricing service (the single implementation of PLAN §2).

    Does not touch promo used_count; raises PromoMinOrderNotMet like the service.
    """
    if items is None:
        items = [(make_product(session), 1)]
    priced = price_order(
        [
            PriceLine(
                product_id=product.id,
                sku=product.sku,
                name=product.name,
                unit_price_cents=product.unit_price_cents,
                quantity=qty,
            )
            for product, qty in items
        ],
        promo_from_model(promo_code) if promo_code is not None else None,
    )
    n = _n()
    if "number" not in kw:
        kw["number"] = next_order_number(session)
    kw.setdefault("customer_email", f"customer{n}@example.com")
    kw.setdefault("customer_name", f"Customer {n}")
    order = build_order(priced, status=status, promo_code=promo_code, **kw)
    return _add(session, order)


def make_payment(
    session: Session,
    *,
    order: Order | None = None,
    status: PaymentStatus = PaymentStatus.SUCCEEDED,
    **kw: Any,
) -> Payment:
    """Payment; a succeeded payment also marks a pending order as paid (sets paid_at)."""
    order = order or make_order(session)
    kw.setdefault("provider_ref", f"mock_{_n()}")
    kw.setdefault("amount_cents", order.total_cents)
    if status == PaymentStatus.SUCCEEDED and order.status == OrderStatus.PENDING:
        order.status = OrderStatus.PAID
        order.paid_at = datetime.now(UTC)
    return _add(session, Payment(order=order, status=status, **kw))


def make_paid_order(session: Session, **kw: Any) -> Order:
    """Order (see make_order) with one succeeded payment of its total; status paid."""
    order = make_order(session, **kw)
    make_payment(session, order=order)
    session.refresh(order, ["payments"])
    return order


def make_refund(
    session: Session,
    *,
    payment: Payment | None = None,
    created_by: User | None = None,
    items: list[tuple[OrderItem, int]] | None = None,
    status: RefundStatus = RefundStatus.SUCCEEDED,
    source: RequestSource = RequestSource.API,
    **kw: Any,
) -> Refund:
    """Refund row. With `items`, each line's amount uses the service's per-unit formula
    (unit_share) after the units already refunded by earlier succeeded refunds, and
    amount_cents defaults to Σ item amounts + shipping_refund_cents.

    A succeeded refund adds its amount to orders.refunded_cents and its units to
    order_items.refunded_quantity (like the service). It
    neither validates the request nor changes the order status: use the API for that.
    """
    payment = payment or make_payment(session)
    created_by = created_by or make_user(session, role=UserRole.MANAGER)
    already = refunded_units(session, payment.order_id) if items else {}
    refund_items = []
    for item, qty in items or []:
        amount = (
            unit_share(item.total_cents, item.quantity, already.get(item.id, 0), qty)
            if (qty >= 1 and already.get(item.id, 0) + qty <= item.quantity)
            else 0
        )  # deliberately invalid quantities are left for the DB CHECKs to reject
        refund_items.append(RefundItem(order_item=item, quantity=qty, amount_cents=amount))
    if refund_items:
        kw.setdefault(
            "amount_cents",
            sum(ri.amount_cents for ri in refund_items) + kw.get("shipping_refund_cents", 0),
        )
    kw.setdefault("amount_cents", 100)
    kw.setdefault("reason", "Customer request")
    if kw.get("idempotency_key") is not None:
        kw.setdefault(
            "request_fingerprint", hashlib.sha256(kw["idempotency_key"].encode()).hexdigest()
        )
    refund = Refund(
        order_id=payment.order_id,
        payment=payment,
        created_by=created_by,
        status=status,
        source=source,
        items=refund_items,
        **kw,
    )
    if status == RefundStatus.SUCCEEDED:
        order = session.get(Order, payment.order_id)
        order.refunded_cents = (order.refunded_cents or 0) + refund.amount_cents
        for ri in refund_items:
            ri.order_item.refunded_quantity = (ri.order_item.refunded_quantity or 0) + ri.quantity
    return _add(session, refund)


def make_reservation(
    session: Session,
    *,
    product: Product | None = None,
    created_by: User | None = None,
    status: ReservationStatus = ReservationStatus.ACTIVE,
    **kw: Any,
) -> Reservation:
    product = product or make_product(session)
    created_by = created_by or make_user(session)
    kw.setdefault("quantity", 1)
    kw.setdefault("expires_at", datetime.now(UTC) + timedelta(minutes=15))
    return _add(session, Reservation(product=product, created_by=created_by, status=status, **kw))


def make_audit_log(
    session: Session,
    *,
    actor: User | None = None,
    source: AuditSource = AuditSource.API,
    **kw: Any,
) -> AuditLog:
    kw.setdefault("action", "order.viewed")
    kw.setdefault("entity_type", "order")
    kw.setdefault("entity_id", 1)
    return _add(session, AuditLog(actor=actor, source=source, **kw))


def make_email_outbox(session: Session, *, order: Order | None = None, **kw: Any) -> EmailOutbox:
    order = order or make_order(session)
    kw.setdefault("to_email", order.customer_email)
    return _add(session, EmailOutbox(order=order, kind=EmailKind.RECEIPT, **kw))
