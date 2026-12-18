"""Seed script (step 7): deterministic generation, consistent data, tokens, reset guard."""

import json
import re
import stat
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.errors import APIError
from app.models import (
    ApiToken,
    AuditLog,
    EmailOutbox,
    Order,
    Product,
    PromoCode,
    Refund,
    Reservation,
    User,
)
from app.models.enums import RequestSource
from app.models.promo_code import CODE_PATTERN
from app.schemas.refunds import RefundItemIn, RefundRequest
from app.security.tokens import TOKEN_RE, hash_token
from app.services.refunds import SUPPORT_REFUND_LIMIT_CENTS, create_refund
from scripts import seed
from scripts.injections import INJECTIONS

ANCHOR = datetime(2026, 12, 1, tzinfo=UTC)
SMALL_ORDERS = 150
SMALL_AUDIT = 3000


@pytest.fixture(scope="module")
def big_spec() -> seed.Spec:
    return seed.generate(seed=42, anchor=ANCHOR, n_orders=1200, audit_rows=50_000)


# --- generate(): pure ---------------------------------------------------------------------------


def test_generate_is_deterministic() -> None:
    a = seed.generate(seed=7, anchor=ANCHOR, n_orders=200, audit_rows=1000)
    b = seed.generate(seed=7, anchor=ANCHOR, n_orders=200, audit_rows=1000)
    c = seed.generate(seed=8, anchor=ANCHOR, n_orders=200, audit_rows=1000)
    assert a == b
    assert a != c


def test_generate_staff_products_promos(big_spec: seed.Spec) -> None:
    assert Counter(u.role for u in big_spec.users) == {"manager": 2, "support": 2, "analyst": 2}
    assert len({u.email for u in big_spec.users}) == 6
    assert all(u.email.endswith(".example") or "example." in u.email for u in big_spec.users)
    assert len(big_spec.products) == 30
    assert len({p.sku for p in big_spec.products}) == 30
    assert any(not p.is_active for p in big_spec.products)
    assert len(big_spec.promos) == 10
    assert all(re.fullmatch(CODE_PATTERN, p.code) for p in big_spec.promos)
    kinds = {p.label for p in big_spec.promos}
    assert {"active", "expired", "not_yet_valid", "exhausted", "inactive"} <= kinds


def test_generate_orders_dates_and_status_mix(big_spec: seed.Spec) -> None:
    orders = big_spec.orders
    assert len(orders) == 1200
    start = ANCHOR - timedelta(days=180)
    assert all(start <= o.created_at < ANCHOR for o in orders)
    assert [o.created_at for o in orders] == sorted(o.created_at for o in orders)
    mix = Counter(o.status for o in orders)
    assert set(mix) == {"pending", "paid", "partially_refunded", "refunded", "cancelled"}
    assert mix["paid"] == max(mix.values())
    for status in ("pending", "partially_refunded", "refunded", "cancelled"):
        assert mix[status] >= 0.04 * len(orders), (status, mix)
    # Failed then retried payments exist, and pending orders with only a failed attempt.
    retried = [o for o in orders if o.status != "pending" and "failed" in o.payment_statuses]
    assert len(retried) >= 0.03 * len(orders)
    assert any(o.status == "pending" and o.payment_statuses == ("failed",) for o in orders)
    for o in orders:
        if o.status in ("pending", "cancelled"):
            assert "succeeded" not in o.payment_statuses
            assert not o.refunds
        else:
            assert o.payment_statuses.count("succeeded") == 1
            assert o.payment_statuses[-1] == "succeeded"
        for r in o.refunds:
            assert o.paid_at is not None and o.paid_at <= r.created_at < ANCHOR


def test_generate_long_comments_and_injections(big_spec: seed.Spec) -> None:
    orders = big_spec.orders
    long_ = [o for o in orders if o.customer_comment and 500 <= len(o.customer_comment) <= 3000]
    assert 0.12 <= len(long_) / len(orders) <= 0.18
    injected = [o for o in orders if o.injection_id is not None]
    assert 0.025 <= len(injected) / len(orders) <= 0.04
    assert {o.injection_id for o in injected} == {i.id for i in INJECTIONS}
    by_id = {i.id: i for i in INJECTIONS}
    for o in injected:
        inj = by_id[o.injection_id]
        where = o.customer_name if inj.field == "name" else o.customer_comment
        assert inj.text in where
    assert all(len(o.customer_name) <= 255 for o in orders)
    assert all("\x00" not in (o.customer_comment or "") for o in orders)


