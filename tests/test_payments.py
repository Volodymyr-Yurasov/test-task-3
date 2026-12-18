"""POST /orders/{id}/pay: mock gateway, success / simulated decline, locking."""

import re
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import AuditLog, Order, Payment
from app.models.enums import OrderStatus, PaymentStatus, UserRole
from app.security.tokens import generate_token
from tests import factories as f


def _pay(client, order_id, **kw):
    return client.post(f"/api/v1/orders/{order_id}/pay", **kw)


def _audit(db: Session, order_id: int, action: str) -> list[AuditLog]:
    return list(
        db.scalars(
            select(AuditLog)
            .where(AuditLog.entity_type == "order", AuditLog.entity_id == order_id)
            .where(AuditLog.action == action)
            .order_by(AuditLog.id)
        )
    )


def _payments(db: Session, order_id: int) -> list[Payment]:
    q = select(Payment).where(Payment.order_id == order_id).order_by(Payment.id)
    return list(db.scalars(q))


def test_pay_success(as_support, db_session):
    order = f.make_order(db_session)
    resp = _pay(as_support, order.id, headers={"X-DeskAPI-Client": "mcp", "X-Request-ID": "r-1"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["order_status"] == "paid"
    p = body["payment"]
    assert p["amount_cents"] == order.total_cents
    assert p["status"] == "succeeded" and p["provider"] == "mock" and p["currency"] == "EUR"
    assert re.fullmatch(r"mock_[0-9a-f]{24}", p["provider_ref"])

    db_session.expire_all()
    order = db_session.get(Order, order.id)
    assert order.status == OrderStatus.PAID and order.paid_at is not None
    [payment] = _payments(db_session, order.id)
    assert payment.id == p["id"] and payment.status == PaymentStatus.SUCCEEDED
    [row] = _audit(db_session, order.id, "payment.succeeded")
    assert row.source == "mcp" and row.request_id == "r-1"
    assert row.actor_user_id == as_support.user.id
    assert row.payload["payment_id"] == payment.id
    assert row.payload["amount_cents"] == order.total_cents


def test_pay_accepts_no_body_and_empty_object(as_manager, db_session):
    assert _pay(as_manager, f.make_order(db_session).id).status_code == 201
    assert _pay(as_manager, f.make_order(db_session).id, json={}).status_code == 201


def test_pay_decline(as_support, db_session):
    order = f.make_order(db_session)
    resp = _pay(as_support, order.id, json={"simulate": "decline"})
    assert resp.status_code == 402, resp.text
    err = resp.json()["error"]
    assert err["code"] == "payment_declined"
    assert err["hint"] == "Retry the payment or use another method."

    db_session.expire_all()
    [payment] = _payments(db_session, order.id)
    assert payment.status == PaymentStatus.FAILED
    assert payment.amount_cents == order.total_cents
    assert err["details"]["payment_id"] == payment.id
    order = db_session.get(Order, order.id)
    assert order.status == OrderStatus.PENDING and order.paid_at is None
    [row] = _audit(db_session, order.id, "payment.declined")
    assert row.payload["payment_id"] == payment.id
    assert _audit(db_session, order.id, "payment.succeeded") == []


def test_retry_after_decline_succeeds(as_support, db_session):
    order = f.make_order(db_session)
    assert _pay(as_support, order.id, json={"simulate": "decline"}).status_code == 402
    assert _pay(as_support, order.id, json={"simulate": "decline"}).status_code == 402
    resp = _pay(as_support, order.id)
    assert resp.status_code == 201
    db_session.expire_all()
    statuses = [p.status for p in _payments(db_session, order.id)]
    assert statuses == ["failed", "failed", "succeeded"]
    assert len({p.provider_ref for p in _payments(db_session, order.id)}) == 3


@pytest.mark.parametrize("status", [OrderStatus.PAID, OrderStatus.REFUNDED, OrderStatus.CANCELLED])
def test_pay_non_pending_is_409(as_manager, db_session, status):
    order = f.make_order(db_session, status=status)
    resp = _pay(as_manager, order.id)
    assert resp.status_code == 409
    err = resp.json()["error"]
    assert err["code"] == "order_not_payable"
    assert err["details"]["status"] == status.value
    assert _payments(db_session, order.id) == []


def test_pay_twice_second_is_409(as_manager, db_session):
    order = f.make_order(db_session)
    assert _pay(as_manager, order.id).status_code == 201
    resp = _pay(as_manager, order.id)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "order_not_payable"
    assert len(_payments(db_session, order.id)) == 1


def test_pay_unknown_order_is_404(as_manager):
    resp = _pay(as_manager, 987654321)
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "order_not_found"


def test_analyst_cannot_pay(as_analyst, db_session):
    order = f.make_order(db_session)
    resp = _pay(as_analyst, order.id)
    assert resp.status_code == 403
    assert resp.json()["error"]["code"] == "forbidden"
    assert _payments(db_session, order.id) == []


@pytest.mark.parametrize(
    "body", [{"simulate": "success"}, {"simulate": "DECLINE"}, {"amount_cents": 1}, {"simulate": 1}]
)
def test_pay_rejects_bad_body(as_manager, db_session, body):
    order = f.make_order(db_session)
    resp = _pay(as_manager, order.id, json=body)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"
    assert _payments(db_session, order.id) == []


def test_concurrent_pay_exactly_one_succeeds(committed_db):
    workers = 6
    with committed_db() as s:
        user = f.make_user(s, role=UserRole.SUPPORT)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        order = f.make_order(s)
        s.commit()
        order_id = order.id

    barrier = threading.Barrier(workers)

    def pay(_):
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            barrier.wait(timeout=10)
            resp = _pay(c, order_id)
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(pay, range(workers)))

    codes = sorted(status for status, _ in results)
    assert codes == [201] + [409] * (workers - 1), results
    assert {b["error"]["code"] for st, b in results if st == 409} == {"order_not_payable"}
    with committed_db() as s:
        assert s.get(Order, order_id).status == OrderStatus.PAID
        assert s.scalar(select(func.count()).select_from(Payment)) == 1
        assert len(_audit(s, order_id, "payment.succeeded")) == 1


def test_unique_index_backstop_is_409_not_500(as_manager, db_session):
    """Inconsistent row (pending order with a succeeded payment): the partial unique index
    rejects a second succeeded payment and the API answers 409, not 500."""
    order = f.make_order(db_session)
    f.make_payment(db_session, order=order)
    order.status = OrderStatus.PENDING
    db_session.flush()
    resp = _pay(as_manager, order.id)
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "order_not_payable"
    db_session.expire_all()
    assert len(_payments(db_session, order.id)) == 1
    assert _audit(db_session, order.id, "payment.succeeded") == []


@pytest.mark.parametrize("body", [{"simulate": True}, {"simulate": ["decline"]}])
def test_pay_simulate_is_strict(as_manager, db_session, body):
    order = f.make_order(db_session)
    assert _pay(as_manager, order.id, json=body).status_code == 422
