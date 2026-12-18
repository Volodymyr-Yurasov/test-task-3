"""Refused real refund attempts leave a `refund.denied` audit row on the order."""

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Order, Refund
from app.models.enums import OrderStatus
from tests import factories as f
from tests.test_refunds import REASON, items_body, paid_order, refund

MCP = {"X-DeskAPI-Client": "mcp", "X-Request-ID": "deny-1"}


def denials(db: Session, order_id: int | None = None) -> list[AuditLog]:
    q = select(AuditLog).where(AuditLog.action == "refund.denied").order_by(AuditLog.id)
    if order_id is not None:
        q = q.where(AuditLog.entity_type == "order", AuditLog.entity_id == order_id)
    db.expire_all()
    return list(db.scalars(q))


def money(db: Session, order_id: int):
    db.expire_all()
    order = db.get(Order, order_id)
    refunded = db.scalar(
        select(func.coalesce(func.sum(Refund.amount_cents), 0)).where(Refund.order_id == order_id)
    )
    return order.status, refunded, order.refunded_cents


def assert_one_denial(db, client, order_id, code, **payload):
    [row] = denials(db, order_id)
    assert row.source == "mcp" and row.request_id == "deny-1"
    assert row.actor_user_id == client.user.id
    assert row.payload["code"] == code
    assert "token_id" in row.payload
    assert REASON not in str(row.payload)  # no free-text reason
    for k, v in payload.items():
        assert row.payload[k] == v, (k, row.payload)
    return row


def test_limit_exceeded_is_audited(as_support, db_session):
    order = paid_order(db_session, (16668, 2))
    before = money(db_session, order.id)
    resp = refund(as_support, order.id, headers=MCP)
    assert resp.json()["error"]["code"] == "refund_limit_exceeded"
    assert_one_denial(
        db_session, as_support, order.id, "refund_limit_exceeded",
        requested_cents=40003, kind="full", items=None,
    )  # fmt: skip
    assert money(db_session, order.id) == before


@pytest.mark.parametrize("status", [OrderStatus.PENDING, OrderStatus.CANCELLED])
def test_not_refundable_is_audited(as_manager, db_session, status):
    order = f.make_order(db_session, status=status)
    assert refund(as_manager, order.id, headers=MCP).status_code == 409
    assert_one_denial(db_session, as_manager, order.id, "order_not_refundable", kind="full")


def test_nothing_to_refund_is_audited(as_manager, db_session):
    order = paid_order(db_session)
    refund(as_manager, order.id)
    before = money(db_session, order.id)
    assert refund(as_manager, order.id, headers=MCP).status_code == 409
    assert_one_denial(db_session, as_manager, order.id, "nothing_to_refund")
    assert money(db_session, order.id) == before


def test_item_not_in_order_is_audited(as_manager, db_session):
    order, other = paid_order(db_session), paid_order(db_session)
    body = items_body((other.items[0].id, 1))
    assert refund(as_manager, order.id, body, headers=MCP).status_code == 422
    assert_one_denial(
        db_session, as_manager, order.id, "item_not_in_order", kind="items",
        items=[{"order_item_id": other.items[0].id, "quantity": 1}],
    )  # fmt: skip
    assert money(db_session, order.id)[1] == 0


def test_quantity_exceeds_remaining_is_audited(as_manager, db_session):
    order = paid_order(db_session, (1000, 2))
    body = items_body((order.items[0].id, None))
    assert refund(as_manager, order.id, items_body((order.items[0].id, 3)), headers=MCP)\
        .status_code == 422  # fmt: skip
    row = assert_one_denial(db_session, as_manager, order.id, "refund_quantity_exceeds_remaining")
    assert row.payload["items"] == [{"order_item_id": order.items[0].id, "quantity": 3}]
    assert refund(as_manager, order.id, body).status_code == 201


