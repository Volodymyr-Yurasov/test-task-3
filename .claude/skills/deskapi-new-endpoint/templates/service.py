"""TEMPLATE -> app/services/<area>.py. Business rules live here, not in the router.

- Errors: APIError(status, code, message, hint=..., details=...) -> {"error": {...}}.
- Writes: one transaction; audit.record(db, ctx, ...) inside it; commit once; rollback on any
  error. Lock the row you decide on (lock_order) when two requests could race.
- Lists: keyset pagination (limit + 1 rows, next_cursor), never OFFSET.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.errors import APIError
from app.models import Order, OrderNote  # OrderNote: the model your migration adds
from app.schemas.notes import NoteCreate
from app.services import audit
from app.services.cursor import decode_id_cursor, encode_id_cursor
from app.services.orders import _not_found, lock_order

MAX_NOTES_PER_ORDER = 100


def create_note(db: Session, ctx: RequestContext, order_id: int, data: NoteCreate) -> OrderNote:
    try:
        order = lock_order(db, order_id)  # 404 order_not_found; serialises racing writers
        count = db.scalar(select(func.count()).where(OrderNote.order_id == order.id))
        if count >= MAX_NOTES_PER_ORDER:
            raise APIError(
                409,
                "too_many_notes",
                f"Order {order.number} already has {MAX_NOTES_PER_ORDER} notes.",
                hint="Notes are kept for audit; summarise in a new order instead.",
                details={"order_id": order.id, "limit": MAX_NOTES_PER_ORDER},
            )
        note = OrderNote(order_id=order.id, text=data.text, created_by_user_id=ctx.user.id)
        db.add(note)
        db.flush()  # assigns note.id for the audit row
        # Payload: ids and facts, never customer free text or secrets.
        audit.record(db, ctx, "order_note.created", "order", order.id, {"note_id": note.id})
        db.commit()
    except Exception:
        db.rollback()
        raise
    db.refresh(note)
    return note


def list_notes(
    db: Session, order_id: int, limit: int, cursor: str | None
) -> tuple[list[OrderNote], str | None]:
    if db.scalar(select(Order.id).where(Order.id == order_id)) is None:  # no row load
        raise _not_found(order_id)
    q = select(OrderNote).where(OrderNote.order_id == order_id)
    if cursor is not None:
        q = q.where(OrderNote.id > decode_id_cursor(cursor))  # 400 invalid_cursor if forged
    rows = list(db.scalars(q.order_by(OrderNote.id).limit(limit + 1)))
    if len(rows) > limit:
        rows = rows[:limit]
        return rows, encode_id_cursor(rows[-1].id)
    return rows, None
