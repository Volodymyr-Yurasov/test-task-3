# Fixtures and factories

All fixtures are in `tests/conftest.py`; factories in `tests/factories.py`.

## Session-wide

| Fixture | What it does |
|---|---|
| `test_database_url` (autouse) | Reads `TEST_DATABASE_URL`, checks it with `tests/db_safety.py`, points the app's `DATABASE_URL` at it for the whole session |
| `engine` | Drops and recreates the `public` schema, then `alembic upgrade head`. Once per session |
| `alembic_config` | Alembic config bound to the test DB, for migration tests (`command.downgrade(alembic_config, "0002")`) |

## Per test

| Fixture | What it does | Notes |
|---|---|---|
| `db_session` | Session in an outer transaction that is always rolled back; `commit()` only releases a SAVEPOINT | Default for everything |
| `app` | `create_app()` with `get_db` overridden to `db_session` | |
| `client` | `TestClient(app)`, anonymous | |
| `as_manager` / `as_support` / `as_analyst` | `TestClient` with a fresh user of that role and a Bearer token; `c.user`, `c.token` | Same transaction as `db_session`: rows you create there are visible |
| `probe_app` / `probe_client` | App with test-only routes from `tests/probe.py` (`/_probe/...`); unhandled errors become 500 | For auth and error-handler tests |
| `committed_db` | `CommittedDB`: `committed_db()` returns a session that really commits; `committed_db.app` gives every request its own session; all tables truncated afterwards | Only for concurrency. Not with `db_session` / `as_*` |

## Factories

Each flushes and returns the object. Keyword arguments override defaults.

```python
from tests import factories as f

user = f.make_user(db_session, role=UserRole.MANAGER)
f.make_api_token(db_session, user=user, plaintext=token)  # token from generate_token()
p = f.make_product(db_session, unit_price_cents=1999, stock=100)
order = f.make_order(db_session, items=[(p, 2)], promo_code=None)  # PENDING; amounts via pricing
paid = f.make_paid_order(db_session, items=[(p, 1)])  # + succeeded payment
f.make_refund(db_session, payment=paid.payments[0], items=[(paid.items[0], 1)])
f.make_promo_code(db_session, kind=PromoKind.FIXED, amount_cents=500, max_uses=3)
f.make_reservation(db_session, product=p)
f.make_audit_log(db_session, action="order.viewed")
f.make_email_outbox(db_session, order=paid)
```

`make_order` takes its number from the DB sequence and computes every amount with
`app.services.pricing`, so tests never duplicate the pricing rules. Assert against
`order.total_cents`, not a number you calculated by hand.

## Patterns already in the suite

- Permission matrix, every route × role: `tests/test_permissions_matrix.py` (`MATRIX`,
  `test_matrix_covers_every_route`, `test_support_refund_limit`).
- Constraint violations: `assert_violates` in `tests/test_constraints.py`.
- One migration up/down with data: `tests/test_migration_0003.py`.
- Error envelope: `{"error": {"code": ..., ...}}`; assert `resp.json()["error"]["code"]`.