def test_amount_zero_is_audited(as_manager, db_session):
    order = paid_order(db_session, (0, 1), (1000, 1))
    assert refund(as_manager, order.id, items_body((order.items[0].id, 1)), headers=MCP)\
        .status_code == 422  # fmt: skip
    assert_one_denial(db_session, as_manager, order.id, "refund_amount_zero")


def test_key_reused_is_audited(as_manager, db_session):
    order = paid_order(db_session, (1000, 3))
    refund(as_manager, order.id, items_body((order.items[0].id, 1)), key="dk")
    before = money(db_session, order.id)
    resp = refund(as_manager, order.id, items_body((order.items[0].id, 2)), key="dk", headers=MCP)
    assert resp.status_code == 409
    assert_one_denial(db_session, as_manager, order.id, "idempotency_key_reused")
    assert money(db_session, order.id) == before


def test_exceeds_paid_is_audited(as_manager, db_session):
    order = paid_order(db_session)
    f.make_refund(db_session, payment=order.payments[0], amount_cents=100)
    assert refund(as_manager, order.id, headers=MCP).status_code == 409
    assert_one_denial(
        db_session, as_manager, order.id, "refund_exceeds_paid", requested_cents=order.total_cents
    )


def test_analyst_denial_is_audited(as_analyst, db_session):
    order = paid_order(db_session)
    resp = refund(as_analyst, order.id, headers=MCP)
    assert resp.status_code == 403 and resp.json()["error"]["code"] == "forbidden"
    row = assert_one_denial(db_session, as_analyst, order.id, "forbidden")
    assert row.payload["role"] == "analyst"
    assert money(db_session, order.id)[1] == 0


def test_analyst_dry_run_denial_not_audited(as_analyst, db_session):
    order = paid_order(db_session)
    assert refund(as_analyst, order.id, dry_run=True).status_code == 403
    assert denials(db_session) == []


def test_analyst_unknown_order_not_audited(as_analyst):
    assert refund(as_analyst, 987654321).status_code == 403


@pytest.mark.parametrize(
    "call",
    [
        lambda c, o: refund(c, o.id, dry_run=True, headers=MCP),  # over the limit, dry run
        lambda c, o: refund(c, o.id, {"reason": ""}),  # pydantic 422
        lambda c, o: refund(c, 987654321),  # unknown order
    ],
)
def test_not_audited(as_support, db_session, call):
    order = paid_order(db_session, (16668, 2))
    assert call(as_support, order).status_code in (403, 404, 422)
    assert denials(db_session) == []


def test_success_writes_no_denial(as_manager, db_session):
    order = paid_order(db_session)
    assert refund(as_manager, order.id).status_code == 201
    assert denials(db_session) == []


@pytest.mark.parametrize(
    "path,params",
    [
        ("/api/v1/orders/{id}/refunds", {"dry_run": "maybe"}),
        ("/api/v1/orders/0/refunds", {}),
        ("/api/v1/orders/abc/refunds", {"dry_run": "true"}),
    ],
)
def test_analyst_always_gets_403(as_analyst, db_session, path, params):
    order = paid_order(db_session)
    resp = as_analyst.post(path.format(id=order.id), json={"reason": "x"}, params=params)
    assert resp.status_code == 403, resp.text
    assert resp.json()["error"]["code"] == "forbidden"


def test_analyst_invalid_dry_run_counts_as_real_attempt(as_analyst, db_session):
    order = paid_order(db_session)
    as_analyst.post(f"/api/v1/orders/{order.id}/refunds", json={}, params={"dry_run": "maybe"})
    assert [r.payload["code"] for r in denials(db_session, order.id)] == ["forbidden"]


def test_validation_errors_are_not_duplicated(as_manager):
    resp = as_manager.post(
        "/api/v1/orders/0/refunds", json={"reason": "x"}, params={"dry_run": "maybe"}
    )
    assert resp.status_code == 422
    fields = [e["field"] for e in resp.json()["error"]["details"]["errors"]]
    assert sorted(fields) == ["path.order_id", "query.dry_run"], fields
