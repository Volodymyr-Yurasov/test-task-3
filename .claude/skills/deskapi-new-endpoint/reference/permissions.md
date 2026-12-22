# Roles and the permission matrix

## How a request is authorised

1. **401** `unauthorized`: `app/main.py` adds `Depends(current_user)` to the whole `/api/v1`
   router. Every route gets it; `tests/test_router_auth.py` checks that none escapes.
2. **403** `forbidden`: your route's role decision, `require_role(UserRole.X, ...)`. The error
   carries `details={"required_roles": [...], "role": "<caller>"}`.
3. Business limits inside a role are the service's job, not the router's: support may refund
   at most `SUPPORT_REFUND_LIMIT_CENTS` (403 `refund_limit_exceeded`), managers have no cap.

`X-DeskAPI-Client: mcp` only labels the request in the audit log (`source`). It is not a
permission: never branch on it to allow anything.

## Ways to state the role

| Who | How | Example |
|---|---|---|
| Any role, on purpose | a `_user: CurrentUser` parameter | `GET /orders` |
| Support + manager | `dependencies=[SupportOrManager]` (alias in `app/api/v1/orders.py`) | `POST /orders` |
| Analyst + manager | `dependencies=[AnalystOrManager]` (alias in `app/api/v1/reports.py`) | `GET /reports/sales` |
| One role | `dependencies=[Depends(require_role(UserRole.MANAGER))]` | `POST /promo-codes` |
| A denial that must be audited | a guard function in `dependencies` | `refund_role_guard` |

Reuse an alias instead of writing a new `require_role` with the same roles.

check_endpoints.py reads all of these, plus `APIRouter(dependencies=...)`,
`include_router(..., prefix=, dependencies=)` in app/main.py, `Security(...)` and tuple
`dependencies=(...)`. It does not see a role decided inside the endpoint body or the service
(don't do that), or a path that is not a string literal (R112).

## 403 before 422, and guards with side effects

Put the role in the route's `dependencies=[...]`: they run before FastAPI reports body or
parameter validation errors, so a denied role gets 403 even when the body parses but fails
validation (checked: `POST /promo-codes` as support and `POST /orders` as analyst with a bogus
field, and a non-numeric order id as analyst, all 403). A body that is not JSON at all is
rejected with 422 while parsing, before auth and role checks.

Write a guard function only when the denial itself must do something, e.g. be audited:
`refund_role_guard` in `app/api/v1/refunds.py` records `refund.denied`. A guard cannot use the
endpoint's validated parameters, so it reads the raw request (`request.path_params`) and must
tolerate garbage there.

## The matrix test

`tests/test_permissions_matrix.py`:

- `MATRIX` has one `Call(method, path_template, allowed, ok_status, build)` per operation.
  `path_template` is the path as FastAPI registers it (`/api/v1/orders/{order_id}`); `build`
  makes fresh rows and returns `(url, request_kwargs)` with a **valid** request.
- `test_permission_matrix` calls every row as every role: allowed roles get `ok_status`,
  others 403 `forbidden` with the exact `details`.
- `test_matrix_covers_every_route` fails when a route has no row, or a row no route.
- Role sets: `ALL`, `STAFF` (support, manager), `INSIGHT` (analyst, manager), `MANAGER`.

`check_endpoints.py` reads the same table statically, so a missing row or a role mismatch
shows up in a second, before Docker runs.