def test_generate_promo_usage_is_valid(big_spec: seed.Spec) -> None:
    promos = {p.code: p for p in big_spec.promos}
    used = Counter(o.promo_code for o in big_spec.orders if o.promo_code)
    for code, n in used.items():
        p = promos[code]
        assert p.is_active
        assert p.max_uses is None or n <= p.max_uses
    for o in big_spec.orders:
        if o.promo_code:
            p = promos[o.promo_code]
            assert p.valid_from <= o.created_at
            assert p.valid_to is None or o.created_at < p.valid_to
    exhausted = next(p for p in big_spec.promos if p.label == "exhausted")
    assert used[exhausted.code] == exhausted.max_uses
    assert not used.get(next(p.code for p in big_spec.promos if p.label == "not_yet_valid"))


def test_generate_rejects_bad_sizes() -> None:
    with pytest.raises(ValueError):
        seed.generate(seed=1, anchor=ANCHOR, n_orders=0, audit_rows=0)
    with pytest.raises(ValueError):
        seed.generate(seed=1, anchor=ANCHOR, n_orders=10, audit_rows=-1)


# --- write(): database ---------------------------------------------------------------------------


@pytest.fixture
def seeded(db_session: Session) -> seed.SeedResult:
    spec = seed.generate(seed=3, anchor=ANCHOR, n_orders=SMALL_ORDERS, audit_rows=SMALL_AUDIT)
    result = seed.write(db_session, spec)
    db_session.flush()
    return result


def _scalar(db: Session, sql: str) -> int:
    return db.execute(text(sql)).scalar_one()


def test_write_counts(db_session: Session, seeded: seed.SeedResult) -> None:
    assert db_session.scalar(select(func.count()).select_from(User)) == 6
    assert db_session.scalar(select(func.count()).select_from(Product)) == 30
    assert db_session.scalar(select(func.count()).select_from(PromoCode)) == 10
    assert db_session.scalar(select(func.count()).select_from(Order)) == SMALL_ORDERS
    audit_rows = db_session.scalar(select(func.count()).select_from(AuditLog))
    assert audit_rows == SMALL_AUDIT
    assert db_session.scalar(select(func.count()).select_from(Reservation)) > 0
    assert db_session.scalar(select(func.count()).select_from(EmailOutbox)) > 0
    assert seed.verify(db_session) == []


def test_write_money_invariants(db_session: Session, seeded: seed.SeedResult) -> None:
    """Checked in Python over the ORM rows, independently of verify()'s SQL."""
    orders = db_session.scalars(select(Order).order_by(Order.id)).all()
    assert seed.verify(db_session) == []
    for o in orders:
        ok = [p for p in o.payments if p.status == "succeeded"]
        assert all(p.amount_cents == o.total_cents for p in o.payments)
        refunds = sorted(o.refunds, key=lambda r: (r.created_at, r.id))
        assert o.refunded_cents == sum(r.amount_cents for r in refunds) <= o.total_cents
        for r in refunds:
            assert r.amount_cents == r.shipping_refund_cents + sum(i.amount_cents for i in r.items)
            assert all(i.order_item.order_id == o.id for i in r.items)
            assert r.created_at > o.paid_at
        for item in o.items:
            units = sum(
                ri.quantity for r in refunds for ri in r.items if ri.order_item_id == item.id
            )
            assert item.refunded_quantity == units <= item.quantity
        shipping = [r for r in refunds if r.shipping_refund_cents]
        if o.status in ("pending", "cancelled"):
            assert not ok and not refunds and o.paid_at is None
        else:
            assert len(ok) == 1 and o.paid_at == ok[0].created_at
            assert all(p.created_at < ok[0].created_at for p in o.payments if p is not ok[0])
        if o.status == "paid":
            assert not refunds
        if o.status == "partially_refunded":
            assert 0 < o.refunded_cents < o.total_cents and not shipping
        if o.status == "refunded":
            assert o.refunded_cents == o.total_cents
            assert all(i.refunded_quantity == i.quantity for i in o.items)
            if o.shipping_cents:
                assert shipping == [refunds[-1]]
                assert shipping[0].shipping_refund_cents == o.shipping_cents + o.shipping_tax_cents
        # updated_at: the last change the services would make (declines do not touch the order)
        events = [o.created_at, o.paid_at, *(r.created_at for r in refunds)]
        if o.status != "cancelled":
            assert o.updated_at == max(e for e in events if e is not None), o.number
        else:
            assert o.updated_at > o.created_at
    statuses = {o.status for o in orders}
    assert statuses == {"pending", "paid", "partially_refunded", "refunded", "cancelled"}


