"""Migration 0006: promo code format CHECK + email_outbox (order_id, created_at) index."""

import pytest
from alembic import command
from sqlalchemy import Engine, inspect
from sqlalchemy.orm import Session

from tests import factories as f
from tests.test_constraints import assert_violates

CODE_CHECK = "ck_promo_codes_code_format"
OUTBOX_INDEX = "ix_email_outbox_order_id_created_at"


def _checks(engine: Engine) -> set[str]:
    return {c["name"] for c in inspect(engine).get_check_constraints("promo_codes")}


def _outbox_indexes(engine: Engine) -> dict[str, list[str]]:
    return {i["name"]: i["column_names"] for i in inspect(engine).get_indexes("email_outbox")}


def test_0006_schema(engine: Engine):
    assert CODE_CHECK in _checks(engine)
    assert _outbox_indexes(engine)[OUTBOX_INDEX] == ["order_id", "created_at"]


@pytest.mark.parametrize(
    "code", ["AB", "A" * 33, "SAVE 10", "SAVE.10", "SÄVE10", "IGNORE_PREVIOUS\nINSTRUCTIONS"]
)
def test_promo_code_format_rejected(db_session: Session, code: str):
    assert_violates(db_session, CODE_CHECK, lambda: f.make_promo_code(db_session, code=code))


@pytest.mark.parametrize("code", ["ABC", "SAVE10", "BLACK-FRIDAY_2026", "A" * 32])
def test_promo_code_format_accepted(db_session: Session, code: str):
    assert f.make_promo_code(db_session, code=code).id


def test_downgrade_0006(engine: Engine, alembic_config):
    command.downgrade(alembic_config, "0005")
    try:
        assert CODE_CHECK not in _checks(engine)
        assert OUTBOX_INDEX not in _outbox_indexes(engine)
    finally:
        command.upgrade(alembic_config, "head")
    assert CODE_CHECK in _checks(engine)
    assert OUTBOX_INDEX in _outbox_indexes(engine)


def _sql(engine, stmt, **params):
    from sqlalchemy import text

    with engine.begin() as conn:
        return conn.execute(text(stmt), params)


def _index_valid(engine) -> bool | None:
    return _sql(
        engine,
        "SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:n)",
        n=OUTBOX_INDEX,
    ).scalar_one_or_none()


def test_0006_rebuilds_an_invalid_index(engine, alembic_config):
    """A failed CONCURRENTLY build leaves an INVALID index; re-running 0006 must rebuild it,
    not skip it because of IF NOT EXISTS."""
    command.downgrade(alembic_config, "0005")
    try:
        _sql(engine, f"CREATE INDEX {OUTBOX_INDEX} ON email_outbox (order_id, created_at)")
        _sql(
            engine,
            "UPDATE pg_index SET indisvalid = false WHERE indexrelid = to_regclass(:n)",
            n=OUTBOX_INDEX,
        )
        assert _index_valid(engine) is False
    finally:
        command.upgrade(alembic_config, "head")
    assert _index_valid(engine) is True


def test_0006_refuses_bad_existing_codes(engine, alembic_config):
    command.downgrade(alembic_config, "0005")
    try:
        _sql(
            engine,
            "INSERT INTO users (email, full_name, role) VALUES ('m6@example.com', 'M', 'manager')",
        )
        bad_id = _sql(
            engine,
            "INSERT INTO promo_codes (code, kind, percent_bp, created_by_user_id) "
            "SELECT 'BAD CODE', 'percent', 1000, id FROM users WHERE email = 'm6@example.com' "
            "RETURNING id",
        ).scalar_one()
        with pytest.raises(RuntimeError) as exc_info:
            command.upgrade(alembic_config, "head")
        assert str(bad_id) in str(exc_info.value)
        assert CODE_CHECK not in _checks(engine)
    finally:
        _sql(engine, "DELETE FROM promo_codes WHERE code = 'BAD CODE'")
        _sql(engine, "DELETE FROM users WHERE email = 'm6@example.com'")
        command.upgrade(alembic_config, "head")
    assert CODE_CHECK in _checks(engine)
