"""TEMPLATE for tests/test_migration_000N.py (copy, rename, replace every TODO).

Named *_template.py so pytest does not collect it here. Fixtures come from tests/conftest.py:
`engine` (migrated to head once per session), `db_session` (rolled back), `committed_db`
(real commits, truncated afterwards), `alembic_config` (bound to the test database).
"""

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Order  # TODO: the model of the table
from tests import factories as f

PREVIOUS = "0006"  # TODO: down_revision of the migration under test
TABLE, COLUMN = "orders", "example_cents"  # TODO
CHECKS = {"ck_orders_example_cents_non_negative"}  # TODO: full constraint names


def _column(engine: Engine):
    return next((c for c in inspect(engine).get_columns(TABLE) if c["name"] == COLUMN), None)


def _validated(engine: Engine) -> dict[str, bool]:
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT conname, convalidated FROM pg_constraint "
                "WHERE conrelid = CAST(:t AS regclass) AND contype = 'c'"
            ),
            {"t": TABLE},
        )
        return {name: ok for name, ok in rows if name in CHECKS}


def test_schema_after_upgrade(engine: Engine):
    col = _column(engine)
    assert col is not None and col["nullable"] is False and col["default"] == "0"
    assert _validated(engine) == dict.fromkeys(CHECKS, True)  # VALIDATE ran


def test_db_rejects_bad_value(db_session: Session):
    order = f.make_paid_order(db_session)
    with pytest.raises(IntegrityError) as exc_info:
        db_session.execute(update(Order).where(Order.id == order.id).values(example_cents=-1))
    assert exc_info.value.orig.diag.constraint_name in CHECKS
    db_session.rollback()


def test_backfill_then_downgrade_and_upgrade_again(committed_db, alembic_config, engine):
    with committed_db() as s:
        order = f.make_paid_order(s)  # TODO: rows that exercise the backfill
        s.commit()
        order_id, expected = order.id, order.total_cents  # TODO: the value it must get
    command.downgrade(alembic_config, PREVIOUS)
    try:
        assert _column(engine) is None and _validated(engine) == {}
    finally:
        command.upgrade(alembic_config, "head")  # runs the backfill on the rows above
    with engine.connect() as conn:
        got = conn.execute(
            text(f"SELECT {COLUMN} FROM {TABLE} WHERE id = :id"), {"id": order_id}
        ).scalar_one()
    assert got == expected
