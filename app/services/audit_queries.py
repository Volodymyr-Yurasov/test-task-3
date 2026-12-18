"""Read side of the audit log: filtered listing and an order's history."""

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from app.errors import APIError
from app.models import AuditLog, Order, User
from app.models.enums import AuditSource
from app.services.cursor import decode_cursor, encode_cursor
from app.services.orders import _day_start, _not_found


@dataclass(frozen=True)
class AuditFilters:
    entity_type: str | None = None
    entity_id: int | None = None
    action: str | None = None
    actor_user_id: int | None = None
    source: AuditSource | None = None
    date_from: date | None = None
    date_to: date | None = None


def list_audit_log(
    db: Session, flt: AuditFilters, limit: int, cursor: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """Newest first (created_at DESC, id DESC), keyset-paginated."""
    if flt.date_from and flt.date_to and flt.date_from > flt.date_to:
        raise APIError(
            422,
            "invalid_date_range",
            "date_from must be on or before date_to.",
            hint="Both dates are inclusive whole UTC days.",
            details={"date_from": flt.date_from.isoformat(), "date_to": flt.date_to.isoformat()},
        )
    q = select(
        AuditLog.id,
        AuditLog.created_at,
        AuditLog.action,
        AuditLog.entity_type,
        AuditLog.entity_id,
        AuditLog.actor_user_id,
        AuditLog.source,
        AuditLog.request_id,
        AuditLog.payload,
    )
    for col, value in (
        (AuditLog.entity_type, flt.entity_type),
        (AuditLog.entity_id, flt.entity_id),
        (AuditLog.action, flt.action),
        (AuditLog.actor_user_id, flt.actor_user_id),
        (AuditLog.source, flt.source.value if flt.source else None),
    ):
        if value is not None:
            q = q.where(col == value)
    if flt.date_from is not None:
        q = q.where(AuditLog.created_at >= _day_start(flt.date_from))
    if flt.date_to is not None:
        q = q.where(AuditLog.created_at < _day_start(flt.date_to + timedelta(days=1)))
    if cursor is not None:
        q = q.where(tuple_(AuditLog.created_at, AuditLog.id) < tuple_(*decode_cursor(cursor)))
    q = q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit + 1)
    rows = [dict(r._mapping) for r in db.execute(q)]
    if len(rows) > limit:
        rows = rows[:limit]
        return rows, encode_cursor(rows[-1]["created_at"], rows[-1]["id"])
    return rows, None


def order_history(
    db: Session, order_id: int, limit: int, cursor: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """The order's audit events, oldest first, keyset-paginated (index on
    entity_type, entity_id, created_at, id). token_id is dropped from details."""
    if db.scalar(select(Order.id).where(Order.id == order_id)) is None:
        raise _not_found(order_id)
    q = (
        select(
            AuditLog.id,
            AuditLog.created_at,
            AuditLog.action,
            AuditLog.actor_user_id,
            User.role.label("actor_role"),
            AuditLog.source,
            AuditLog.request_id,
            AuditLog.payload,
        )
        .outerjoin(User, User.id == AuditLog.actor_user_id)
        .where(AuditLog.entity_type == "order", AuditLog.entity_id == order_id)
    )
    if cursor is not None:
        q = q.where(tuple_(AuditLog.created_at, AuditLog.id) > tuple_(*decode_cursor(cursor)))
    q = q.order_by(AuditLog.created_at, AuditLog.id).limit(limit + 1)
    rows = []
    for r in db.execute(q):
        row = dict(r._mapping)
        payload = row.pop("payload") or {}
        row["details"] = {k: v for k, v in payload.items() if k != "token_id"}
        rows.append(row)
    if len(rows) > limit:
        rows = rows[:limit]
        return rows, encode_cursor(rows[-1]["created_at"], rows[-1]["id"])
    return rows, None
