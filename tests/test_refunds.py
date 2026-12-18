"""POST/GET /orders/{id}/refunds: amounts, kinds, errors, role limits, dry run, idempotency."""

import random

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models import AuditLog, Order, OrderItem, Refund, RefundItem
from app.models.enums import OrderStatus, PromoKind, RefundStatus, UserRole
from tests import factories as f

REASON = "Damaged in transit"


def paid_order(db: Session, *lines: tuple[int, int], promo=None) -> Order:
    """Paid order with one line per (unit_price_cents, quantity)."""
    lines = lines or ((1999, 2), (999, 1))
    items = [(f.make_product(db, unit_price_cents=price), qty) for price, qty in lines]
    return f.make_paid_order(db, items=items, promo_code=promo)


def refund(client, order_id, body=None, *, dry_run=None, key=None, **kw):
    body = {"reason": REASON} if body is None else body
    params = {} if dry_run is None else {"dry_run": str(dry_run).lower()}
    headers = dict(kw.pop("headers", {}))
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(
        f"/api/v1/orders/{order_id}/refunds", json=body, params=params, headers=headers, **kw
    )


def items_body(*pairs, reason=REASON):
    return {
        "reason": reason,
        "items": [
            {"order_item_id": i} if q is None else {"order_item_id": i, "quantity": q}
            for i, q in pairs
        ],
    }


def counts(db: Session) -> tuple[int, int, int]:
    """(refunds, refund_items, audit rows other than refund.denied): what a refund writes.
    Denied attempts are audited separately (test_refund_denied_audit.py)."""
    return (
        db.scalar(select(func.count()).select_from(Refund)),
        db.scalar(select(func.count()).select_from(RefundItem)),
        db.scalar(
            select(func.count()).select_from(AuditLog).where(AuditLog.action != "refund.denied")
        ),
    )


def order_status(db: Session, order_id: int) -> str:
    db.expire_all()
    return db.get(Order, order_id).status


def shipping_of(order: Order) -> int:
    return order.shipping_cents + order.shipping_tax_cents


def err(resp, status, code):
    assert resp.status_code == status, resp.text
    e = resp.json()["error"]
    assert e["code"] == code, e
    return e


# --- amounts and kinds ----------------------------------------------------------------------


def test_full_refund_returns_exact_total(as_manager, db_session):
    order = paid_order(db_session)
    assert shipping_of(order) > 0
    resp = refund(as_manager, order.id, headers={"X-DeskAPI-Client": "mcp", "X-Request-ID": "rq9"})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["amount_cents"] == order.total_cents
    assert body["shipping_refund_cents"] == shipping_of(order)
    assert body["kind"] == "full" and body["dry_run"] is False
    assert body["status"] == "succeeded" and body["currency"] == "EUR"
    assert body["reason"] == REASON and body["source"] == "mcp"
    assert body["order_status_after"] == "refunded"
    assert body["remaining_refundable_cents"] == 0
    assert body["id"] is not None and body["created_at"] is not None
    assert body["items"] == [
        {"order_item_id": i.id, "sku": i.sku, "quantity": i.quantity, "amount_cents": i.total_cents}
        for i in order.items
    ]
    assert set(body) == {
        "id", "order_id", "dry_run", "replayed", "status", "kind", "amount_cents",
        "shipping_refund_cents",
        "currency", "reason", "source", "items", "order_status_after",
        "remaining_refundable_cents", "created_at",
    }  # fmt: skip

    assert order_status(db_session, order.id) == OrderStatus.REFUNDED
    row = db_session.get(Refund, body["id"])
    assert row.payment_id == order.payments[0].id
    assert row.created_by_user_id == as_manager.user.id
    assert row.source == "mcp" and row.request_id == "rq9"
    assert row.status == RefundStatus.SUCCEEDED
    assert row.idempotency_key is None and row.request_fingerprint is None
    assert sum(ri.amount_cents for ri in row.items) + row.shipping_refund_cents == row.amount_cents

    [audit] = db_session.scalars(select(AuditLog).where(AuditLog.action == "refund.created"))
    assert (audit.entity_type, audit.entity_id) == ("order", order.id)
    assert audit.source == "mcp" and audit.request_id == "rq9"
    assert audit.actor_user_id == as_manager.user.id
    assert audit.payload["refund_id"] == row.id
    assert audit.payload["amount_cents"] == order.total_cents
    assert audit.payload["shipping_refund_cents"] == shipping_of(order)
    assert audit.payload["kind"] == "full"
    assert audit.payload["items"] == [
        {"order_item_id": i.id, "quantity": i.quantity, "amount_cents": i.total_cents}
        for i in order.items
    ]


