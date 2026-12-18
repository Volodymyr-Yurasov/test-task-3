"""GET /audit-log (analyst, manager) and GET /orders/{id}/history (any role)."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models.enums import AuditSource, UserRole
from tests import factories as f

T0 = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def audit(db, at, **kw):
    row = f.make_audit_log(db, **kw)
    row.created_at = at
    db.flush()
    return row


@pytest.fixture
def trail(db_session):
    manager = f.make_user(db_session, role=UserRole.MANAGER)
    order = f.make_order(db_session)
    other = f.make_order(db_session)
    rows = [
        audit(db_session, T0, action="order.created", entity_id=order.id, actor=manager),
        audit(
            db_session,
            T0 + timedelta(minutes=1),
            action="payment.succeeded",
            entity_id=order.id,
            actor=manager,
            source=AuditSource.MCP,
            payload={"payment_id": 7, "token_id": 3},
        ),
        audit(db_session, T0 + timedelta(minutes=2), action="order.created", entity_id=other.id),
        audit(
            db_session,
            T0 + timedelta(days=2),
            action="reservation.expired",
            entity_type="reservation",
            entity_id=99,
            source=AuditSource.SYSTEM,
        ),
    ]
    return manager, order, other, rows


# --- /audit-log -----------------------------------------------------------------------------


def _ids(client, **params):
    resp = client.get("/api/v1/audit-log", params={"limit": 100, **params})
    assert resp.status_code == 200, resp.text
    return [r["id"] for r in resp.json()["items"]]


def test_audit_log_newest_first_with_filters(as_analyst, trail):
    manager, order, other, rows = trail
    assert _ids(as_analyst) == [r.id for r in reversed(rows)]
    assert _ids(as_analyst, entity_type="order", entity_id=order.id) == [rows[1].id, rows[0].id]
    assert _ids(as_analyst, action="order.created") == [rows[2].id, rows[0].id]
    assert _ids(as_analyst, actor_user_id=manager.id) == [rows[1].id, rows[0].id]
    assert _ids(as_analyst, source="system") == [rows[3].id]
    assert _ids(as_analyst, date_from="2026-05-02") == [rows[3].id]
    assert _ids(as_analyst, date_to="2026-05-01") == [rows[2].id, rows[1].id, rows[0].id]


def test_audit_log_row_shape(as_manager, trail):
    _, order, _, rows = trail
    item = as_manager.get("/api/v1/audit-log", params={"action": "payment.succeeded"}).json()[
        "items"
    ][0]
    assert item == {
        "id": rows[1].id,
        "created_at": item["created_at"],
        "action": "payment.succeeded",
        "entity_type": "order",
        "entity_id": order.id,
        "actor_user_id": rows[1].actor_user_id,
        "source": "mcp",
        "request_id": None,
        "payload": {"payment_id": 7, "token_id": 3},
    }


def test_audit_log_pagination(as_analyst, trail):
    seen, cursor = [], None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        body = as_analyst.get("/api/v1/audit-log", params=params).json()
        seen += [r["id"] for r in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == _ids(as_analyst)


@pytest.mark.parametrize(
    "params",
    [
        {"source": "bogus"},
        {"entity_id": 0},
        {"entity_type": "x" * 65},
        {"action": "a\x00b"},
        {"date_from": "2026-05-03", "date_to": "2026-05-01"},
        {"limit": 101},
    ],
)
def test_audit_log_bad_params(as_analyst, params):
    assert as_analyst.get("/api/v1/audit-log", params=params).status_code == 422


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 403), ("analyst", 200), ("anonymous", 401)],
)
def test_audit_log_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get("/api/v1/audit-log").status_code == status


# --- /orders/{id}/history -------------------------------------------------------------------


def test_order_history_oldest_first(as_support, trail):
    manager, order, _, rows = trail
    resp = as_support.get(f"/api/v1/orders/{order.id}/history")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["order_id"] == order.id and body["next_cursor"] is None
    events = body["events"]
    assert [e["action"] for e in events] == ["order.created", "payment.succeeded"]
    assert events[1] == {
        "id": rows[1].id,
        "created_at": events[1]["created_at"],
        "action": "payment.succeeded",
        "actor_user_id": manager.id,
        "actor_role": "manager",
        "source": "mcp",
        "request_id": None,
        "details": {"payment_id": 7},  # token_id is dropped from history
    }


def test_order_history_paginates(as_analyst, db_session):
    order = f.make_order(db_session)
    made = [
        audit(db_session, T0 + timedelta(seconds=i), action=f"e{i}", entity_id=order.id)
        for i in range(5)
    ]
    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        body = as_analyst.get(f"/api/v1/orders/{order.id}/history", params=params).json()
        seen += [e["id"] for e in body["events"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert seen == [r.id for r in made]


def test_history_through_the_api(as_manager, db_session):
    """Real events written by the API end up in the order's history."""
    product = f.make_product(db_session, unit_price_cents=1000)
    order = as_manager.post(
        "/api/v1/orders",
        json={
            "customer_email": "h@example.com",
            "customer_name": "H",
            "items": [{"product_id": product.id, "quantity": 1}],
        },
    ).json()
    as_manager.post(f"/api/v1/orders/{order['id']}/pay")
    as_manager.post(f"/api/v1/orders/{order['id']}/refunds", json={"reason": "Changed mind"})
    as_manager.post(f"/api/v1/orders/{order['id']}/receipt/resend")
    events = as_manager.get(f"/api/v1/orders/{order['id']}/history").json()["events"]
    assert [e["action"] for e in events] == [
        "order.created",
        "payment.succeeded",
        "refund.created",
        "receipt.resent",
    ]


def test_order_history_unknown_order_404(as_analyst):
    resp = as_analyst.get("/api/v1/orders/999999/history")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "order_not_found"


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 200), ("anonymous", 401)],
)
def test_order_history_role_matrix(request, db_session, who, status):
    order = f.make_order(db_session)
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get(f"/api/v1/orders/{order.id}/history").status_code == status
