"""0004 / 0005 are safe to re-run: inconsistent data fails clearly before any DDL, and a
half-applied migration (column / NOT VALID check already there) completes on retry."""

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import text

from tests import factories as f


def _sql(engine, stmt, **params):
    with engine.begin() as conn:
        return conn.execute(text(stmt), params)


def _head(alembic_config) -> str:
    return ScriptDirectory.from_config(alembic_config).get_current_head()


def _version(engine) -> str:
    return _sql(engine, "SELECT version_num FROM alembic_version").scalar_one()


def _has_column(engine, table, column) -> bool:
    return (
        _sql(
            engine,
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = :t AND column_name = :c",
            t=table,
            c=column,
        ).scalar_one()
        == 1
    )


def _validated(engine, table) -> dict[str, bool]:
    rows = _sql(
        engine,
        "SELECT conname, convalidated FROM pg_constraint "
        "WHERE conrelid = CAST(:t AS regclass) AND contype = 'c' AND conname LIKE '%refunded%'",
        t=table,
    )
    return dict(rows.all())


def _paid_with_refund(committed_db, qty=2):
    with committed_db() as s:
        order = f.make_paid_order(s, items=[(f.make_product(s), qty)])
        refund = f.make_refund(s, payment=order.payments[0], items=[(order.items[0], 1)])
        s.commit()
        return order.id, order.total_cents, order.items[0].id, refund.id


def test_0004_inconsistent_refunds_fail_clearly_then_rerun(committed_db, alembic_config, engine):
    order_id, total, _, refund_id = _paid_with_refund(committed_db)
    command.downgrade(alembic_config, "0003")
    _sql(engine, "UPDATE refunds SET amount_cents = :a WHERE id = :id", a=total + 1, id=refund_id)
    try:
        with pytest.raises(RuntimeError) as exc_info:
            command.upgrade(alembic_config, "head")
        msg = str(exc_info.value)
        assert "refunded_cents" in msg and str(order_id) in msg and "1 order" in msg
        assert _version(engine) == "0003"
        assert not _has_column(engine, "orders", "refunded_cents")  # failed before any DDL
    finally:
        _sql(engine, "UPDATE refunds SET amount_cents = 1 WHERE id = :id", id=refund_id)
        command.upgrade(alembic_config, "head")
    assert _version(engine) == _head(alembic_config)
    assert _sql(engine, "SELECT refunded_cents FROM orders WHERE id = :id", id=order_id)\
        .scalar_one() == 1  # fmt: skip


def test_0005_inconsistent_refund_items_fail_clearly_then_rerun(
    committed_db, alembic_config, engine
):
    _, _, item_id, refund_id = _paid_with_refund(committed_db, qty=2)
    command.downgrade(alembic_config, "0004")
    _sql(engine, "UPDATE refund_items SET quantity = 3 WHERE refund_id = :id", id=refund_id)
    try:
        with pytest.raises(RuntimeError) as exc_info:
            command.upgrade(alembic_config, "head")
        msg = str(exc_info.value)
        assert "refunded_quantity" in msg and str(item_id) in msg
        assert _version(engine) == "0004"
        assert not _has_column(engine, "order_items", "refunded_quantity")
    finally:
        _sql(engine, "UPDATE refund_items SET quantity = 1 WHERE refund_id = :id", id=refund_id)
        command.upgrade(alembic_config, "head")
    assert _sql(engine, "SELECT refunded_quantity FROM order_items WHERE id = :id", id=item_id)\
        .scalar_one() == 1  # fmt: skip


@pytest.mark.parametrize(
    "target,table,ddl",
    [
        (
            "0003",
            "orders",
            [
                "ALTER TABLE orders ADD COLUMN refunded_cents BIGINT NOT NULL DEFAULT 0",
                "ALTER TABLE orders ADD CONSTRAINT ck_orders_refunded_cents_non_negative "
                "CHECK (refunded_cents >= 0) NOT VALID",
            ],
        ),
        (
            "0004",
            "order_items",
            [
                "ALTER TABLE order_items ADD COLUMN refunded_quantity INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE order_items ADD CONSTRAINT "
                "ck_order_items_refunded_quantity_within_quantity "
                "CHECK (refunded_quantity <= quantity) NOT VALID",
            ],
        ),
    ],
)
def test_rerun_after_half_applied_migration(
    committed_db, alembic_config, engine, target, table, ddl
):
    _paid_with_refund(committed_db)
    command.downgrade(alembic_config, target)
    for stmt in ddl:  # the state a failure after steps 1-2 leaves behind
        _sql(engine, stmt)
    command.upgrade(alembic_config, "head")
    assert _version(engine) == _head(alembic_config)
    checks = _validated(engine, table)
    assert len(checks) == 2 and all(checks.values()), checks