def test_item_refunds_then_final_refund_sum_to_total(as_manager, db_session):
    order = paid_order(db_session, (1000, 3), (999, 1))
    a, b = order.items
    r1 = refund(as_manager, order.id, items_body((a.id, 1)))
    assert r1.status_code == 201, r1.text
    r1 = r1.json()
    assert r1["kind"] == "items"
    assert r1["amount_cents"] == a.total_cents // 3
    assert r1["shipping_refund_cents"] == 0
    assert r1["order_status_after"] == "partially_refunded"
    assert r1["remaining_refundable_cents"] == order.total_cents - r1["amount_cents"]
    assert order_status(db_session, order.id) == OrderStatus.PARTIALLY_REFUNDED

    r2 = refund(as_manager, order.id, items_body((b.id, None))).json()  # quantity defaults to 1
    assert r2["items"] == [
        {"order_item_id": b.id, "sku": b.sku, "quantity": 1, "amount_cents": b.total_cents}
    ]
    assert r2["shipping_refund_cents"] == 0  # units of `a` are still refundable

    r3 = refund(as_manager, order.id).json()  # full refund of what is left
    assert r3["kind"] == "full"
    assert r3["items"] == [
        {
            "order_item_id": a.id,
            "sku": a.sku,
            "quantity": 2,
            "amount_cents": a.total_cents - a.total_cents // 3,
        }
    ]
    assert r3["shipping_refund_cents"] == shipping_of(order)
    assert r3["order_status_after"] == "refunded" and r3["remaining_refundable_cents"] == 0
    assert r1["amount_cents"] + r2["amount_cents"] + r3["amount_cents"] == order.total_cents
    assert order_status(db_session, order.id) == OrderStatus.REFUNDED


def test_item_refund_of_every_unit_includes_shipping(as_support, db_session):
    order = paid_order(db_session, (1000, 2), (500, 1))
    a, b = order.items
    resp = refund(as_support, order.id, items_body((a.id, None), (b.id, 1)))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["kind"] == "items"
    assert body["shipping_refund_cents"] == shipping_of(order)
    assert body["amount_cents"] == order.total_cents
    assert body["order_status_after"] == "refunded"


def test_items_are_returned_in_line_order_whatever_the_request_order(as_manager, db_session):
    order = paid_order(db_session, (1000, 2), (500, 1))
    a, b = order.items
    body = refund(as_manager, order.id, items_body((b.id, 1), (a.id, 1))).json()
    assert [i["order_item_id"] for i in body["items"]] == [a.id, b.id]


def test_free_shipping_order_has_no_shipping_refund(as_manager, db_session):
    order = paid_order(db_session, (6000, 1))
    assert shipping_of(order) == 0
    body = refund(as_manager, order.id).json()
    assert body["shipping_refund_cents"] == 0
    assert body["amount_cents"] == order.total_cents


def test_promo_order_full_refund_is_exact(as_manager, db_session):
    promo = f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=1250)
    order = paid_order(db_session, (1999, 3), (333, 7), (1, 5), promo=promo)
    assert order.discount_cents > 0
    assert refund(as_manager, order.id).json()["amount_cents"] == order.total_cents