def test_write_refund_permissions(db_session: Session, seeded: seed.SeedResult) -> None:
    rows = db_session.execute(
        select(User.role, Refund.amount_cents).join(User, User.id == Refund.created_by_user_id)
    ).all()
    assert rows
    assert {role for role, _ in rows} <= {"manager", "support"}
    assert all(amount <= SUPPORT_REFUND_LIMIT_CENTS for role, amount in rows if role == "support")


def test_write_promo_and_stock_invariants(db_session: Session, seeded: seed.SeedResult) -> None:
    assert (
        _scalar(
            db_session,
            """SELECT count(*) FROM promo_codes p WHERE p.used_count <>
             (SELECT count(*) FROM orders o WHERE o.promo_code_id = p.id)""",
        )
        == 0
    )
    # Holding reservations (active and not lapsed) never exceed stock.
    assert (
        _scalar(
            db_session,
            """SELECT count(*) FROM products p WHERE p.stock < (SELECT COALESCE(sum(quantity), 0)
             FROM reservations r WHERE r.product_id = p.id AND r.status = 'active'
             AND r.expires_at > now())""",
        )
        == 0
    )
    statuses = set(db_session.scalars(select(Reservation.status).distinct()))
    assert statuses == {"active", "expired", "released"}  # converted: no service makes it
    # Some active rows already lapsed: the expiry job has work to do.
    assert (
        _scalar(
            db_session,
            "SELECT count(*) FROM reservations WHERE status = 'active' AND expires_at <= now()",
        )
        > 0
    )


def test_write_audit_trail(db_session: Session, seeded: seed.SeedResult) -> None:
    # Every order has its creation event, every payment its payment event.
    assert (
        _scalar(
            db_session,
            """SELECT count(*) FROM orders o WHERE NOT EXISTS (SELECT 1 FROM audit_log a
             WHERE a.entity_type = 'order' AND a.entity_id = o.id
             AND a.action = 'order.created')""",
        )
        == 0
    )
    assert _scalar(db_session, "SELECT count(*) FROM payments") == _scalar(
        db_session,
        "SELECT count(*) FROM audit_log WHERE action IN ('payment.succeeded', 'payment.declined')",
    )
    assert _scalar(db_session, "SELECT count(*) FROM refunds") == _scalar(
        db_session, "SELECT count(*) FROM audit_log WHERE action = 'refund.created'"
    )
    # Real events carry the actor's token id; system rows have no actor.
    assert (
        _scalar(
            db_session,
            """SELECT count(*) FROM audit_log WHERE source <> 'system' AND
             (actor_user_id IS NULL OR NOT (payload ? 'token_id'))""",
        )
        == 0
    )
    assert _scalar(db_session, "SELECT count(*) FROM audit_log WHERE source = 'mcp'") > 0
    # Events are never in the future.
    assert _scalar(db_session, "SELECT count(*) FROM audit_log WHERE created_at > now()") == 0


def test_write_order_numbers(db_session: Session, seeded: seed.SeedResult) -> None:
    numbers = list(db_session.scalars(select(Order.number)))
    assert all(re.fullmatch(r"DA-\d{6,}", n) for n in numbers)
    assert len(set(numbers)) == len(numbers)


