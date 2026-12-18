"""Concurrent reservations for the last units of a product (real commits, separate sessions)."""

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.models import Reservation
from app.models.enums import UserRole
from app.security.tokens import generate_token
from tests import factories as f

STOCK = 3
WORKERS = 10


def test_parallel_reservations_never_oversell(committed_db):
    with committed_db() as s:
        user = f.make_user(s, role=UserRole.SUPPORT)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        product = f.make_product(s, stock=STOCK)
        s.commit()
        product_id = product.id

    barrier = threading.Barrier(WORKERS)

    def attempt(_):
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            barrier.wait(timeout=10)
            resp = c.post("/api/v1/reservations", json={"product_id": product_id, "quantity": 1})
            return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(attempt, range(WORKERS)))

    statuses = sorted(s for s, _ in results)
    assert statuses == [201] * STOCK + [409] * (WORKERS - STOCK), results
    assert {b["error"]["code"] for s, b in results if s == 409} == {"insufficient_stock"}
    with committed_db() as s:
        held = s.scalar(
            select(func.coalesce(func.sum(Reservation.quantity), 0)).where(
                Reservation.product_id == product_id, Reservation.status == "active"
            )
        )
        assert held == STOCK
