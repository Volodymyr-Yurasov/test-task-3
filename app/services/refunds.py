"""Refund service: amounts from stored line shares, role limits, idempotency, dry run, locking.

Amounts are never supplied by the caller. A line with stored refundable total T and quantity Q
returns, for k more units after a already refunded, floor(T*(a+k)/Q) - floor(T*a/Q): integer
arithmetic, and refunding every unit (in any split) returns exactly T. Shipping + its VAT are
returned only by the refund that leaves no refundable units (PLAN §9.4).

Concurrency: a real refund locks the order row (SELECT … FOR UPDATE) before reading anything it
decides on, and keeps the lock until its single commit, so refunds of one order serialise and
each one sees every refund committed before it.
"""

import hashlib
import json
import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.auth import RequestContext
from app.errors import APIError
from app.models import Order, OrderItem, Payment, Refund, RefundItem
from app.models.enums import CURRENCY_EUR, OrderStatus, PaymentStatus, RefundStatus, UserRole
from app.schemas.refunds import RefundRequest
from app.services import audit
from app.services.orders import _not_found, lock_order
from app.services.pricing import format_eur

logger = logging.getLogger("deskapi.refunds")

SUPPORT_REFUND_LIMIT_CENTS = 20_000  # per single refund (PLAN §9.1)
IDEMPOTENCY_INDEX = "uq_refunds_created_by_user_id_idempotency_key"
OVER_REFUND_CHECK = "ck_orders_refunded_cents_within_total"
LINE_OVER_REFUND_CHECK = "ck_order_items_refunded_quantity_within_quantity"
REFUNDABLE_STATUSES = {OrderStatus.PAID, OrderStatus.PARTIALLY_REFUNDED}


def unit_share(total_cents: int, quantity: int, already: int, k: int) -> int:
    """Amount for refunding `k` more units of a line after `already` units were refunded."""
    if total_cents < 0 or quantity < 1 or already < 0 or k < 1 or already + k > quantity:
        raise ValueError(
            f"impossible refund share: total={total_cents} qty={quantity} already={already} k={k}"
        )
    return total_cents * (already + k) // quantity - total_cents * already // quantity


def refunded_units(db: Session, order_id: int) -> dict[int, int]:
    """Units already refunded per order_item_id, counting succeeded refunds only."""
    rows = db.execute(
        select(RefundItem.order_item_id, func.sum(RefundItem.quantity))
        .join(Refund, Refund.id == RefundItem.refund_id)
        .where(Refund.order_id == order_id, Refund.status == RefundStatus.SUCCEEDED)
        .group_by(RefundItem.order_item_id)
    )
    return {item_id: int(units) for item_id, units in rows}


# --- planning (read-only) -------------------------------------------------------------------


@dataclass(frozen=True)
class PlannedLine:
    item: OrderItem
    quantity: int
    amount_cents: int


@dataclass(frozen=True)
class RefundPlan:
    kind: str  # "full" | "items"
    lines: list[PlannedLine]
    shipping_refund_cents: int
    amount_cents: int
    order_status_after: OrderStatus
    remaining_refundable_cents: int


def _paid_and_refunded(db: Session, order_id: int) -> tuple[int, int, int]:
    """(Σ succeeded payments, Σ succeeded refunds, Σ shipping in succeeded refunds)."""
    paid = db.scalar(
        select(func.coalesce(func.sum(Payment.amount_cents), 0)).where(
            Payment.order_id == order_id, Payment.status == PaymentStatus.SUCCEEDED
        )
    )
    refunded, shipping = db.execute(
        select(
            func.coalesce(func.sum(Refund.amount_cents), 0),
            func.coalesce(func.sum(Refund.shipping_refund_cents), 0),
        ).where(Refund.order_id == order_id, Refund.status == RefundStatus.SUCCEEDED)
    ).one()
    return int(paid), int(refunded), int(shipping)


def _check_status(order: Order) -> None:
    if order.status == OrderStatus.REFUNDED:
        raise _nothing_to_refund(order)
    if order.status not in REFUNDABLE_STATUSES:
        raise APIError(
            409,
            "order_not_refundable",
            f"Order {order.number} is '{order.status}'; only paid or partially refunded "
            "orders can be refunded.",
            hint="A pending order has not been paid; a cancelled order has nothing to refund.",
            details={"order_id": order.id, "status": order.status},
        )