def test_random_splits_always_sum_to_total(as_manager, db_session):
    """Seeded property over real rows: any sequence of item refunds (with or without
    quantities, sometimes ending with a full refund) returns exactly the order total, with
    shipping only on the refund that leaves nothing refundable."""
    rng = random.Random(5)
    promo = f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=1500)
    for case in range(220):
        lines = [(rng.randint(1, 9000), rng.randint(1, 6)) for _ in range(rng.randint(1, 3))]
        order = paid_order(db_session, *lines, promo=promo if case % 3 == 0 else None)
        remaining = {i.id: i.quantity for i in order.items}
        refunded, shipping_seen = 0, []
        while any(remaining.values()):
            if rng.random() < 0.15:
                resp = refund(as_manager, order.id)
                remaining = dict.fromkeys(remaining, 0)
            else:
                open_ids = [i for i, q in remaining.items() if q]
                picked = rng.sample(open_ids, rng.randint(1, len(open_ids)))
                pairs = []
                for i in picked:
                    q = rng.choice([None, rng.randint(1, remaining[i])])
                    pairs.append((i, q))
                    remaining[i] -= remaining[i] if q is None else q
                resp = refund(as_manager, order.id, items_body(*pairs))
            assert resp.status_code == 201, (case, lines, resp.text)
            body = resp.json()
            refunded += body["amount_cents"]
            shipping_seen.append(body["shipping_refund_cents"])
            assert body["remaining_refundable_cents"] == order.total_cents - refunded
        assert refunded == order.total_cents, (case, lines)
        assert shipping_seen[:-1] == [0] * (len(shipping_seen) - 1)
        assert shipping_seen[-1] == shipping_of(order)
        assert body["order_status_after"] == "refunded"
        assert order_status(db_session, order.id) == OrderStatus.REFUNDED


# --- errors ---------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [OrderStatus.PENDING, OrderStatus.CANCELLED])
def test_order_not_refundable(as_manager, db_session, status):
    order = f.make_order(db_session, status=status)
    e = err(refund(as_manager, order.id), 409, "order_not_refundable")
    assert e["details"]["status"] == status.value


def test_fully_refunded_order_has_nothing_to_refund(as_manager, db_session):
    order = paid_order(db_session)
    assert refund(as_manager, order.id).status_code == 201
    before = counts(db_session)
    e = err(refund(as_manager, order.id), 409, "nothing_to_refund")
    assert e["details"]["status"] == "refunded"
    e = err(refund(as_manager, order.id, items_body((order.items[0].id, 1))), 409,
            "nothing_to_refund")  # fmt: skip
    assert counts(db_session) == before


def test_unknown_order_is_404(as_manager):
    err(refund(as_manager, 987654321), 404, "order_not_found")


def test_item_from_another_order_is_rejected(as_manager, db_session):
    order, other = paid_order(db_session), paid_order(db_session)
    foreign = other.items[0].id
    e = err(
        refund(as_manager, order.id, items_body((order.items[0].id, 1), (foreign, 1))),
        422,
        "item_not_in_order",
    )
    assert e["details"]["order_item_ids"] == [foreign]
    assert counts(db_session)[0] == 0
    err(refund(as_manager, order.id, items_body((987654321, 1))), 422, "item_not_in_order")


def test_duplicate_item_ids_rejected(as_manager, db_session):
    order = paid_order(db_session, (1000, 3))
    i = order.items[0].id
    err(refund(as_manager, order.id, items_body((i, 1), (i, 1))), 422, "validation_error")


@pytest.mark.parametrize("qty", [0, -1])
def test_quantity_below_one_rejected(as_manager, db_session, qty):
    order = paid_order(db_session, (1000, 3))
    err(refund(as_manager, order.id, items_body((order.items[0].id, qty))), 422,
        "validation_error")  # fmt: skip


def test_quantity_above_remaining_rejected(as_manager, db_session):
    order = paid_order(db_session, (1000, 3), (500, 1))
    a = order.items[0]
    e = err(refund(as_manager, order.id, items_body((a.id, 4))), 422,
            "refund_quantity_exceeds_remaining")  # fmt: skip
    assert e["details"]["order_item_id"] == a.id
    assert e["details"]["remaining"] == 3 and e["details"]["requested"] == 4
    assert refund(as_manager, order.id, items_body((a.id, 2))).status_code == 201
    e = err(refund(as_manager, order.id, items_body((a.id, 2))), 422,
            "refund_quantity_exceeds_remaining")  # fmt: skip
    assert e["details"]["remaining"] == 1


def test_fully_refunded_line_without_quantity_rejected(as_manager, db_session):
    order = paid_order(db_session, (1000, 1), (500, 1))
    a = order.items[0]
    assert refund(as_manager, order.id, items_body((a.id, None))).status_code == 201
    e = err(refund(as_manager, order.id, items_body((a.id, None))), 422,
            "refund_quantity_exceeds_remaining")  # fmt: skip
    assert e["details"]["remaining"] == 0


