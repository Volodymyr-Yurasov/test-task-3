# Endpoint review checklist

Go through it before calling an endpoint done. Each line says where the convention comes from.

## Contract

- [ ] Method and status match the action: read `GET` 200, create `POST` 201, queued action 202,
      an action on an existing resource that returns it 200
      (`POST /reservations/{id}/release`; a second release is 409 `reservation_not_active`).
- [ ] Path is plural nouns under `/api/v1`, ids as path params: `/orders/{order_id}/notes`.
- [ ] `response_model` set; the test asserts the exact set of returned keys (no leaked fields
      such as `token_hash`, internal ids the role must not see, or customer data a list
      doesn't need).
- [ ] Docstring: what, roles, the main rules, error codes. It is the OpenAPI description, and
      the deskapi-mcp server's tool descriptions are written from it.
- [ ] `responses={409: {"description": "<error_code>"}, ...}` lists the non-422 errors.
- [ ] Row added to the matrix in `docs/PLAN.md` §3 and to `MATRIX` in the test.

## Input

- [ ] Request bodies: `ConfigDict(extra="forbid")`; numbers `strict=True` where a string
      must not be coerced; every int bounded (`le=DB_INT_MAX` for ids); text `DbSafeStr` with
      `max_length` (no NUL bytes: `tests/test_input_hardening.py`).
- [ ] Path ids use a bounded alias (`OrderId`, `ReservationId`): `0`, `-1`, `2**63` → 422.
- [ ] Dates: `DateQuery` from `app/api/v1/orders.py` (UTC days, bounded years);
      a range checks `date_from <= date_to` (422 `invalid_date_range`).
- [ ] Lists: `limit` `Query(ge=1, le=100)`, default 20; `cursor` opaque, from
      `app/services/cursor.py`; forged cursor → 400 `invalid_cursor`. Never OFFSET.

## Behaviour

- [ ] Errors are `APIError(status, code, message, hint, details)`: `code` is snake_case and
      stable (clients and the MCP server match on it); `message` says what happened with ids;
      `hint` says what to do; `details` has the machine-readable facts.
- [ ] Not found is 404 `<thing>_not_found`; state conflicts are 409; business-rule
      violations on valid input are 422 or 409 as the PLAN says.
- [ ] Writes: one transaction; `audit.record(db, ctx, "<entity>.<verb>", entity_type,
      entity_id, payload)` before the single `commit()`; `rollback()` on any exception.
      Payload holds ids and facts, never free text from customers or secrets.
- [ ] Concurrency: the row you decide on is locked (`lock_order`, `SELECT ... FOR UPDATE`)
      or the invariant is a DB constraint; there is a concurrency test for racing writes.
- [ ] Destructive or money-moving actions: `dry_run` and `Idempotency-Key` like
      `POST /orders/{id}/refunds`; the deskapi-mcp server relies on both.
- [ ] Money: integer cents, no float (`check_money.py`, deskapi-money skill).
- [ ] Time: the DB clock (`func.now()`) for anything compared with stored timestamps.

## Responses for agents (deskapi-mcp)

- [ ] Lists return only what a caller needs to pick an item; details live in `GET /<x>/{id}`.
      Large or nested data is paginated, not inlined.
- [ ] Customer free text (`customer_comment`, `customer_name`) is returned as data and never
      used to decide anything in the service.

## Tests

- [ ] `tests/test_<area>_api.py`: happy path with exact values; each error code; validation
      (422) for bodies, path ids and query params; audit row with `source` `mcp` via
      `X-DeskAPI-Client`; pagination across two pages.
- [ ] `python3 .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py` has no errors
      (`make check-endpoints`; it also runs in CI).
- [ ] `make check-api` passes after `make api-snapshot`; `docs/openapi.json` is in the commit.
- [ ] `make test` and `make lint` pass; the route shows up correctly in `/docs`.