def _nothing_to_refund(order: Order) -> APIError:
    return APIError(
        409,
        "nothing_to_refund",
        f"Order {order.number} has nothing left to refund.",
        hint="See GET /orders/{id}/refunds for the refunds already made.",
        details={"order_id": order.id, "status": order.status},
    )


def _requested_lines(
    order: Order, items: list[OrderItem], done: dict[int, int], data: RefundRequest
) -> list[tuple[OrderItem, int]]:
    """(line, units) to refund, in line order; validated against what is still refundable."""
    if data.items is None:
        remaining = [(i, i.quantity - done.get(i.id, 0)) for i in items]
        return [(i, qty) for i, qty in remaining if qty > 0]
    by_id = {i.id: i for i in items}
    foreign = sorted(r.order_item_id for r in data.items if r.order_item_id not in by_id)
    if foreign:
        raise APIError(
            422,
            "item_not_in_order",
            f"Order item(s) {foreign} do not belong to order {order.number}.",
            hint="Use the item ids from GET /orders/{id} of this order.",
            details={"order_id": order.id, "order_item_ids": foreign},
        )
    lines = []
    for r in sorted(data.items, key=lambda r: r.order_item_id):
        item = by_id[r.order_item_id]
        remaining = item.quantity - done.get(item.id, 0)
        if remaining == 0:
            raise APIError(
                422,
                "refund_quantity_exceeds_remaining",
                f"Order item {item.id} ({item.sku}) is already fully refunded.",
                hint="Remove this line from the request; see GET /orders/{id}/refunds.",
                details={"order_item_id": item.id, "requested": r.quantity, "remaining": 0},
            )
        qty = remaining if r.quantity is None else r.quantity
        if qty > remaining:
            raise APIError(
                422,
                "refund_quantity_exceeds_remaining",
                f"Order item {item.id} ({item.sku}) has {remaining} refundable unit(s); "
                f"requested {qty}.",
                hint="Lower the quantity, or omit it to refund every remaining unit of the line.",
                details={"order_item_id": item.id, "requested": qty, "remaining": remaining},
            )
        lines.append((item, qty))
    return lines


def plan_refund(db: Session, order: Order, data: RefundRequest) -> RefundPlan:
    """Validate the request against the order's current state and compute every amount.

    Writes nothing. For a real refund the caller holds the order row lock.
    """
    _check_status(order)
    items = list(
        db.scalars(
            select(OrderItem)
            .where(OrderItem.order_id == order.id)
            .order_by(OrderItem.id)
            .execution_options(populate_existing=True)
        )
    )
    done = refunded_units(db, order.id)
    requested = _requested_lines(order, items, done, data)
    lines = [
        PlannedLine(
            item, qty, unit_share(item.total_cents, item.quantity, done.get(item.id, 0), qty)
        )
        for item, qty in requested
    ]
    units_left = sum(i.quantity - done.get(i.id, 0) for i in items) - sum(q for _, q in requested)
    paid, refunded, shipping_refunded = _paid_and_refunded(db, order.id)
    shipping = 0
    if units_left == 0:
        shipping = max(order.shipping_cents + order.shipping_tax_cents - shipping_refunded, 0)
    amount = sum(pl.amount_cents for pl in lines) + shipping

    if amount == 0:
        if not lines:
            raise _nothing_to_refund(order)
        ids = [pl.item.id for pl in lines]
        raise APIError(
            422,
            "refund_amount_zero",
            f"The requested line(s) {ids} have no refundable value (0.00 EUR).",
            hint="Refund them together with other lines, or as part of a full refund.",
            details={"order_id": order.id, "order_item_ids": ids},
        )
    if refunded + amount > paid:
        # Unreachable while refunds come from this service; guards inconsistent data.
        raise APIError(
            409,
            "refund_exceeds_paid",
            f"Refunding {format_eur(amount)} would bring refunds of order {order.number} to "
            f"{format_eur(refunded + amount)}, more than the {format_eur(paid)} paid.",
            hint="The order's payments and refunds are inconsistent; escalate to a manager.",
            details={
                "order_id": order.id,
                "paid_cents": paid,
                "already_refunded_cents": refunded,
                "requested_cents": amount,
            },
        )
    return RefundPlan(
        kind="full" if data.items is None else "items",
        lines=lines,
        shipping_refund_cents=shipping,
        amount_cents=amount,
        order_status_after=(
            OrderStatus.REFUNDED if refunded + amount == paid else OrderStatus.PARTIALLY_REFUNDED
        ),
        remaining_refundable_cents=paid - refunded - amount,
    )