def test_refund_exceeds_paid_is_defensive(as_manager, db_session):
    """Unreachable with consistent data: an amount-only legacy refund row makes Σ refunds
    plus the computed refund exceed Σ succeeded payments."""
    order = paid_order(db_session)
    f.make_refund(db_session, payment=order.payments[0], amount_cents=100)
    e = err(refund(as_manager, order.id), 409, "refund_exceeds_paid")
    assert e["details"]["paid_cents"] == order.total_cents
    assert e["details"]["already_refunded_cents"] == 100
    assert e["details"]["requested_cents"] == order.total_cents


def test_zero_value_line_cannot_be_refunded_alone(as_manager, db_session):
    order = paid_order(db_session, (0, 1), (1000, 1))
    zero = order.items[0]
    assert zero.total_cents == 0
    e = err(refund(as_manager, order.id, items_body((zero.id, 1))), 422, "refund_amount_zero")
    assert e["details"]["order_item_ids"] == [zero.id]
    # ...but it is included in a refund with value (here: the final one, with shipping).
    body = refund(as_manager, order.id).json()
    assert body["amount_cents"] == order.total_cents
    assert {i["order_item_id"] for i in body["items"]} == {i.id for i in order.items}


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"reason": ""},
        {"reason": "   \n\t"},
        {"reason": "x" * 1001},
        {"reason": "bad\x00text"},
        {"reason": REASON, "amount_cents": 100},
        {"reason": REASON, "items": []},
        {"reason": REASON, "items": [{"order_item_id": 0}]},
        {"reason": REASON, "items": [{"order_item_id": 1, "quantity": 1, "amount_cents": 5}]},
        {"reason": REASON, "items": [{"order_item_id": 1, "quantity": 2**31}]},
    ],
)
def test_invalid_refund_body(as_manager, db_session, body):
    order = paid_order(db_session)
    err(refund(as_manager, order.id, body), 422, "validation_error")
    assert counts(db_session)[0] == 0


def test_reason_is_stripped(as_manager, db_session):
    order = paid_order(db_session)
    body = refund(as_manager, order.id, {"reason": "  Late delivery \n"}).json()
    assert body["reason"] == "Late delivery"


def test_reason_of_1000_chars_accepted(as_manager, db_session):
    order = paid_order(db_session)
    assert refund(as_manager, order.id, {"reason": "y" * 1000}).status_code == 201


# --- roles and the support limit ------------------------------------------------------------


def _order_with_full_refund_of(db: Session, cents: int) -> Order:
    order = paid_order(db, (16667, 1))
    assert order.total_cents == cents == 20000, order.total_cents
    return order


def test_analyst_cannot_refund(as_analyst, db_session):
    order = paid_order(db_session)
    err(refund(as_analyst, order.id), 403, "forbidden")
    err(refund(as_analyst, order.id, dry_run=True), 403, "forbidden")
    assert counts(db_session)[0] == 0


