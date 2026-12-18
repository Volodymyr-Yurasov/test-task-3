"""Migration 0004: orders.refunded_cents, the DB-level guard against over-refunding."""

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Order
from app.models.enums import RefundStatus
from tests import factories as f

CHECKS = {"ck_orders_refunded_cents_non_negative", "ck_orders_refunded_cents_within_total"}


def _column(engine: Engine):
    cols = inspect(engine).get_columns("orders")
    return next((c for c in cols if c["name"] == "refunded_cents"), None)


def _validated(engine: Engine) -> dict[str, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, convalidated FROM pg_constraint "
                "WHERE conrelid = 'orders'::regclass AND contype = 'c'"
            )
        )
        return {name: ok for name, ok in rows if name in CHECKS}


def test_refunded_cents_column_and_validated_checks(engine: Engine):
    col = _column(engine)
    assert col is not None and col["nullable"] is False
    assert str(col["type"]) == "BIGINT" and col["default"] == "0"
    assert _validated(engine) == dict.fromkeys(CHECKS, True)  # NOT VALID, then VALIDATE


@pytest.mark.parametrize(
    "value,constraint",
    [
        (lambda o: o.total_cents + 1, "ck_orders_refunded_cents_within_total"),
        (lambda o: -1, "ck_orders_refunded_cents_non_negative"),
    ],
)
def test_db_rejects_bad_refunded_cents(db_session: Session, value, constraint):
    order = f.make_paid_order(db_session)
    with pytest.raises(IntegrityError) as exc_info:
        db_session.execute(
            update(Order).where(Order.id == order.id).values(refunded_cents=value(order))
        )
    assert exc_info.value.orig.diag.constraint_name == constraint
    db_session.rollback()


def test_refunded_cents_up_to_total_allowed(db_session: Session):
    order = f.make_paid_order(db_session)
    db_session.execute(
        update(Order).where(Order.id == order.id).values(refunded_cents=order.total_cents)
    )


def test_upgrade_backfills_from_succeeded_refunds(committed_db, alembic_config, engine):
    with committed_db() as s:
        a, b, c = f.make_paid_order(s), f.make_paid_order(s), f.make_paid_order(s)
        f.make_refund(s, payment=a.payments[0], amount_cents=100)
        f.make_refund(s, payment=a.payments[0], amount_cents=250)
        f.make_refund(s, payment=b.payments[0], amount_cents=70, status=RefundStatus.FAILED)
        s.commit()
        ids = a.id, b.id, c.id
    command.downgrade(alembic_config, "0003")
    try:
        assert _column(engine) is None
        assert _validated(engine) == {}
    finally:
        command.upgrade(alembic_config, "head")
    with engine.connect() as conn:
        got = dict(
            conn.execute(
                text("SELECT id, refunded_cents FROM orders WHERE id = ANY(:ids)"),
                {"ids": list(ids)},
            ).all()
        )
    assert got == {ids[0]: 350, ids[1]: 0, ids[2]: 0}
    assert _validated(engine) == dict.fromkeys(CHECKS, True)
