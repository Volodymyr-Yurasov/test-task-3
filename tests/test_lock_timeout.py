"""API DB sessions give up waiting for a row lock after lock_timeout: 503, not a hang."""

import time
from collections.abc import Iterator

from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app import db as app_db
from app.db import get_db
from app.models import Order
from app.models.enums import UserRole
from app.security.tokens import generate_token
from tests import factories as f


def test_app_engine_sets_lock_timeout_5s():
    with app_db.get_engine().connect() as conn:
        assert conn.execute(text("SHOW lock_timeout")).scalar_one() == "5s"


def test_make_engine_lock_timeout_is_configurable(test_database_url):
    eng = app_db.make_engine(test_database_url, lock_timeout_ms=250)
    try:
        with eng.connect() as conn:
            assert conn.execute(text("SHOW lock_timeout")).scalar_one() == "250ms"
    finally:
        eng.dispose()


def test_busy_order_gives_503(committed_db, test_database_url):
    with committed_db() as s:
        user = f.make_user(s, role=UserRole.MANAGER)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        order = f.make_paid_order(s)
        s.commit()
        order_id = order.id

    eng = app_db.make_engine(test_database_url, lock_timeout_ms=300)
    sm = sessionmaker(bind=eng, expire_on_commit=False)

    def _get_db() -> Iterator[Session]:
        with sm() as session:
            yield session

    committed_db.app.dependency_overrides[get_db] = _get_db
    holder = committed_db()
    try:
        holder.execute(select(Order).where(Order.id == order_id).with_for_update())
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            started = time.monotonic()
            resp = c.post(f"/api/v1/orders/{order_id}/refunds", json={"reason": "busy"})
            elapsed = time.monotonic() - started
        assert resp.status_code == 503, resp.text
        e = resp.json()["error"]
        assert e["code"] == "lock_timeout"
        assert e["hint"] == "The order is busy; retry shortly."
        assert elapsed < 3
    finally:
        holder.rollback()
        holder.close()
        eng.dispose()
    with committed_db() as s:
        assert s.get(Order, order_id).refunded_cents == 0