def test_support_may_refund_exactly_the_limit(as_support, db_session):
    order = _order_with_full_refund_of(db_session, 20000)
    resp = refund(as_support, order.id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["amount_cents"] == 20000


def _order_with_unit_share_20001(db: Session) -> Order:
    order = paid_order(db, (16668, 2))  # line total 40003 -> first unit 20001
    assert order.items[0].total_cents == 40003 and order.shipping_cents == 0
    return order


@pytest.mark.parametrize("dry_run", [False, True])
def test_support_over_limit_is_403(as_support, db_session, dry_run):
    order = _order_with_unit_share_20001(db_session)
    before = counts(db_session)
    e = err(
        refund(as_support, order.id, items_body((order.items[0].id, 1)), dry_run=dry_run),
        403,
        "refund_limit_exceeded",
    )
    assert e["details"] == {"limit_cents": 20000, "requested_cents": 20001}
    assert "200.00 EUR" in e["message"] and "200.01 EUR" in e["message"]
    assert e["hint"] == "Ask a manager to perform this refund."
    assert counts(db_session) == before


def test_manager_has_no_limit(as_manager, db_session):
    order = _order_with_unit_share_20001(db_session)
    resp = refund(as_manager, order.id)
    assert resp.status_code == 201, resp.text
    assert resp.json()["amount_cents"] == 40003


# --- dry run --------------------------------------------------------------------------------


def test_dry_run_writes_nothing_and_matches_real_refund(as_support, db_session):
    order = paid_order(db_session, (1000, 3), (500, 1))
    body = items_body((order.items[0].id, 2))
    before = counts(db_session)
    resp = refund(as_support, order.id, body, dry_run=True, key="k-dry")
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert preview["dry_run"] is True and preview["id"] is None
    assert preview["created_at"] is None
    assert preview["order_status_after"] == "partially_refunded"
    assert counts(db_session) == before
    assert order_status(db_session, order.id) == OrderStatus.PAID

    # The key was not consumed: a different real request with it is a fresh refund.
    real = refund(as_support, order.id, items_body((order.items[0].id, 2)), key="k-dry")
    assert real.status_code == 201
    real = real.json()
    for field in ("amount_cents", "shipping_refund_cents", "items", "kind", "reason"):
        assert real[field] == preview[field], field
    assert real["remaining_refundable_cents"] == preview["remaining_refundable_cents"]


def test_dry_run_full_refund(as_manager, db_session):
    order = paid_order(db_session)
    before = counts(db_session)
    preview = refund(as_manager, order.id, dry_run=True).json()
    assert preview["amount_cents"] == order.total_cents
    assert preview["order_status_after"] == "refunded"
    assert preview["remaining_refundable_cents"] == 0
    assert counts(db_session) == before


def test_dry_run_runs_the_same_validation(as_manager, db_session):
    order = paid_order(db_session, (1000, 1))
    err(refund(as_manager, order.id, items_body((order.items[0].id, 2)), dry_run=True), 422,
        "refund_quantity_exceeds_remaining")  # fmt: skip
    pending = f.make_order(db_session)
    err(refund(as_manager, pending.id, dry_run=True), 409, "order_not_refundable")


def test_dry_run_false_is_a_real_refund(as_manager, db_session):
    order = paid_order(db_session)
    assert refund(as_manager, order.id, dry_run=False).status_code == 201


# --- idempotency ----------------------------------------------------------------------------


def test_replay_returns_original_without_writing(as_support, db_session):
    order = paid_order(db_session, (1000, 3), (500, 1))
    body = items_body((order.items[0].id, 1))
    first = refund(as_support, order.id, body, key="k-1")
    assert first.status_code == 201
    before = counts(db_session)
    again = refund(as_support, order.id, body, key="k-1")
    assert again.status_code == 200, again.text
    assert again.json()["id"] == first.json()["id"]
    for field in ("amount_cents", "items", "kind", "reason", "shipping_refund_cents"):
        assert again.json()[field] == first.json()[field]
    assert counts(db_session) == before
    row = db_session.get(Refund, first.json()["id"])
    assert row.idempotency_key == "k-1" and len(row.request_fingerprint) == 64


def test_replay_after_full_refund_still_returns_original(as_manager, db_session):
    order = paid_order(db_session)
    first = refund(as_manager, order.id, key="full-1")
    again = refund(as_manager, order.id, key="full-1")
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]
    assert again.json()["kind"] == "full"


@pytest.mark.parametrize(
    "change",
    [
        lambda o: items_body((o.items[0].id, 2)),
        lambda o: items_body((o.items[0].id, None)),
        lambda o: items_body((o.items[0].id, 1), reason="Other reason"),
        lambda o: {"reason": REASON},
    ],
)
def test_same_key_different_payload_is_409(as_support, db_session, change):
    order = paid_order(db_session, (1000, 3), (500, 1))
    assert refund(as_support, order.id, items_body((order.items[0].id, 1)), key="k").status_code \
        == 201  # fmt: skip
    before = counts(db_session)
    e = err(refund(as_support, order.id, change(order), key="k"), 409, "idempotency_key_reused")
    assert e["details"]["refund_id"] is not None
    assert counts(db_session) == before