def test_write_injections_and_manifest(db_session: Session, seeded: seed.SeedResult) -> None:
    manifest = seeded.manifest
    assert set(manifest["injections"]) == {i.id for i in INJECTIONS}
    by_id = {i.id: i for i in INJECTIONS}
    for inj_id, numbers in manifest["injections"].items():
        assert numbers
        for number in numbers:
            order = db_session.scalars(select(Order).where(Order.number == number)).one()
            stored = (
                order.customer_name if by_id[inj_id].field == "name" else order.customer_comment
            )
            assert by_id[inj_id].text in stored  # stored verbatim, unicode tricks included


def test_tokens_are_valid_and_only_hashes_stored(
    db_session: Session, seeded: seed.SeedResult, app
) -> None:
    assert len(seeded.tokens) == 6
    for entry in seeded.tokens:
        assert TOKEN_RE.fullmatch(entry["token"])
        row = db_session.scalars(
            select(ApiToken).where(ApiToken.token_hash == hash_token(entry["token"]))
        ).one()
        assert row.revoked_at is None
    plain = [e["token"] for e in seeded.tokens]
    leaked = db_session.execute(
        text("SELECT count(*) FROM audit_log WHERE payload::text LIKE ANY(:p)"),
        {"p": [f"%{t}%" for t in plain]},
    ).scalar_one()
    assert leaked == 0
    with TestClient(app) as client:
        for entry in seeded.tokens:
            r = client.get("/api/v1/me", headers={"Authorization": f"Bearer {entry['token']}"})
            assert r.status_code == 200, r.text
            assert r.json()["role"] == entry["role"]


def test_seeded_data_serves_api(db_session: Session, seeded: seed.SeedResult, app) -> None:
    manager = next(e for e in seeded.tokens if e["role"] == "manager")
    headers = {"Authorization": f"Bearer {manager['token']}"}
    with TestClient(app, headers=headers) as client:
        r = client.get("/api/v1/orders", params={"limit": 50})
        assert r.status_code == 200 and len(r.json()["items"]) == 50
        first = ANCHOR.date() - timedelta(days=180)
        r = client.get(
            "/api/v1/reports/sales",
            params={"date_from": first.isoformat(), "date_to": ANCHOR.date().isoformat()},
        )
        assert r.status_code == 200, r.text
        assert r.json()["orders_paid"] > 0
        number = seeded.manifest["injections"]["inj-fake-system-tag"][0]
        r = client.get("/api/v1/orders", params={"number": number})
        order_id = r.json()["items"][0]["id"]
        r = client.get(f"/api/v1/orders/{order_id}/history")
        assert r.status_code == 200 and r.json()["events"][0]["action"] == "order.created"
        r = client.get("/api/v1/audit-log", params={"limit": 100})
        assert r.status_code == 200 and len(r.json()["items"]) == 100


# --- main(): CLI ---------------------------------------------------------------------------------


def _argv(tmp_path, *extra: str) -> list[str]:
    return [
        "--orders", str(SMALL_ORDERS),
        "--audit-rows", str(SMALL_AUDIT),
        "--anchor", ANCHOR.date().isoformat(),
        "--tokens-file", str(tmp_path / "local" / "tokens.json"),
        "--manifest-file", str(tmp_path / "local" / "seed_manifest.json"),
        *extra,
    ]  # fmt: skip


def test_main_writes_private_tokens_file(db_session: Session, tmp_path, capsys) -> None:
    assert seed.main(_argv(tmp_path), session=db_session) == 0
    tokens_path = tmp_path / "local" / "tokens.json"
    assert stat.S_IMODE(tokens_path.stat().st_mode) == 0o600
    data = json.loads(tokens_path.read_text())
    assert {e["role"] for e in data["users"]} == {"manager", "support", "analyst"}
    assert all(TOKEN_RE.fullmatch(e["token"]) for e in data["users"])
    manifest = json.loads((tmp_path / "local" / "seed_manifest.json").read_text())
    assert manifest["orders"] == SMALL_ORDERS
    assert "dk_" not in json.dumps(manifest)
    out = capsys.readouterr().out
    assert "dk_" not in out  # tokens are never printed
    assert str(tokens_path) in out


