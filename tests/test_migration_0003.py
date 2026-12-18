"""Migration 0003: refunds.shipping_refund_cents (shipping + its VAT returned by a refund)."""

from alembic import command
from sqlalchemy import Engine, inspect
from sqlalchemy.orm import Session

from tests import factories as f
from tests.test_constraints import assert_violates

CHECKS = {
    "ck_refunds_shipping_refund_cents_non_negative",
    "ck_refunds_shipping_refund_within_amount",
}


def _column(engine: Engine):
    return next(
        (c for c in inspect(engine).get_columns("refunds") if c["name"] == "shipping_refund_cents"),
        None,
    )


def _checks(engine: Engine) -> set[str]:
    return {c["name"] for c in inspect(engine).get_check_constraints("refunds")}


def test_shipping_refund_column_shape(engine: Engine):
    col = _column(engine)
    assert col is not None
    assert col["nullable"] is False
    assert str(col["type"]) == "BIGINT"
    assert col["default"] == "0"
    assert _checks(engine) >= CHECKS


def test_shipping_refund_defaults_to_zero(db_session: Session):
    refund = f.make_refund(db_session)
    db_session.refresh(refund)
    assert refund.shipping_refund_cents == 0


def test_shipping_refund_must_be_non_negative(db_session: Session):
    assert_violates(
        db_session,
        "ck_refunds_shipping_refund_cents_non_negative",
        lambda: f.make_refund(db_session, shipping_refund_cents=-1),
    )


def test_shipping_refund_within_amount(db_session: Session):
    assert_violates(
        db_session,
        "ck_refunds_shipping_refund_within_amount",
        lambda: f.make_refund(db_session, amount_cents=100, shipping_refund_cents=101),
    )


def test_downgrade_0003_drops_column(engine: Engine, alembic_config):
    command.downgrade(alembic_config, "0002")
    try:
        assert _column(engine) is None
        assert not (CHECKS & _checks(engine))
    finally:
        command.upgrade(alembic_config, "head")
    assert _column(engine) is not None
    assert _checks(engine) >= CHECKS
