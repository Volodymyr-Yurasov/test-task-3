"""db_session never lets writes escape its outer transaction, even after commit()."""

from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from tests import factories as f


def test_committed_row_is_invisible_outside_the_test_transaction(
    db_session: Session, engine: Engine
):
    user = f.make_user(db_session, email="isolation-probe@example.com")
    db_session.commit()  # only releases a SAVEPOINT inside the outer transaction
    assert db_session.scalars(select(User).where(User.id == user.id)).one()

    with engine.connect() as other:  # separate connection = separate transaction
        found = other.execute(text("SELECT 1 FROM users WHERE id = :id"), {"id": user.id})
        assert found.first() is None


def test_app_uses_the_test_session(app, db_session: Session):
    gen = app.dependency_overrides[get_db]()
    assert next(gen) is db_session
