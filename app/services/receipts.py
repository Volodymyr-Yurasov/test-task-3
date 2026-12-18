"""Receipt resend via the mock mailer (email_outbox), throttled per order."""

from datetime import timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.errors import APIError
from app.models import EmailOutbox
from app.models.enums import EmailKind, OrderStatus
from app.services import audit
from app.services.orders import lock_order

RESEND_INTERVAL = timedelta(minutes=5)
PAID_STATUSES = {OrderStatus.PAID, OrderStatus.PARTIALLY_REFUNDED, OrderStatus.REFUNDED}


def resend_receipt(db: Session, ctx: RequestContext, order_id: int) -> dict[str, Any]:
    """Queue the receipt email of a paid order. The order row is locked so concurrent
    resends serialise; at most one per order per RESEND_INTERVAL (DB clock)."""
    try:
        order = lock_order(db, order_id)
        if order.status not in PAID_STATUSES:
            raise APIError(
                409,
                "order_not_paid",
                f"Order {order.number} is '{order.status}'; a receipt exists only after payment.",
                hint="Pay the order first, or check its status with GET /orders/{id}.",
                details={"order_id": order.id, "status": order.status},
            )
        wait = db.scalar(
            select(
                func.ceil(
                    func.extract(
                        "epoch", func.max(EmailOutbox.created_at) + RESEND_INTERVAL - func.now()
                    )
                )
            ).where(EmailOutbox.order_id == order.id, EmailOutbox.kind == EmailKind.RECEIPT)
        )
        if wait is not None and wait > 0:
            seconds = int(wait)
            raise APIError(
                429,
                "receipt_recently_sent",
                f"A receipt for order {order.number} was queued less than 5 minutes ago.",
                hint=f"Wait {seconds} s before resending; the customer may check spam meanwhile.",
                details={"order_id": order.id, "retry_after_seconds": seconds},
                headers={"Retry-After": str(seconds)},
            )
        mail = EmailOutbox(order_id=order.id, kind=EmailKind.RECEIPT, to_email=order.customer_email)
        db.add(mail)
        db.flush()
        audit.record(db, ctx, "receipt.resent", "order", order.id, {"outbox_id": mail.id})
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(mail)
    return {
        "order_id": order.id,
        "outbox_id": mail.id,
        "to_email": mail.to_email,
        "queued_at": mail.created_at,
    }