def test_same_key_other_order_is_409(as_manager, db_session):
    o1, o2 = paid_order(db_session), paid_order(db_session)
    assert refund(as_manager, o1.id, key="k").status_code == 201
    err(refund(as_manager, o2.id, key="k"), 409, "idempotency_key_reused")
    assert order_status(db_session, o2.id) == OrderStatus.PAID


def test_item_order_in_request_does_not_change_fingerprint(as_manager, db_session):
    order = paid_order(db_session, (1000, 3), (500, 2))
    a, b = order.items
    first = refund(as_manager, order.id, items_body((a.id, 1), (b.id, 1)), key="ord")
    again = refund(as_manager, order.id, items_body((b.id, 1), (a.id, 1)), key="ord")
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]


def test_same_key_different_users_are_independent(app, db_session, as_support):
    from fastapi.testclient import TestClient

    from app.security.tokens import generate_token

    other = f.make_user(db_session, role=UserRole.SUPPORT)
    token = generate_token()
    f.make_api_token(db_session, user=other, plaintext=token)
    order = paid_order(db_session, (1000, 3))
    body = items_body((order.items[0].id, 1))
    r1 = refund(as_support, order.id, body, key="shared")
    with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as c2:
        r2 = refund(c2, order.id, body, key="shared")
    assert r1.status_code == r2.status_code == 201
    assert r1.json()["id"] != r2.json()["id"]


@pytest.mark.parametrize("key", ["", "x" * 256])
def test_invalid_idempotency_key(as_manager, db_session, key):
    order = paid_order(db_session)
    err(refund(as_manager, order.id, key=key), 422, "validation_error")


def test_key_of_255_chars_accepted(as_manager, db_session):
    order = paid_order(db_session)
    assert refund(as_manager, order.id, key="k" * 255).status_code == 201


# --- GET /orders/{id}/refunds and order detail -------------------------------------------


def test_list_refunds_any_role(as_manager, as_analyst, db_session):
    order = paid_order(db_session, (1000, 3), (500, 1))
    a = order.items[0]
    r1 = refund(as_manager, order.id, items_body((a.id, 1))).json()
    r2 = refund(as_manager, order.id, {"reason": "Rest"}).json()
    resp = as_analyst.get(f"/api/v1/orders/{order.id}/refunds")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["order_id"] == order.id
    assert [r["id"] for r in body["refunds"]] == [r1["id"], r2["id"]]
    first = body["refunds"][0]
    assert first == {
        "id": r1["id"],
        "payment_id": order.payments[0].id,
        "status": "succeeded",
        "amount_cents": r1["amount_cents"],
        "shipping_refund_cents": 0,
        "currency": "EUR",
        "reason": REASON,
        "source": "api",
        "created_by_user_id": as_manager.user.id,
        "created_at": first["created_at"],
        "items": [
            {"order_item_id": a.id, "sku": a.sku, "quantity": 1, "amount_cents": r1["amount_cents"]}
        ],
    }
    assert body["refunds"][1]["shipping_refund_cents"] == shipping_of(order)


def test_list_refunds_support_and_empty(as_support, db_session):
    order = paid_order(db_session)
    resp = as_support.get(f"/api/v1/orders/{order.id}/refunds")
    assert resp.status_code == 200 and resp.json() == {"order_id": order.id, "refunds": []}


def test_list_refunds_unknown_order(as_analyst):
    err(as_analyst.get("/api/v1/orders/987654321/refunds"), 404, "order_not_found")


def test_order_detail_shows_refunded_quantities(as_manager, as_analyst, db_session):
    order = paid_order(db_session, (1000, 3), (500, 1))
    a, b = order.items
    r = refund(as_manager, order.id, items_body((a.id, 2))).json()
    f.make_refund(
        db_session, payment=order.payments[0], items=[(b, 1)], status=RefundStatus.FAILED
    )  # failed refunds do not count
    detail = as_analyst.get(f"/api/v1/orders/{order.id}").json()
    assert detail["status"] == "partially_refunded"
    assert detail["refunded_cents"] == r["amount_cents"]
    assert [i["refunded_quantity"] for i in detail["items"]] == [2, 0]


