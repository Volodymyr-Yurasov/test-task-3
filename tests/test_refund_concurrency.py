"""Refunds under concurrency: real commits, one session per request, parallel threads."""

import threading
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.models import AuditLog, Order, Refund, RefundItem
from app.models.enums import OrderStatus, UserRole
from app.security.tokens import generate_token
from tests import factories as f

REASON = "Concurrent"


def _setup(committed_db, *lines, orders=1, role=UserRole.MANAGER):
    with committed_db() as s:
        user = f.make_user(s, role=role)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        made = []
        for _ in range(orders):
            items = [(f.make_product(s, unit_price_cents=p), q) for p, q in lines]
            made.append(f.make_paid_order(s, items=items))
        s.commit()
        info = [(o.id, o.total_cents, [i.id for i in o.items]) for o in made]
    return token, info


def _run(committed_db, token, calls):
    """calls: list of (order_id, body, headers). Returns [(status, json)] in call order."""
    barrier = threading.Barrier(len(calls))

    def one(call):
        order_id, body, headers = call
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            barrier.wait(timeout=10)
            resp = c.post(f"/api/v1/orders/{order_id}/refunds", json=body, headers=headers)
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=len(calls)) as pool:
        return list(pool.map(one, calls))


def _totals(s, order_id):
    refunded = s.scalar(
        select(func.coalesce(func.sum(Refund.amount_cents), 0)).where(Refund.order_id == order_id)
    )
    units = s.scalar(
        select(func.coalesce(func.sum(RefundItem.quantity), 0))
        .join(Refund)
        .where(Refund.order_id == order_id)
    )
    audits = s.scalar(
        select(func.count())
        .select_from(AuditLog)
        .where(AuditLog.action == "refund.created", AuditLog.entity_id == order_id)
    )
    return refunded, units, audits


def test_two_parallel_full_refunds(committed_db):
    token, [(order_id, total, _)] = _setup(committed_db, (1999, 2), (999, 1))
    results = _run(committed_db, token, [(order_id, {"reason": REASON}, {})] * 2)
    assert sorted(st for st, _ in results) == [201, 409], results
    [conflict] = [b for st, b in results if st == 409]
    assert conflict["error"]["code"] == "nothing_to_refund"
    with committed_db() as s:
        assert s.get(Order, order_id).status == OrderStatus.REFUNDED
        refunded, units, audits = _totals(s, order_id)
        assert (refunded, units, audits) == (total, 3, 1)


def test_parallel_item_refunds_never_exceed_paid(committed_db):
    """Two-line order: once line A runs out the order is still partially refunded, so the
    losers get 422 (no units left on the line)."""
    qty, workers = 5, 9
    token, [(order_id, _, [item_a, _item_b])] = _setup(committed_db, (1001, qty), (500, 1))
    with committed_db() as s:
        line_total = s.get(Order, order_id).items[0].total_cents
    body = {"reason": REASON, "items": [{"order_item_id": item_a, "quantity": 1}]}
    results = _run(committed_db, token, [(order_id, body, {})] * workers)
    codes = Counter(st for st, _ in results)
    assert codes == {201: qty, 422: workers - qty}, results
    assert {b["error"]["code"] for st, b in results if st == 422} == {
        "refund_quantity_exceeds_remaining"
    }
    created = [b for st, b in results if st == 201]
    assert sum(b["amount_cents"] for b in created) == line_total
    assert all(b["shipping_refund_cents"] == 0 for b in created)
    with committed_db() as s:
        assert s.get(Order, order_id).status == OrderStatus.PARTIALLY_REFUNDED
        assert _totals(s, order_id) == (line_total, qty, qty)


def test_parallel_item_refunds_of_last_line(committed_db):
    """Single-line order: the refund of the last unit carries shipping and makes the order
    refunded; the losers then see nothing to refund (409)."""
    qty, workers = 4, 7
    token, [(order_id, total, [item_id])] = _setup(committed_db, (1001, qty))
    body = {"reason": REASON, "items": [{"order_item_id": item_id, "quantity": 1}]}
    results = _run(committed_db, token, [(order_id, body, {})] * workers)
    codes = Counter(st for st, _ in results)
    assert codes == {201: qty, 409: workers - qty}, results
    assert {b["error"]["code"] for st, b in results if st == 409} == {"nothing_to_refund"}
    created = [b for st, b in results if st == 201]
    assert sum(b["amount_cents"] for b in created) == total
    assert sum(1 for b in created if b["shipping_refund_cents"]) == 1
    with committed_db() as s:
        assert s.get(Order, order_id).status == OrderStatus.REFUNDED
        assert _totals(s, order_id) == (total, qty, qty)


