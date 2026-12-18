# Writing a concurrency test

Use one when two requests can race on the same rows: refunds of one order, promo
`max_uses`, product stock (reservations), receipt resends. Examples to copy:
`tests/test_refund_concurrency.py` (its `_setup` / `_run` helpers do the arrange and the
parallel calls), `test_promo_concurrency.py`, `test_reservation_concurrency.py`,
`test_receipt_concurrency.py`.

## Why `committed_db`

`db_session` keeps everything in one rolled-back transaction, so parallel requests would
share it and never conflict. `committed_db` gives each request its own session and really
commits, so Postgres locking is what is tested. It truncates every table afterwards.

## Recipe

```python
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from app.models.enums import UserRole
from app.security.tokens import generate_token
from tests import factories as f


def test_two_parallel_full_refunds(committed_db):
    # 1. Arrange in a committed session; keep only ids (objects die with the session).
    with committed_db() as s:
        user = f.make_user(s, role=UserRole.MANAGER)
        token = generate_token()
        f.make_api_token(s, user=user, plaintext=token)
        order = f.make_paid_order(s, items=[(f.make_product(s, unit_price_cents=1999), 2)])
        s.commit()
        order_id, total = order.id, order.total_cents

    # 2. Start N requests at the same moment.
    n = 2
    barrier = threading.Barrier(n)

    def one(_):
        with TestClient(committed_db.app, headers={"Authorization": f"Bearer {token}"}) as c:
            barrier.wait(timeout=10)
            r = c.post(f"/api/v1/orders/{order_id}/refunds", json={"reason": "race"})
            return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=n) as pool:
        results = list(pool.map(one, range(n)))

    # 3. Assert the outcome set AND the database invariant, in a fresh session.
    assert sorted(st for st, _ in results) == [201, 409], results
    with committed_db() as s:
        ...  # sum of refunds == total, exactly one audit row, order status REFUNDED
```

## Rules

- **Assert the invariant in the DB**, not just status codes: totals never exceed what was
  paid, `max_uses` never exceeded, stock never negative, one audit row per success.
- **Status codes as a sorted list** (`[201, 409]`), because thread order is random.
- **Enough workers to lose**: more requests than the limit (e.g. `max_uses + 5`).
- **Barrier with a timeout** so a bug fails the test instead of hanging CI.
- **Close every session** (`with committed_db() as s:`). `committed_db` uses the test
  engine, which has **no** `lock_timeout`: a leaked session holding a lock makes the next
  request wait forever (only the cleanup TRUNCATE gives up after 5 s). The barrier timeout
  does not help once the threads are past it (there is no pytest-timeout), so run a new
  concurrency test alone first; a hang there means a leaked session.
- **Never mix** `committed_db` with `db_session` / `as_*`: those rows are in an uncommitted
  transaction the committed sessions cannot see.
- Run it a few times before trusting it (there is no pytest-repeat):
  `for i in 1 2 3 4 5; do docker compose run --rm -T api pytest -q tests/test_x_concurrency.py || break; done`.

## Testing lock waits (503)

To test what the API does when a lock is held, don't rely on `committed_db`. Override
`get_db` with an engine that has a short `lock_timeout`, as `tests/test_lock_timeout.py`
does: `app_db.make_engine(test_database_url, lock_timeout_ms=300)`, hold the row lock in a
second session, and expect 503.
