"""Promo max_uses under concurrent POST /orders (real commits, separate sessions)."""

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.models import AuditLog, Order, PromoCode
from app.models.enums import PromoKind, UserRole
from app.security.tokens import generate_token
from tests import factories as f

MAX_USES = 3
EXTRA = 5


def test_promo_max_uses_holds_under_concurrency(committed_db):
    with committed_db() as s:
        user = f.make_user(s, role=UserRole.SUPPORT)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        product = f.make_product(s, unit_price_cents=2500)
        promo = f.make_promo_code(
            s, code="RUSH", kind=PromoKind.FIXED, amount_cents=500, max_uses=MAX_USES
        )
        s.commit()
        product_id, promo_id = product.id, promo.id

    app = committed_db.app
    workers = MAX_USES + EXTRA
    barrier = threading.Barrier(workers)
    body = {
        "customer_email": "rush@example.com",
        "customer_name": "Rush",
        "items": [{"product_id": product_id, "quantity": 1}],
        "promo_code": "rush",
    }

    def place_order(_):
        with TestClient(app, headers={"Authorization": f"Bearer {token}"}) as c:
            barrier.wait(timeout=10)
            resp = c.post("/api/v1/orders", json=body)
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(place_order, range(workers)))

    created = [b for status, b in results if status == 201]
    rejected = [b for status, b in results if status != 201]
    assert len(created) == MAX_USES, results
    assert len(rejected) == EXTRA
    assert {b["error"]["code"] for b in rejected} == {"promo_exhausted"}
    assert len({b["number"] for b in created}) == MAX_USES

    with committed_db() as s:
        assert s.get(PromoCode, promo_id).used_count == MAX_USES
        assert s.scalar(select(func.count()).select_from(Order)) == MAX_USES
        assert (
            s.scalar(
                select(func.count()).select_from(AuditLog).where(AuditLog.action == "order.created")
            )
            == MAX_USES
        )


def test_committed_db_starts_empty(committed_db):
    """Truncation after the previous test: nothing committed leaks into the next one."""
    with committed_db() as s:
        assert s.scalar(select(func.count()).select_from(PromoCode)) == 0
        assert s.scalar(select(func.count()).select_from(Order)) == 0