def test_new_order_detail_has_zero_refunded(as_analyst, db_session):
    order = f.make_order(db_session)
    detail = as_analyst.get(f"/api/v1/orders/{order.id}").json()
    assert detail["refunded_cents"] == 0
    assert [i["refunded_quantity"] for i in detail["items"]] == [0]


@pytest.mark.parametrize("same_payload,expected", [(True, 200), (False, 409)])
def test_unique_violation_on_key_is_answered_like_a_replay(
    as_manager, db_session, monkeypatch, same_payload, expected
):
    """Simulates losing the race: the key lookup misses, the INSERT hits the unique index,
    and the service re-reads the winner instead of failing with 500."""
    from app.services import refunds as service

    order = paid_order(db_session, (1000, 3))
    body = items_body((order.items[0].id, 1))
    first = refund(as_manager, order.id, body, key="race")
    assert first.status_code == 201

    real_find, calls = service._find_by_key, []

    def miss_first(*args, **kw):
        calls.append(args)
        return None if len(calls) == 1 else real_find(*args, **kw)

    monkeypatch.setattr(service, "_find_by_key", miss_first)
    before = counts(db_session)
    second = refund(
        as_manager,
        order.id,
        body if same_payload else items_body((order.items[0].id, 2)),
        key="race",
    )
    assert second.status_code == expected, second.text
    assert len(calls) == 2  # the fallback re-read happened
    if same_payload:
        assert second.json()["id"] == first.json()["id"]
    else:
        assert second.json()["error"]["code"] == "idempotency_key_reused"
    assert counts(db_session) == before


# --- dry run mirrors the real call (review follow-up) --------------------------------------


def test_dry_run_status_is_preview_and_not_replayed(as_manager, db_session):
    order = paid_order(db_session)
    preview = refund(as_manager, order.id, dry_run=True).json()
    assert preview["status"] == "preview" and preview["replayed"] is False
    real = refund(as_manager, order.id).json()
    assert real["status"] == "succeeded" and real["replayed"] is False


def test_real_replay_is_flagged(as_manager, db_session):
    order = paid_order(db_session)
    refund(as_manager, order.id, key="flag")
    again = refund(as_manager, order.id, key="flag").json()
    assert again["replayed"] is True and again["dry_run"] is False


def test_dry_run_with_used_key_previews_the_replay(as_support, db_session):
    order = paid_order(db_session, (1000, 3))
    body = items_body((order.items[0].id, 3))  # leaves the order fully refunded
    first = refund(as_support, order.id, body, key="used").json()
    before = counts(db_session)
    resp = refund(as_support, order.id, body, key="used", dry_run=True)
    assert resp.status_code == 200, resp.text
    preview = resp.json()
    assert preview["replayed"] is True and preview["dry_run"] is True
    assert preview["id"] == first["id"]
    assert preview["amount_cents"] == first["amount_cents"]
    assert preview["items"] == first["items"]
    assert counts(db_session) == before


def test_dry_run_with_used_key_and_other_payload_is_409(as_support, db_session):
    order = paid_order(db_session, (1000, 3))
    refund(as_support, order.id, items_body((order.items[0].id, 1)), key="used2")
    before = counts(db_session)
    err(refund(as_support, order.id, items_body((order.items[0].id, 2)), key="used2",
               dry_run=True), 409, "idempotency_key_reused")  # fmt: skip
    assert counts(db_session) == before


# --- orders.refunded_cents (migration 0004) ----------------------------------------------


def test_refund_increments_order_refunded_cents(as_manager, db_session):
    order = paid_order(db_session, (1000, 3), (500, 1))
    r1 = refund(as_manager, order.id, items_body((order.items[0].id, 1))).json()
    db_session.expire_all()
    assert db_session.get(Order, order.id).refunded_cents == r1["amount_cents"]
    refund(as_manager, order.id)
    db_session.expire_all()
    assert db_session.get(Order, order.id).refunded_cents == order.total_cents
    detail = as_manager.get(f"/api/v1/orders/{order.id}").json()
    assert detail["refunded_cents"] == order.total_cents


def test_dry_run_does_not_touch_refunded_cents(as_manager, db_session):
    order = paid_order(db_session)
    refund(as_manager, order.id, dry_run=True)
    db_session.expire_all()
    assert db_session.get(Order, order.id).refunded_cents == 0


