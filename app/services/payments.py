"""Mock payment gateway (no network): pay a pending order, or simulate a decline."""

import secrets

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.errors import APIError
from app.models import Order, Payment
from app.models.enums import CURRENCY_EUR, OrderStatus, PaymentStatus
from app.services import audit
from app.services.orders import lock_order
from app.services.pricing import format_eur

PROVIDER = "mock"
ONE_SUCCEEDED_PAYMENT_INDEX = "uq_payments_order_id_succeeded"


def _not_payable(order_id: int, status: str) -> APIError:
    return APIError(
        409,
        "order_not_payable",
        f"Order {order_id} is '{status}'; only pending orders can be paid.",
        hint="Check the order with GET /orders/{id}; a paid order needs no further payment.",
        details={"order_id": order_id, "status": status},
    )


def _new_payment(order: Order, status: PaymentStatus) -> Payment:
    return Payment(
        order_id=order.id,
        provider=PROVIDER,
        provider_ref=f"{PROVIDER}_{secrets.token_hex(12)}",
        amount_cents=order.total_cents,
        currency=CURRENCY_EUR,
        status=status,
    )


def pay_order(db: Session, ctx: RequestContext, order_id: int, decline: bool) -> Payment:
    """Charge the order total. The order row is locked, so concurrent payments serialise: the
    first succeeds, the rest see a paid order (409). A decline is committed (failed payment +
    audit) and then raised as 402 `payment_declined`; the order stays pending.
    """
    try:
        order = lock_order(db, order_id)
        if order.status != OrderStatus.PENDING:
            raise _not_payable(order_id, order.status)
        payment = _new_payment(order, PaymentStatus.FAILED if decline else PaymentStatus.SUCCEEDED)
        db.add(payment)
        if not decline:
            order.status = OrderStatus.PAID
            order.paid_at = func.now()  # DB clock, like every other timestamp
        db.flush()
        audit.record(
            db,
            ctx,
            "payment.declined" if decline else "payment.succeeded",
            "order",
            order.id,
            {"payment_id": payment.id, "amount_cents": payment.amount_cents},
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Backstop for the row lock: a second succeeded payment is reported like any other
        # attempt to pay a paid order.
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint == ONE_SUCCEEDED_PAYMENT_INDEX:
            raise _not_payable(order_id, OrderStatus.PAID.value) from exc
        raise
    except Exception:
        db.rollback()
        raise
    if decline:
        raise APIError(
            402,
            "payment_declined",
            f"The payment of {format_eur(payment.amount_cents)} for order {order.number} "
            "was declined by the provider (simulated).",
            hint="Retry the payment or use another method.",
            details={"order_id": order.id, "payment_id": payment.id},
        )
    return payment
