"""Migration 0005: order_items.refunded_quantity, the DB-level guard per line."""

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import OrderItem
from app.models.enums import RefundStatus
from tests import factories as f

CHECKS = {
    "ck_order_items_refunded_quantity_non_negative",
    "ck_order_items_refunded_quantity_within_quantity",
}


def _column(engine: Engine):
    cols = inspect(engine).get_columns("order_items")
    return next((c for c in cols if c["name"] == "refunded_quantity"), None)


def _validated(engine: Engine) -> dict[str, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, convalidated FROM pg_constraint "
                "WHERE conrelid = 'order_items'::regclass AND contype = 'c'"
            )
        )
        return {name: ok for name, ok in rows if name in CHECKS}


def test_refunded_quantity_column_and_validated_checks(engine: Engine):
    col = _column(engine)
    assert col is not None and col["nullable"] is False
    assert str(col["type"]) == "INTEGER" and col["default"] == "0"
    assert _validated(engine) == dict.fromkeys(CHECKS, True)


@pytest.mark.parametrize(
    "value,constraint",
    [
        (lambda i: i.quantity + 1, "ck_order_items_refunded_quantity_within_quantity"),
        (lambda i: -1, "ck_order_items_refunded_quantity_non_negative"),
    ],
)
def test_db_rejects_bad_refunded_quantity(db_session: Session, value, constraint):
    item = f.make_paid_order(db_session).items[0]
    with pytest.raises(IntegrityError) as exc_info:
        db_session.execute(
            update(OrderItem).where(OrderItem.id == item.id).values(refunded_quantity=value(item))
        )
    assert exc_info.value.orig.diag.constraint_name == constraint
    db_session.rollback()


def test_upgrade_backfills_from_succeeded_refund_items(committed_db, alembic_config, engine):
    with committed_db() as s:
        p1, p2 = f.make_product(s), f.make_product(s)
        order = f.make_paid_order(s, items=[(p1, 3), (p2, 2)])
        a, b = order.items
        f.make_refund(s, payment=order.payments[0], items=[(a, 1)])
        f.make_refund(s, payment=order.payments[0], items=[(a, 1), (b, 1)])
        f.make_refund(s, payment=order.payments[0], items=[(b, 1)], status=RefundStatus.FAILED)
        s.commit()
        ids = a.id, b.id
    command.downgrade(alembic_config, "0004")
    try:
        assert _column(engine) is None and _validated(engine) == {}
    finally:
        command.upgrade(alembic_config, "head")
    with engine.connect() as conn:
        got = dict(
            conn.execute(
                text("SELECT id, refunded_quantity FROM order_items WHERE id = ANY(:ids)"),
                {"ids": list(ids)},
            ).all()
        )
    assert got == {ids[0]: 2, ids[1]: 1}
    assert _validated(engine) == dict.fromkeys(CHECKS, True)
