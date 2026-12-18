"""POST /orders/{id}/receipt/resend (support, manager)."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select, update

from app.models import AuditLog, EmailOutbox
from app.models.enums import OrderStatus
from tests import factories as f


def resend(client, order_id, **kw):
    return client.post(f"/api/v1/orders/{order_id}/receipt/resend", **kw)


def _outbox(db) -> int:
    return db.scalar(select(func.count()).select_from(EmailOutbox))


@pytest.mark.parametrize("status", ["paid", "partially_refunded", "refunded"])
def test_resend_for_paid_orders(as_support, db_session, status):
    order = f.make_paid_order(db_session, customer_email="jane@example.com")
    order.status = status
    db_session.flush()
    resp = resend(as_support, order.id)
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert (body["order_id"], body["to_email"]) == (order.id, "jane@example.com")
    row = db_session.get(EmailOutbox, body["outbox_id"])
    assert (row.order_id, row.kind, row.to_email) == (order.id, "receipt", "jane@example.com")
    assert body["queued_at"]


@pytest.mark.parametrize("status", [OrderStatus.PENDING, OrderStatus.CANCELLED])
def test_resend_requires_a_paid_order(as_support, db_session, status):
    order = f.make_order(db_session, status=status)
    resp = resend(as_support, order.id)
    assert resp.status_code == 409
    err = resp.json()["error"]
    assert err["code"] == "order_not_paid" and err["details"]["status"] == status
    assert _outbox(db_session) == 0


def test_resend_is_throttled_per_order(as_support, db_session):
    order = f.make_paid_order(db_session)
    other = f.make_paid_order(db_session)
    assert resend(as_support, order.id).status_code == 202
    resp = resend(as_support, order.id)
    assert resp.status_code == 429
    err = resp.json()["error"]
    assert err["code"] == "receipt_recently_sent"
    assert 0 < int(resp.headers["Retry-After"]) <= 300
    assert err["details"]["retry_after_seconds"] == int(resp.headers["Retry-After"])
    assert resend(as_support, other.id).status_code == 202  # per order
    assert _outbox(db_session) == 2


def test_resend_allowed_again_after_5_minutes(as_support, db_session):
    order = f.make_paid_order(db_session)
    resend(as_support, order.id)
    db_session.execute(
        update(EmailOutbox).values(created_at=func.now() - timedelta(minutes=5, seconds=1))
    )
    assert resend(as_support, order.id).status_code == 202


def test_resend_is_audited(as_support, db_session):
    order = f.make_paid_order(db_session)
    resp = resend(as_support, order.id, headers={"X-DeskAPI-Client": "mcp"})
    row = db_session.scalars(select(AuditLog).where(AuditLog.action == "receipt.resent")).one()
    assert (row.entity_type, row.entity_id, row.source) == ("order", order.id, "mcp")
    assert row.payload["outbox_id"] == resp.json()["outbox_id"]


def test_resend_unknown_order_404(as_support):
    resp = resend(as_support, 999_999)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "order_not_found"


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 202), ("support", 202), ("analyst", 403), ("anonymous", 401)],
)
def test_resend_role_matrix(request, db_session, who, status):
    order = f.make_paid_order(db_session)
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert resend(c, order.id).status_code == status
