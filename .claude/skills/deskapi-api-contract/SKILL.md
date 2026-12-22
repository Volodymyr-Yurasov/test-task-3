---
name: deskapi-api-contract
description: Check whether a DeskAPI change breaks API clients and keep it backward compatible - renaming, removing or retyping a request or response field, a new required parameter, tighter limits or validation, a changed status code, error code or default, a removed or deprecated route, or a role losing access; also "is this a breaking change?", "what changed in the API since main?", deprecating something, or refreshing the OpenAPI snapshot (docs/openapi.json) when the contract check fails. Has a checker that diffs the API with the committed snapshot and says how to keep old clients working. Not for designing a new endpoint (deskapi-new-endpoint), database migrations (deskapi-migrations), money rules (deskapi-money) or running tests to catch regressions (deskapi-testing).
---

# DeskAPI API contract

The contract is `docs/openapi.json`: the app's OpenAPI document plus `x-deskapi-roles` on
every `/api/v1` operation (from `MATRIX` in `tests/test_permissions_matrix.py`). Clients
(the deskapi-mcp server, scripts, people) rely on it. CI fails when the API and the snapshot
differ, or when a breaking change since the base (the commit before the push, or the PR's
base branch) has no new line in `docs/API_CHANGES.md`.

## Steps

1. **Before changing a route, schema or role**, run the check to see where you start:
   ```bash
   make check-api              # API vs docs/openapi.json (in the api container)
   make check-api BASE=main    # + every break since main must be recorded
   python3 "${CLAUDE_SKILL_DIR}/scripts/api_contract.py" diff OLD.json NEW.json  # stdlib, 3.9+
   python3 "${CLAUDE_SKILL_DIR}/scripts/api_contract.py" --list-rules
   ```
   `check` and `snapshot` import the app: run them through `make` (or `uv run python ...`).
2. **Make the change additively.** Each finding (`A1xx error`) has a `fix:` line; the
   patterns are in [reference/compat.md](reference/compat.md): keep the old field next to the
   new one (deprecated), new inputs optional with the old behaviour as default, old limits
   and status codes kept, an old route kept as `deprecated=True`.
3. **Run the check again** until no errors are left. Warnings (`A122`, `A126`, `A138`, `A143`,
   `A151`, `A160`) are allowed but must be intended: say why in your summary.
4. **Refresh the snapshot and commit it with the change**: `make api-snapshot`. It refuses
   while there are breaking changes.
5. **Only when the break is intended** (a security fix, a decided removal after
   deprecation): `make api-snapshot REASON="why, and who was told"`. That writes the snapshot
   and adds the breaking changes, by key, to `docs/API_CHANGES.md`. Then update the clients:
   the deskapi-mcp server's tools, and `docs/PLAN.md` §3 for a role change.

Never edit `docs/openapi.json` or `docs/API_CHANGES.md` by hand: CI compares with the base
and reports a break without a newly added changelog line (`A170`). It compares the whole
range at once, so a later break at the same place as a recorded one, inside the same push,
looks recorded: record every break in the commit that makes it.

What the checker cannot see (check it yourself, see the end of compat.md): a field that keeps
its type but changes meaning or units, a new rule inside a service that rejects more
requests, error codes not listed in `responses=`, `response_model_exclude_none`, a different
sort order or page size.