def test_parallel_mixed_quantities_stay_consistent(committed_db):
    token, [(order_id, total, [a, b])] = _setup(committed_db, (777, 4), (333, 3))
    bodies = [
        {"reason": REASON, "items": [{"order_item_id": a, "quantity": 2}]},
        {"reason": REASON, "items": [{"order_item_id": a}]},
        {"reason": REASON, "items": [{"order_item_id": b, "quantity": 1}]},
        {"reason": REASON, "items": [{"order_item_id": a, "quantity": 1},
                                     {"order_item_id": b, "quantity": 1}]},
        {"reason": REASON},
        {"reason": REASON, "items": [{"order_item_id": b}]},
    ]  # fmt: skip
    results = _run(committed_db, token, [(order_id, body, {}) for body in bodies])
    assert all(st in (201, 409, 422) for st, _ in results), results
    created = [body for st, body in results if st == 201]
    with committed_db() as s:
        refunded, units, audits = _totals(s, order_id)
        assert refunded == sum(x["amount_cents"] for x in created) <= total
        assert audits == len(created)
        status = s.get(Order, order_id).status
        assert units <= 7
        assert status == (OrderStatus.REFUNDED if units == 7 else OrderStatus.PARTIALLY_REFUNDED)
        assert (refunded == total) == (units == 7)


def test_concurrent_same_key_same_order_one_refund(committed_db):
    workers = 5
    token, [(order_id, _, [item_id])] = _setup(committed_db, (1000, 3))
    body = {"reason": REASON, "items": [{"order_item_id": item_id, "quantity": 1}]}
    results = _run(committed_db, token, [(order_id, body, {"Idempotency-Key": "same"})] * workers)
    codes = Counter(st for st, _ in results)
    assert codes == {201: 1, 200: workers - 1}, results
    assert len({b["id"] for _, b in results}) == 1
    with committed_db() as s:
        assert _totals(s, order_id)[1:] == (1, 1)


def test_concurrent_same_key_different_orders(committed_db):
    workers = 4
    token, info = _setup(committed_db, (1000, 1), orders=workers)
    calls = [(oid, {"reason": REASON}, {"Idempotency-Key": "k-race"}) for oid, _, _ in info]
    results = _run(committed_db, token, calls)
    codes = Counter(st for st, _ in results)
    assert codes == {201: 1, 409: workers - 1}, results
    assert {b["error"]["code"] for st, b in results if st == 409} == {"idempotency_key_reused"}
    with committed_db() as s:
        assert s.scalar(select(func.count()).select_from(Refund)) == 1
        statuses = sorted(s.get(Order, oid).status for oid, _, _ in info)
        assert statuses == sorted([OrderStatus.REFUNDED] + [OrderStatus.PAID] * (workers - 1))


def test_dry_run_waits_for_the_order_lock(committed_db):
    """A dry run reads under the order lock: while another transaction holds it (and then
    commits a full refund), the dry run waits and reports the committed state."""
    token, [(order_id, total, _)] = _setup(committed_db, (1000, 2))
    holder = committed_db()
    holder.execute(select(Order).where(Order.id == order_id).with_for_update())
    result = {}

    def dry():
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            resp = c.post(
                f"/api/v1/orders/{order_id}/refunds",
                json={"reason": REASON},
                params={"dry_run": "true"},
            )
            result["resp"] = (resp.status_code, resp.json())

    t = threading.Thread(target=dry)
    t.start()
    t.join(timeout=1.0)
    assert t.is_alive(), f"dry run did not wait for the lock: {result}"
    order = holder.get(Order, order_id)
    f.make_refund(
        holder,
        payment=order.payments[0],
        items=[(order.items[0], 2)],
        shipping_refund_cents=order.shipping_cents + order.shipping_tax_cents,
    )
    order.status = OrderStatus.REFUNDED
    holder.commit()
    holder.close()
    t.join(timeout=10)
    status, body = result["resp"]
    assert status == 409 and body["error"]["code"] == "nothing_to_refund", body
