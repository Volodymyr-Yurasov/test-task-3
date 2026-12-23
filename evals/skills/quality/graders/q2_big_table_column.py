"""Hidden grader for q2-big-table-column (model side). Copied into the finished run as
tests/test_zz_eval_grader.py. The migration itself (backfill, downgrade, re-run, lock
safety) is graded by commands in quality/run.py on the run's own database."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.models import Order
from tests.factories import make_order


def test_grade_model_column():
    col = Order.__table__.c.get("channel")
    assert col is not None, "Order has no channel column"
    assert col.nullable is False


def test_grade_model_values_enforced_by_db(db_session):
    order = make_order(db_session)
    db_session.flush()
    for value in ("web", "phone", "marketplace"):
        db_session.execute(
            text("UPDATE orders SET channel = :v WHERE id = :id"), {"v": value, "id": order.id}
        )
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE orders SET channel = 'fax' WHERE id = :id"), {"id": order.id}
        )
    with pytest.raises(DBAPIError), db_session.begin_nested():
        db_session.execute(
            text("UPDATE orders SET channel = NULL WHERE id = :id"), {"id": order.id}
        )