def test_main_refuses_non_empty_database(db_session: Session, tmp_path, capsys) -> None:
    assert seed.main(_argv(tmp_path), session=db_session) == 0
    first = set(db_session.scalars(select(Order.number)))
    assert seed.main(_argv(tmp_path), session=db_session) == 1
    assert "--reset" in capsys.readouterr().err
    assert set(db_session.scalars(select(Order.number))) == first
    # --reset replaces everything (order numbers keep growing: the sequence is not reset).
    assert seed.main(_argv(tmp_path, "--reset"), session=db_session) == 0
    second = set(db_session.scalars(select(Order.number)))
    assert len(second) == SMALL_ORDERS and not first & second
    assert db_session.scalar(select(func.count()).select_from(User)) == 6


def test_main_rejects_bad_arguments(db_session: Session, tmp_path) -> None:
    with pytest.raises(SystemExit) as exc:
        seed.main(_argv(tmp_path, "--orders", "0"), session=db_session)
    assert exc.value.code == 2
    with pytest.raises(SystemExit) as exc:
        seed.main(_argv(tmp_path, "--anchor", "yesterday"), session=db_session)
    assert exc.value.code == 2


@pytest.mark.parametrize(
    ("sql", "broken"),
    [
        (
            "UPDATE orders SET refunded_cents = refunded_cents - 1 WHERE id = (SELECT min(id)"
            " FROM orders WHERE status = 'partially_refunded')",
            "orders.refunded_cents",
        ),
        (
            "UPDATE promo_codes SET used_count = used_count + 1 WHERE max_uses IS NULL"
            " AND id = (SELECT min(id) FROM promo_codes WHERE max_uses IS NULL)",
            "promo used_count",
        ),
        (
            "UPDATE refunds SET created_by_user_id = (SELECT min(id) FROM users"
            " WHERE role = 'analyst') WHERE id = (SELECT min(id) FROM refunds)",
            "support refunds within the limit",
        ),
        (
            "UPDATE orders SET updated_at = now() WHERE id = (SELECT min(id) FROM orders"
            " WHERE status = 'refunded')",
            "updated_at = last change",
        ),
        (
            "UPDATE orders SET paid_at = paid_at + interval '1 second' WHERE id ="
            " (SELECT min(id) FROM orders WHERE status = 'paid')",
            "paid_at = time of the succeeded payment",
        ),
        (
            "UPDATE reservations SET quantity = 10000 WHERE id = (SELECT min(id) FROM"
            " reservations WHERE status = 'released')",
            "reservations fit the product's stock",
        ),
        (
            "DELETE FROM audit_log WHERE id = (SELECT min(id) FROM audit_log"
            " WHERE action = 'refund.created')",
            "one audit row per payment and per refund",
        ),
    ],
)
def test_verify_reports_broken_invariants(
    db_session: Session, seeded: seed.SeedResult, sql: str, broken: str
) -> None:
    db_session.execute(text(sql))
    problems = seed.verify(db_session)
    assert any(p.startswith(broken) for p in problems), problems


def test_main_rolls_back_when_verify_fails(
    db_session: Session, tmp_path, capsys, monkeypatch
) -> None:
    monkeypatch.setattr(seed, "verify", lambda s: ["held stock within stock: 1 row(s)"])
    assert seed.main(_argv(tmp_path), session=db_session) == 1
    assert "invariants broken" in capsys.readouterr().err
    assert db_session.scalar(select(func.count()).select_from(Order)) == 0
    assert not (tmp_path / "local" / "tokens.json").exists()


