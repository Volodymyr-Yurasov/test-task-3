"""Migration 0002: one active token name per user, order number sequence."""

from datetime import UTC, datetime

import pytest
from alembic import command
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import cli
from tests import factories as f

ACTIVE_NAME_INDEX = "uq_api_tokens_user_id_name_active"


def _index(engine: Engine, name: str):
    return next((i for i in inspect(engine).get_indexes("api_tokens") if i["name"] == name), None)


def _sequence_exists(engine: Engine) -> bool:
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT to_regclass('public.order_number_seq') IS NOT NULL")
        ).scalar_one()


def test_active_token_name_index_is_partial_and_unique(engine: Engine):
    ix = _index(engine, ACTIVE_NAME_INDEX)
    assert ix is not None
    assert ix["unique"] is True
    assert ix["column_names"] == ["user_id", "name"]
    assert "revoked_at IS NULL" in ix["dialect_options"]["postgresql_where"]


def test_duplicate_active_token_name_rejected(db_session: Session):
    user = f.make_user(db_session)
    f.make_api_token(db_session, user=user, name="laptop")
    with pytest.raises(IntegrityError) as exc_info:
        f.make_api_token(db_session, user=user, name="laptop")
    assert exc_info.value.orig.diag.constraint_name == ACTIVE_NAME_INDEX


def test_token_name_reusable_after_revoke_and_across_users(db_session: Session):
    user = f.make_user(db_session)
    f.make_api_token(db_session, user=user, name="laptop", revoked_at=datetime.now(UTC))
    f.make_api_token(db_session, user=user, name="laptop")  # revoked one does not count
    f.make_api_token(db_session, name="laptop")  # another user


def test_order_number_sequence_exists(engine: Engine):
    assert _sequence_exists(engine)
    with engine.connect() as conn:
        a = conn.execute(text("SELECT nextval('order_number_seq')")).scalar_one()
        b = conn.execute(text("SELECT nextval('order_number_seq')")).scalar_one()
    assert b > a >= 1


def test_downgrade_0002_removes_index_and_sequence(engine: Engine, alembic_config):
    command.downgrade(alembic_config, "0001")
    try:
        assert _index(engine, ACTIVE_NAME_INDEX) is None
        assert not _sequence_exists(engine)
    finally:
        command.upgrade(alembic_config, "head")
    assert _index(engine, ACTIVE_NAME_INDEX) is not None
    assert _sequence_exists(engine)


# --- create-token CLI -------------------------------------------------------------------


def _create_user(db, email="t@example.com"):
    assert (
        cli.main(["create-user", "--email", email, "--name", "T", "--role", "support"], session=db)
        == 0
    )


def test_create_token_refuses_duplicate_active_name(db_session, capsys):
    _create_user(db_session)
    args = ["create-token", "--email", "t@example.com", "--name", "laptop"]
    assert cli.main(args, session=db_session) == 0
    capsys.readouterr()
    assert cli.main(args, session=db_session) == 1
    captured = capsys.readouterr()
    assert "already has an active token named 'laptop'" in captured.err
    assert captured.out == ""  # no token printed


def test_create_token_name_reusable_after_revoke(db_session, capsys):
    _create_user(db_session)
    args = ["create-token", "--email", "t@example.com", "--name", "laptop"]
    assert cli.main(args, session=db_session) == 0
    revoke = ["revoke-token", "--email", "t@example.com", "--name", "laptop"]
    assert cli.main(revoke, session=db_session) == 0
    capsys.readouterr()
    assert cli.main(args, session=db_session) == 0
    assert capsys.readouterr().out.strip().startswith("dk_")


def test_reupgrade_continues_order_numbers_after_existing_orders(committed_db, alembic_config):
    """Downgrade + upgrade recreates the sequence; it must start after the highest DA- number."""
    with committed_db() as s:
        f.make_order(s)  # from the sequence
        f.make_order(s, number="DA-000500")
        f.make_order(s, number="LEGACY-999999")  # not a DA- number: ignored
        s.commit()
    command.downgrade(alembic_config, "0001")
    command.upgrade(alembic_config, "head")
    with committed_db() as s:
        order = f.make_order(s)
        s.commit()
        assert order.number == "DA-000501"


def test_upgrade_on_empty_orders_starts_at_one(committed_db, alembic_config):
    command.downgrade(alembic_config, "0001")
    command.upgrade(alembic_config, "head")
    with committed_db() as s:
        assert f.make_order(s).number == "DA-000001"
        s.commit()
