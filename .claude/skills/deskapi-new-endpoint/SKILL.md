---
name: deskapi-new-endpoint
description: Add or change a DeskAPI REST endpoint or new route (under /api/v1, e.g. a new report, list or action, exposing data in the API, or a field added to a response) - deciding which roles may call it, request/response schemas, service logic, errors, audit, pagination, permission-matrix tests and the OpenAPI docs. Use it for any new or changed route, even a small read-only one, and for questions about the route conventions that come up while adding or changing one (which dependency limits it to a role, how to return an error such as a 409, where the audit entry is written, how list pagination works, whether the permission-matrix test must list it); it has file templates and a checker that compares each route's roles with the permission matrix. Not for money arithmetic (deskapi-money), migrations (deskapi-migrations) or only running tests (deskapi-testing).
---

# New DeskAPI endpoint

Layers: `app/schemas/<area>.py` → `app/services/<area>.py` → `app/api/v1/<area>.py`.
Templates for each, plus the API test, are in [templates/](templates/) (example: order notes).

## Steps

1. **Decide who may call it** before writing code: analyst, support, manager. Add the row to
   the matrix in `docs/PLAN.md` §3. Read [reference/permissions.md](reference/permissions.md)
   for the role patterns and when the role check must run before validation.
2. **Schemas** ([templates/schemas.py](templates/schemas.py)): input `extra="forbid"`, every
   field bounded (`Field(ge=, le=, max_length=)`, `DbSafeStr` for text), money as int cents;
   output lists exactly the fields you return.
3. **Service** ([templates/service.py](templates/service.py)): the rules, `APIError(status,
   code, message, hint, details)`, one transaction per write with `audit.record(db, ctx, ...)`
   inside, row lock when two requests can race, keyset pagination for lists. The template's
   `OrderNote` model doesn't exist: a new table needs a model and a migration
   (deskapi-migrations skill).
4. **Router** ([templates/router.py](templates/router.py)): thin. `response_model`,
   `status_code`, `tags`, `responses={code: {"description": "<error_code>"}}`, the role
   (`dependencies=[Depends(require_role(...))]`, or `_user: CurrentUser` for any role), bounded
   path ids (`OrderId`), and a docstring with roles, rules and error codes: it is the OpenAPI
   description. A new router module also goes into `app/main.py` (`include_router`).
5. **Tests**: one `MATRIX` row per route in `tests/test_permissions_matrix.py`, and
   `tests/test_<area>_api.py` from [templates/api_test_template.py](templates/api_test_template.py):
   happy path with the exact response fields, audit row and `source`, 404/409/422 cases,
   pagination. Racing writes need a concurrency test (deskapi-testing skill).
6. **Check, then run**:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_endpoints.py"   # routes vs MATRIX, no Docker
   docker compose run --rm -T api pytest -q tests/test_<area>_api.py tests/test_permissions_matrix.py tests/test_router_auth.py
   ```
   Then `make test` and `make lint`. Look at `/docs` (Swagger UI) on the running API.

**Changing an existing response** (a field added, renamed or removed): update the `*Out`
schema, the tests that assert the exact set of keys, the docstring, and every client that
reads it (the deskapi-mcp server). Money fields follow the deskapi-money skill. Renaming,
removing or narrowing anything clients use is a breaking change: the deskapi-api-contract
skill keeps it compatible.

Every route change ends with `make api-snapshot`, then `make check-api` (commit
`docs/openapi.json` with the change).

[reference/checklist.md](reference/checklist.md) is the full review checklist: read it before
saying the endpoint is done, or when reviewing someone else's.
