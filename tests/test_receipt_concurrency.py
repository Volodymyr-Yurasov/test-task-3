"""Concurrent receipt resends for one order: exactly one is queued (real commits)."""

import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.models import EmailOutbox
from app.models.enums import UserRole
from app.security.tokens import generate_token
from tests import factories as f

WORKERS = 8


def test_parallel_resends_queue_one_receipt(committed_db):
    with committed_db() as s:
        user = f.make_user(s, role=UserRole.SUPPORT)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        order = f.make_paid_order(s)
        s.commit()
        order_id = order.id

    barrier = threading.Barrier(WORKERS)

    def attempt(_):
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            barrier.wait(timeout=10)
            return c.post(f"/api/v1/orders/{order_id}/receipt/resend").status_code

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        statuses = sorted(pool.map(attempt, range(WORKERS)))

    assert statuses == [202] + [429] * (WORKERS - 1)
    with committed_db() as s:
        assert s.scalar(select(func.count()).select_from(EmailOutbox)) == 1