def _check_limit(ctx: RequestContext, amount_cents: int) -> None:
    if ctx.user.role == UserRole.SUPPORT and amount_cents > SUPPORT_REFUND_LIMIT_CENTS:
        raise APIError(
            403,
            "refund_limit_exceeded",
            f"Support may refund at most {format_eur(SUPPORT_REFUND_LIMIT_CENTS)} per refund; "
            f"requested {format_eur(amount_cents)}.",
            hint="Ask a manager to perform this refund.",
            details={"limit_cents": SUPPORT_REFUND_LIMIT_CENTS, "requested_cents": amount_cents},
        )


# --- idempotency ----------------------------------------------------------------------------


def request_fingerprint(order_id: int, data: RefundRequest) -> str:
    """sha256 hex of the canonical request: order, items (sorted; quantity as sent, null =
    "all remaining"), reason. Independent of the order's state, so a replay matches even after
    the original refund changed what is remaining."""
    items = (
        None if data.items is None else sorted([i.order_item_id, i.quantity] for i in data.items)
    )
    canonical = json.dumps(
        {"order_id": order_id, "items": items, "reason": data.reason},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def _find_by_key(db: Session, user_id: int, key: str) -> Refund | None:
    return db.scalars(
        select(Refund)
        .where(Refund.created_by_user_id == user_id, Refund.idempotency_key == key)
        .options(selectinload(Refund.items).selectinload(RefundItem.order_item))
        .execution_options(populate_existing=True)
    ).first()


def _key_reused(original: Refund) -> APIError:
    return APIError(
        409,
        "idempotency_key_reused",
        "This Idempotency-Key was already used for a different refund request.",
        hint="Repeat the original request exactly to get its result, or use a new key.",
        details={"refund_id": original.id, "order_id": original.order_id},
    )


# --- results --------------------------------------------------------------------------------


def _line_out(item: OrderItem, quantity: int, amount_cents: int) -> dict[str, Any]:
    return {
        "order_item_id": item.id,
        "sku": item.sku,
        "quantity": quantity,
        "amount_cents": amount_cents,
    }


def _replay_result(db: Session, original: Refund, kind: str) -> dict[str, Any]:
    """The stored refund; order_status_after / remaining describe the order as it is now."""
    order = db.get(Order, original.order_id, populate_existing=True)
    paid, refunded, _ = _paid_and_refunded(db, original.order_id)
    return {
        "id": original.id,
        "order_id": original.order_id,
        "dry_run": False,
        "status": original.status,
        "kind": kind,
        "amount_cents": original.amount_cents,
        "shipping_refund_cents": original.shipping_refund_cents,
        "currency": original.currency,
        "reason": original.reason,
        "source": original.source,
        "items": [_line_out(ri.order_item, ri.quantity, ri.amount_cents) for ri in original.items],
        "order_status_after": order.status,
        "remaining_refundable_cents": paid - refunded,
        "created_at": original.created_at,
        "replayed": True,
    }


def _replay(db: Session, original: Refund, fingerprint: str, data: RefundRequest, *, dry_run=False):
    if original.request_fingerprint != fingerprint:
        raise _key_reused(original)
    result = _replay_result(db, original, "full" if data.items is None else "items")
    result["dry_run"] = dry_run
    return result


# --- create ---------------------------------------------------------------------------------


# Business-rule refusals of a real refund call, recorded as `refund.denied` on the order.
AUDITED_DENIALS = {
    "forbidden",
    "refund_limit_exceeded",
    "order_not_refundable",
    "nothing_to_refund",
    "item_not_in_order",
    "refund_quantity_exceeds_remaining",
    "refund_amount_zero",
    "idempotency_key_reused",
    "refund_exceeds_paid",
}


def record_denial(
    db: Session,
    ctx: RequestContext,
    order_id: int,
    code: str,
    data: RefundRequest | None = None,
    requested_cents: int | None = None,
    **extra: Any,
) -> None:
    """Write `refund.denied` in its own transaction (the refund's was rolled back), so the
    attempt shows in the order's history. No free text (reason) is copied. Skipped when the
    order does not exist. A failure here is logged and never hides the original error."""
    db.rollback()
    try:
        if db.scalar(select(Order.id).where(Order.id == order_id)) is None:
            return
        payload: dict[str, Any] = {"code": code, **extra}
        if requested_cents is not None:
            payload["requested_cents"] = requested_cents
        if data is not None:
            payload["kind"] = "full" if data.items is None else "items"
            payload["items"] = (
                None
                if data.items is None
                else [
                    {"order_item_id": i.order_item_id, "quantity": i.quantity} for i in data.items
                ]
            )
        audit.record(db, ctx, "refund.denied", "order", order_id, payload)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("could not record refund.denied for order %s", order_id)


def create_refund(
    db: Session,
    ctx: RequestContext,
    order_id: int,
    data: RefundRequest,
    *,
    dry_run: bool = False,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """See _create_refund. A real call refused by a business rule is audited as
    `refund.denied` (dry runs are not)."""
    try:
        return _create_refund(
            db, ctx, order_id, data, dry_run=dry_run, idempotency_key=idempotency_key
        )
    except APIError as exc:
        if not dry_run and exc.code in AUDITED_DENIALS:
            record_denial(
                db, ctx, order_id, exc.code, data, (exc.details or {}).get("requested_cents")
            )
        raise


def _create_refund(
    db: Session,
    ctx: RequestContext,
    order_id: int,
    data: RefundRequest,
    *,
    dry_run: bool = False,
    idempotency_key: str | None = None,
) -> tuple[dict[str, Any], bool]:
    """Validate, compute and (unless dry_run) persist a refund in one transaction.

    Returns (result, created). created is False for a dry run and for an idempotent replay
    (same user + key + request), which writes nothing and returns the original refund.
    A dry run follows the same path under the same order lock (released by its rollback):
    with a used key it previews the replay or the key conflict; it never stores a key.
    """
    fingerprint = request_fingerprint(order_id, data)
    try:
        order = lock_order(db, order_id)
        if idempotency_key is not None:
            original = _find_by_key(db, ctx.user.id, idempotency_key)
            if original is not None:
                result = _replay(db, original, fingerprint, data, dry_run=dry_run)
                db.rollback()  # nothing written; releases the order lock
                return result, False
        plan = plan_refund(db, order, data)
        _check_limit(ctx, plan.amount_cents)
        result = {
            "id": None,
            "order_id": order.id,
            "dry_run": dry_run,
            # The mock refund provider always succeeds.
            "status": "preview" if dry_run else RefundStatus.SUCCEEDED.value,
            "kind": plan.kind,
            "amount_cents": plan.amount_cents,
            "shipping_refund_cents": plan.shipping_refund_cents,
            "currency": CURRENCY_EUR,
            "reason": data.reason,
            "source": ctx.source.value,
            "items": [_line_out(pl.item, pl.quantity, pl.amount_cents) for pl in plan.lines],
            "order_status_after": plan.order_status_after.value,
            "remaining_refundable_cents": plan.remaining_refundable_cents,
            "created_at": None,
            "replayed": False,
        }
        if dry_run:
            db.rollback()
            return result, False
        refund = _persist(db, ctx, order, plan, data, idempotency_key, fingerprint)
        result["id"], result["created_at"] = refund.id, refund.created_at
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if idempotency_key is not None and constraint == IDEMPOTENCY_INDEX:
            # A concurrent request with the same key (for another order: the order lock did
            # not serialise us) committed first. Answer like a replay.
            original = _find_by_key(db, ctx.user.id, idempotency_key)
            if original is not None:
                result = _replay(db, original, fingerprint, data)
                db.rollback()
                return result, False
        if constraint == LINE_OVER_REFUND_CHECK:
            # Only reachable if the order lock was bypassed: the DB refused to refund more
            # units of a line than were bought.
            raise APIError(
                409,
                "refund_quantity_exceeds_remaining",
                f"Another refund of order {order_id} took the same units at the same time.",
                hint="Check GET /orders/{id} for the remaining units and retry.",
                details={"order_id": order_id},
            ) from exc
        if constraint == OVER_REFUND_CHECK:
            # Only reachable if the order lock was bypassed: the DB refused to over-refund.
            raise APIError(
                409,
                "refund_exceeds_paid",
                f"Refunds of order {order_id} would exceed the order total.",
                hint="Another refund of this order was committed at the same time; retry.",
                details={"order_id": order_id},
            ) from exc
        raise
    except Exception:
        db.rollback()
        raise
    return result, True


def _succeeded_payment(db: Session, order_id: int) -> Payment:
    return db.scalars(
        select(Payment).where(
            Payment.order_id == order_id, Payment.status == PaymentStatus.SUCCEEDED
        )
    ).one()


def _persist(
    db: Session,
    ctx: RequestContext,
    order: Order,
    plan: RefundPlan,
    data: RefundRequest,
    key: str | None,
    fingerprint: str,
) -> Refund:
    refund = Refund(
        order_id=order.id,
        payment_id=_succeeded_payment(db, order.id).id,
        amount_cents=plan.amount_cents,
        shipping_refund_cents=plan.shipping_refund_cents,
        currency=CURRENCY_EUR,
        reason=data.reason,
        status=RefundStatus.SUCCEEDED,
        created_by_user_id=ctx.user.id,
        source=ctx.source.value,
        idempotency_key=key,
        request_fingerprint=fingerprint if key is not None else None,
        request_id=ctx.request_id,
        items=[
            RefundItem(order_item_id=pl.item.id, quantity=pl.quantity, amount_cents=pl.amount_cents)
            for pl in plan.lines
        ],
    )
    db.add(refund)
    order.status = plan.order_status_after
    db.flush()
    # Order total, atomic; the CHECK refunded_cents <= total_cents is the DB-level backstop.
    new_total = db.execute(
        update(Order)
        .where(Order.id == order.id)
        .values(refunded_cents=Order.refunded_cents + plan.amount_cents)
        .returning(Order.refunded_cents)
        .execution_options(synchronize_session=False)
    ).scalar_one()
    set_committed_value(order, "refunded_cents", new_total)
    # Then each line, atomic; CHECK refunded_quantity <= quantity is the per-line backstop.
    # (Order row before lines: the same lock order in every refund, no deadlocks.)
    for pl in plan.lines:
        units = db.execute(
            update(OrderItem)
            .where(OrderItem.id == pl.item.id)
            .values(refunded_quantity=OrderItem.refunded_quantity + pl.quantity)
            .returning(OrderItem.refunded_quantity)
            .execution_options(synchronize_session=False)
        ).scalar_one()
        set_committed_value(pl.item, "refunded_quantity", units)
    db.refresh(refund, ["created_at"])
    audit.record(
        db,
        ctx,
        "refund.created",
        "order",
        order.id,
        {
            "refund_id": refund.id,
            "amount_cents": plan.amount_cents,
            "shipping_refund_cents": plan.shipping_refund_cents,
            "kind": plan.kind,
            "items": [
                {
                    "order_item_id": pl.item.id,
                    "quantity": pl.quantity,
                    "amount_cents": pl.amount_cents,
                }
                for pl in plan.lines
            ],
        },
    )
    return refund


# --- read -----------------------------------------------------------------------------------


def list_refunds(db: Session, order_id: int) -> list[dict[str, Any]]:
    if db.scalar(select(Order.id).where(Order.id == order_id)) is None:
        raise _not_found(order_id)
    refunds = db.scalars(
        select(Refund)
        .where(Refund.order_id == order_id)
        .order_by(Refund.id)
        .options(selectinload(Refund.items).selectinload(RefundItem.order_item))
        .execution_options(populate_existing=True)
    )
    return [
        {
            "id": r.id,
            "payment_id": r.payment_id,
            "status": r.status,
            "amount_cents": r.amount_cents,
            "shipping_refund_cents": r.shipping_refund_cents,
            "currency": r.currency,
            "reason": r.reason,
            "source": r.source,
            "created_by_user_id": r.created_by_user_id,
            "created_at": r.created_at,
            "items": [_line_out(ri.order_item, ri.quantity, ri.amount_cents) for ri in r.items],
        }
        for r in refunds
    ]
