"""TEMPLATE -> tests/test_<area>_api.py. Fixtures: see the deskapi-testing skill.

Also add one MATRIX row per route in tests/test_permissions_matrix.py, e.g.:

    def _note(db):
        return f"/api/v1/orders/{make_paid_order(db).id}/notes", {"json": {"text": "Matrix"}}

    Call("POST", "/api/v1/orders/{order_id}/notes", STAFF, 201, _note),
    Call("GET", "/api/v1/orders/{order_id}/notes", ALL, 200, _order("/notes")),

The matrix test calls every route as every role; the tests here cover behaviour.
"""

import pytest
from sqlalchemy import select

from app.models import AuditLog
from app.services import notes as service
from tests import factories as f


def _url(order_id: int) -> str:
    return f"/api/v1/orders/{order_id}/notes"


def test_create_note(as_support, db_session):
    order = f.make_paid_order(db_session)
    resp = as_support.post(_url(order.id), json={"text": "Customer called"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert (body["order_id"], body["text"]) == (order.id, "Customer called")
    assert body["created_by_user_id"] == as_support.user.id
    assert set(body) == {"id", "order_id", "text", "created_by_user_id", "created_at"}


def test_create_note_is_audited_with_source(as_support, db_session):
    order = f.make_paid_order(db_session)
    as_support.post(_url(order.id), json={"text": "x"}, headers={"X-DeskAPI-Client": "mcp"})
    row = db_session.scalars(select(AuditLog).where(AuditLog.action == "order_note.created")).one()
    assert (row.entity_type, row.entity_id, row.source) == ("order", order.id, "mcp")
    assert row.actor_user_id == as_support.user.id


@pytest.mark.parametrize("method", ["post", "get"])
def test_unknown_order_is_404(as_support, method):
    kw = {"json": {"text": "x"}} if method == "post" else {}
    resp = getattr(as_support, method)(_url(999_999), **kw)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "order_not_found"


def test_note_limit_is_409(as_support, db_session, monkeypatch):
    monkeypatch.setattr(service, "MAX_NOTES_PER_ORDER", 1)
    order = f.make_paid_order(db_session)
    assert as_support.post(_url(order.id), json={"text": "first"}).status_code == 201
    resp = as_support.post(_url(order.id), json={"text": "second"})
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "too_many_notes"


@pytest.mark.parametrize(
    "body",
    [{}, {"text": ""}, {"text": "x" * 2001}, {"text": "a\x00b"}, {"text": "x", "extra": 1}],
)
def test_invalid_body_is_422(as_support, db_session, body):
    order = f.make_paid_order(db_session)
    assert as_support.post(_url(order.id), json=body).status_code == 422


@pytest.mark.parametrize("order_id", ["0", "-1", str(2**63), "abc"])
def test_bad_path_id_is_422(as_support, order_id):
    assert as_support.get(f"/api/v1/orders/{order_id}/notes").status_code == 422


def test_list_paginates(as_analyst, as_support, db_session):
    order = f.make_paid_order(db_session)
    for i in range(3):
        as_support.post(_url(order.id), json={"text": f"n{i}"})
    first = as_analyst.get(_url(order.id), params={"limit": 2}).json()
    assert [n["text"] for n in first["items"]] == ["n0", "n1"] and first["next_cursor"]
    rest = as_analyst.get(_url(order.id), params={"limit": 2, "cursor": first["next_cursor"]})
    assert [n["text"] for n in rest.json()["items"]] == ["n2"]
    assert rest.json()["next_cursor"] is None


def test_forged_cursor_is_400(as_analyst, db_session):
    order = f.make_paid_order(db_session)
    resp = as_analyst.get(_url(order.id), params={"cursor": "not-a-cursor"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_cursor"
