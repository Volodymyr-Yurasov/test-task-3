import re
import uuid

import pytest


@pytest.mark.parametrize("rid", ["abc-123_X.y", "a", "x" * 128])
def test_valid_request_id_echoed(probe_app, as_manager, rid):
    resp = as_manager.get("/_probe/context", headers={"X-Request-ID": rid})
    assert resp.headers["x-request-id"] == rid
    assert resp.json()["request_id"] == rid


@pytest.mark.parametrize("rid", [None, "", "x" * 129, "has space", "bad/slash", "semi;colon"])
def test_invalid_or_missing_request_id_generated(probe_app, as_manager, rid):
    headers = {} if rid is None else {"X-Request-ID": rid}
    resp = as_manager.get("/_probe/context", headers=headers)
    generated = resp.headers["x-request-id"]
    assert str(uuid.UUID(generated)) == generated
    assert resp.json()["request_id"] == generated


def test_request_id_on_error_responses(client):
    resp = client.get("/api/v1/me", headers={"X-Request-ID": "rid-1"})
    assert resp.status_code == 401
    assert resp.headers["x-request-id"] == "rid-1"
    assert client.get("/nope").headers["x-request-id"]


@pytest.mark.parametrize(
    "value,expected",
    [(None, "api"), ("api", "api"), ("API", "api"), ("mcp", "mcp"), ("MCP", "mcp")],
)
def test_client_header(probe_app, as_manager, value, expected):
    headers = {} if value is None else {"X-DeskAPI-Client": value}
    resp = as_manager.get("/_probe/context", headers=headers)
    assert resp.status_code == 200
    assert resp.json()["source"] == expected
    assert resp.json()["user_id"] == as_manager.user.id


@pytest.mark.parametrize("value", ["web", "", "mcp2"])
def test_bogus_client_header(probe_client, value):
    resp = probe_client.get("/health", headers={"X-DeskAPI-Client": value})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_client_header"
    assert re.fullmatch(r"[0-9a-f-]{36}", resp.headers["x-request-id"])


def test_context_has_token_id(probe_app, as_manager, db_session):
    from sqlalchemy import select

    from app.models import ApiToken

    row = db_session.scalars(select(ApiToken).where(ApiToken.user_id == as_manager.user.id)).one()
    assert as_manager.get("/_probe/context").json()["token_id"] == row.id


def test_error_while_parsing_client_header_still_has_request_id(probe_client, monkeypatch):
    import app.context as ctx_mod

    def boom(value):
        raise RuntimeError("parse exploded")

    monkeypatch.setattr(ctx_mod, "parse_source", boom)
    resp = probe_client.get("/health", headers={"X-Request-ID": "rid-parse"})
    assert resp.status_code == 500
    assert resp.json()["error"]["details"] == {"request_id": "rid-parse"}
    assert resp.headers["x-request-id"] == "rid-parse"