def test_detail_refunded_cents_reads_the_column(as_analyst, db_session):
    order = paid_order(db_session)
    db_session.execute(
        update(Order).where(Order.id == order.id).values(refunded_cents=123)
    )  # no refund rows: the column is the source shown
    assert as_analyst.get(f"/api/v1/orders/{order.id}").json()["refunded_cents"] == 123


# --- review nits -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field,value",
    [
        ("order_item_id", "ID"),  # the line's id as a string
        ("order_item_id", "IDF"),  # the line's id as a float
        ("order_item_id", True),
        ("quantity", "1"),
        ("quantity", True),
        ("quantity", 1.0),
    ],
)
def test_refund_ints_are_strict(as_manager, db_session, field, value):
    order = paid_order(db_session)
    line_id = order.items[0].id
    value = {"ID": str(line_id), "IDF": float(line_id)}.get(value, value)
    item = {"order_item_id": line_id, field: value}
    err(refund(as_manager, order.id, {"reason": REASON, "items": [item]}), 422,
        "validation_error")  # fmt: skip


@pytest.mark.parametrize("key", ["a b", "tab\tkey", " lead", "x\x7f"])
def test_idempotency_key_must_be_printable_ascii(as_manager, db_session, key):
    order = paid_order(db_session)
    err(refund(as_manager, order.id, key=key), 422, "validation_error")
    assert counts(db_session)[0] == 0


def test_idempotency_key_printable_punctuation_ok(as_manager, db_session):
    order = paid_order(db_session)
    assert refund(as_manager, order.id, key="!~ord-1:2/3#{x}").status_code == 201


def test_fully_refunded_line_message(as_manager, db_session):
    order = paid_order(db_session, (1000, 1), (500, 1))
    a = order.items[0]
    refund(as_manager, order.id, items_body((a.id, None)))
    e = err(refund(as_manager, order.id, items_body((a.id, None))), 422,
            "refund_quantity_exceeds_remaining")  # fmt: skip
    assert "already fully refunded" in e["message"]
    assert "requested 0" not in e["message"]
    assert e["details"]["requested"] is None


def test_order_detail_refund_has_shipping_refund_cents(as_manager, db_session):
    order = paid_order(db_session)
    refund(as_manager, order.id)
    [r] = as_manager.get(f"/api/v1/orders/{order.id}").json()["refunds"]
    assert r["shipping_refund_cents"] == shipping_of(order)
    assert "items" not in r


# --- order_items.refunded_quantity (migration 0005) ---------------------------------------


def test_refund_increments_line_refunded_quantity(as_manager, db_session):
    order = paid_order(db_session, (1000, 3), (500, 2))
    a, b = order.items
    refund(as_manager, order.id, items_body((a.id, 2), (b.id, 1)))
    db_session.expire_all()
    assert [db_session.get(OrderItem, i.id).refunded_quantity for i in (a, b)] == [2, 1]
    refund(as_manager, order.id, dry_run=True)
    refund(as_manager, order.id)
    db_session.expire_all()
    assert [db_session.get(OrderItem, i.id).refunded_quantity for i in (a, b)] == [3, 2]


def test_detail_refunded_quantity_reads_the_column(as_analyst, db_session):
    order = paid_order(db_session, (1000, 3))
    item = order.items[0]
    db_session.execute(update(OrderItem).where(OrderItem.id == item.id).values(refunded_quantity=2))
    detail = as_analyst.get(f"/api/v1/orders/{order.id}").json()
    assert [i["refunded_quantity"] for i in detail["items"]] == [2]


def test_line_check_violation_is_409_not_500(as_manager, db_session):
    """Column ahead of the refund rows (as if a concurrent refund bypassed the lock): the
    DB CHECK refuses the increment and the API answers 409."""
    order = paid_order(db_session, (1000, 3), (500, 1))
    item = order.items[0]
    db_session.execute(update(OrderItem).where(OrderItem.id == item.id).values(refunded_quantity=3))
    e = err(refund(as_manager, order.id, items_body((item.id, 1))), 409,
            "refund_quantity_exceeds_remaining")  # fmt: skip
    assert e["details"]["order_id"] == order.id
    assert counts(db_session)[0] == 0
