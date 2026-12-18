from datetime import UTC, datetime

import pytest

from app.security.tokens import generate_token
from tests.factories import make_api_token, make_user


def assert_401(resp):
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"
    assert resp.json()["error"]["code"] == "unauthorized"


def test_no_header(client):
    assert_401(client.get("/api/v1/me"))


@pytest.mark.parametrize("value", ["Basic abc", "Token abc", "Bearer", "Bearer ", "abc", ""])
def test_bad_header_forms(client, value):
    assert_401(client.get("/api/v1/me", headers={"Authorization": value}))


def test_unknown_token(client):
    assert_401(client.get("/api/v1/me", headers={"Authorization": f"Bearer {generate_token()}"}))


def test_scheme_case_insensitive(app, db_session, client):
    plaintext = generate_token()
    make_api_token(db_session, plaintext=plaintext)
    resp = client.get("/api/v1/me", headers={"Authorization": f"bEaReR {plaintext}"})
    assert resp.status_code == 200


def test_valid_token_me(as_support):
    resp = as_support.get("/api/v1/me")
    assert resp.status_code == 200
    u = as_support.user
    assert resp.json() == {
        "id": u.id,
        "email": u.email,
        "full_name": u.full_name,
        "role": "support",
    }


@pytest.mark.parametrize("fixture", ["as_manager", "as_support", "as_analyst"])
def test_me_any_role(request, fixture):
    c = request.getfixturevalue(fixture)
    assert c.get("/api/v1/me").json()["role"] == fixture.removeprefix("as_")


def test_last_used_at_updated(as_manager, db_session):
    from sqlalchemy import select

    from app.models import ApiToken

    row = db_session.scalars(select(ApiToken).where(ApiToken.user_id == as_manager.user.id)).one()
    assert row.last_used_at is None
    assert as_manager.get("/api/v1/me").status_code == 200
    db_session.refresh(row)
    assert row.last_used_at is not None
    assert (datetime.now(UTC) - row.last_used_at).total_seconds() < 60


def test_revoked_token_and_inactive_user(client, db_session):
    p1, p2, p3 = generate_token(), generate_token(), generate_token()
    make_api_token(db_session, plaintext=p1, revoked_at=datetime.now(UTC))
    make_api_token(db_session, user=make_user(db_session, is_active=False), plaintext=p2)
    responses = [
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {p}"}) for p in (p1, p2, p3)
    ]
    for r in responses:
        assert_401(r)
    assert responses[0].json() == responses[1].json() == responses[2].json()
    assert responses[0].content == responses[1].content == responses[2].content


def test_revoked_does_not_touch_last_used(client, db_session):
    p = generate_token()
    tok = make_api_token(db_session, plaintext=p, revoked_at=datetime.now(UTC))
    client.get("/api/v1/me", headers={"Authorization": f"Bearer {p}"})
    db_session.refresh(tok)
    assert tok.last_used_at is None


def test_failure_reasons_logged_distinctly(client, db_session, caplog):
    p = generate_token()
    make_api_token(db_session, plaintext=p, revoked_at=datetime.now(UTC))
    with caplog.at_level("INFO", logger="deskapi.auth"):
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {p}"})
        client.get("/api/v1/me", headers={"Authorization": f"Bearer {generate_token()}"})
        client.get("/api/v1/me")
    text = caplog.text
    assert "revoked" in text and "unknown" in text and "missing" in text
    assert p not in text


def _token_row(db_session, user):
    from sqlalchemy import select

    from app.models import ApiToken

    return db_session.scalars(select(ApiToken).where(ApiToken.user_id == user.id)).one()


def test_last_used_at_throttled_within_5_minutes(as_manager, db_session):
    row = _token_row(db_session, as_manager.user)
    assert as_manager.get("/api/v1/me").status_code == 200
    db_session.refresh(row)
    first = row.last_used_at
    assert first is not None
    assert as_manager.get("/api/v1/me").status_code == 200
    db_session.refresh(row)
    assert row.last_used_at == first  # second call within 5 min: no write


def test_last_used_at_recent_value_not_overwritten(as_manager, db_session):
    from datetime import timedelta

    row = _token_row(db_session, as_manager.user)
    recent = datetime.now(UTC) - timedelta(minutes=1)
    row.last_used_at = recent
    db_session.flush()
    as_manager.get("/api/v1/me")
    db_session.refresh(row)
    assert row.last_used_at == recent


def test_last_used_at_stale_value_updated(as_manager, db_session):
    from datetime import timedelta

    row = _token_row(db_session, as_manager.user)
    stale = datetime.now(UTC) - timedelta(minutes=10)
    row.last_used_at = stale
    db_session.flush()
    as_manager.get("/api/v1/me")
    db_session.refresh(row)
    assert row.last_used_at > stale + timedelta(minutes=5)


@pytest.fixture
def sql_log(db_session):
    from sqlalchemy import event

    statements: list[str] = []
    bind = db_session.get_bind()

    def _record(conn, cursor, statement, *a):
        statements.append(statement)

    event.listen(bind, "before_cursor_execute", _record)
    yield statements
    event.remove(bind, "before_cursor_execute", _record)


MALFORMED = [
    "nope",
    "dk_short",
    "dk_" + "a" * 42,  # one too short
    "dk_" + "a" * 44,  # one too long
    "xx_" + "a" * 43,  # wrong prefix
    "dk_" + "a" * 42 + "!",  # bad character
    "dk_" + "a" * 43 + " x",  # trailing junk
    "dk_" + "a" * 200_000,  # 200 KB
]


@pytest.mark.parametrize("token", MALFORMED)
def test_malformed_token_401_without_db(client, sql_log, token, caplog):
    with caplog.at_level("INFO", logger="deskapi.auth"):
        resp = client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})
    assert_401(resp)
    assert sql_log == []
    assert "malformed token" in caplog.text
    assert token not in caplog.text


def test_well_formed_unknown_token_does_hit_db(client, sql_log):
    assert_401(client.get("/api/v1/me", headers={"Authorization": f"Bearer {generate_token()}"}))
    assert sql_log


def test_malformed_body_same_as_unknown(client):
    a = client.get("/api/v1/me", headers={"Authorization": "Bearer nope"})
    b = client.get("/api/v1/me", headers={"Authorization": f"Bearer {generate_token()}"})
    assert a.json() == b.json()


def test_token_and_user_loaded_in_one_query(as_manager, sql_log, db_session):
    db_session.expunge_all()  # force a cold identity map so a lazy load would show up
    sql_log.clear()
    assert as_manager.get("/api/v1/me").status_code == 200
    selects = [s for s in sql_log if s.lstrip().upper().startswith("SELECT")]
    assert len(selects) == 1
    assert "api_tokens" in selects[0] and "users" in selects[0]