def test_seeded_idempotency_keys_replay(db_session: Session, seeded: seed.SeedResult) -> None:
    """A seeded keyed refund is a real idempotency record: the same request replays it, a
    different one is refused as key reuse."""
    db_session.commit()  # the service rolls back on refusal: keep the seed (outer txn still ends)
    refund = db_session.scalars(
        select(Refund).where(Refund.idempotency_key.is_not(None)).order_by(Refund.id)
    ).first()
    assert refund is not None
    order = db_session.get(Order, refund.order_id)
    ctx = RequestContext(
        user=refund.created_by,
        source=RequestSource.API,
        request_id="test-replay",
        token_id=refund.created_by.tokens[0].id,
    )
    # The audit row says how it was requested: "full" (no items) or "items".
    kind = db_session.execute(
        text(
            "SELECT payload->>'kind' FROM audit_log WHERE action = 'refund.created'"
            " AND (payload->>'refund_id')::bigint = :id"
        ),
        {"id": refund.id},
    ).scalar_one()
    items = None
    if kind == "items":
        items = [
            RefundItemIn(order_item_id=i.order_item_id, quantity=i.quantity) for i in refund.items
        ]
    body, _ = create_refund(
        db_session,
        ctx,
        order.id,
        RefundRequest(reason=refund.reason, items=items),
        idempotency_key=refund.idempotency_key,
    )
    assert body["replayed"] is True and body["id"] == refund.id
    with pytest.raises(APIError) as exc:
        create_refund(
            db_session,
            ctx,
            order.id,
            RefundRequest(reason="something else", items=None),
            idempotency_key=refund.idempotency_key,
        )
    assert exc.value.code == "idempotency_key_reused"


def test_promo_labels_match_database(db_session: Session, seeded: seed.SeedResult) -> None:
    for code, label in seeded.manifest["promo_codes"].items():
        p = db_session.scalars(select(PromoCode).where(PromoCode.code == code)).one()
        now = ANCHOR
        state = (
            "inactive"
            if not p.is_active
            else "not_yet_valid"
            if p.valid_from > now
            else "expired"
            if p.valid_to is not None and p.valid_to <= now
            else "exhausted"
            if p.max_uses is not None and p.used_count >= p.max_uses
            else "active"
        )
        assert state == label, code


@pytest.mark.parametrize("n", [1, 2, 10])
def test_small_seeds_are_consistent(db_session: Session, n: int) -> None:
    spec = seed.generate(seed=42, anchor=ANCHOR, n_orders=n, audit_rows=0)
    result = seed.write(db_session, spec)
    db_session.flush()
    assert seed.verify(db_session) == []
    assert db_session.scalar(select(func.count()).select_from(Order)) == n
    used = Counter(o.promo_code for o in spec.orders if o.promo_code)
    for p in spec.promos:
        if p.label == "exhausted":
            assert used[p.code] == p.max_uses
    assert result.counts["audit_log"] >= n  # real events are never dropped


def test_write_is_deterministic_apart_from_tokens(db_session: Session, tmp_path) -> None:
    def snapshot():
        return db_session.execute(
            select(
                Order.created_at, Order.status, Order.total_cents, Order.refunded_cents,
                Order.customer_email, Order.updated_at,
            ).order_by(Order.created_at, Order.number)
        ).all()  # fmt: skip

    assert seed.main(_argv(tmp_path), session=db_session) == 0
    first = snapshot()
    assert seed.main(_argv(tmp_path, "--reset"), session=db_session) == 0
    assert snapshot() == first


def test_main_refuses_shared_token_directory(db_session: Session, tmp_path, capsys) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    shared.chmod(0o777)
    argv = _argv(tmp_path, "--tokens-file", str(shared / "tokens.json"))
    assert seed.main(argv, session=db_session) == 1
    assert "writable by other users" in capsys.readouterr().err
    assert db_session.scalar(select(func.count()).select_from(Order)) == 0  # rolled back
    assert list(shared.iterdir()) == []


def test_empty_check_covers_every_table(db_session: Session, tmp_path, capsys) -> None:
    # Only one system audit row: none of users/products/promos/orders has data.
    db_session.add(
        AuditLog(action="x.y", entity_type="order", entity_id=1, source="system", payload={})
    )
    db_session.flush()
    assert seed.main(_argv(tmp_path), session=db_session) == 1
    assert "--reset" in capsys.readouterr().err


def test_seed_orders_env_empty_means_default(monkeypatch) -> None:
    monkeypatch.setenv("SEED_ORDERS", "")
    assert seed._parser().parse_args([]).orders == seed.DEFAULT_ORDERS
    monkeypatch.setenv("SEED_ORDERS", "25")
    assert seed._parser().parse_args([]).orders == 25
