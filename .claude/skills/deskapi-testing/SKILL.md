---
name: deskapi-testing
description: Run, write or debug DeskAPI's pytest tests. Use whenever you need to check that a change works or didn't break anything (regressions), pick which tests to run, write a new test (fixtures, factories, role clients) or a concurrency test (parallel refunds, promo uses, stock), or a test fails, hangs or is flaky - start here when a test fails, even if the bug turns out to be in money, migration or endpoint code. Not for designing migrations, money rules or a new endpoint (other deskapi skills), but use it to run their tests.
---

# DeskAPI tests

Tests run **in Docker** against the `deskapi_test` database: `DROP SCHEMA` at session start,
then migrated to head. Never point them at another DB; `tests/db_safety.py` refuses a
database name not ending in `_test` or equal to the app's database. No running API is
needed: `docker compose run` starts Postgres (and, as a side effect, upgrades the dev DB).

## Run

1. Only what your change touches. Pick the files with the script, then run them:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/related_tests.py" --explain        # uncommitted changes
   python3 "${CLAUDE_SKILL_DIR}/scripts/related_tests.py" --base main --run  # branch + run them
   ```
   (Standard library + git only. Where `python3` is missing (Windows) use `python`, or
   `uv run --no-project python`.)
   It compares each changed module with its version in git and follows only the functions
   that really changed (through imports, including factories, and through route paths used
   in tests); comment-only edits select nothing. It prints the pytest arguments, or `tests`
   (= everything) when a shared file, a model, an unmapped module changed or git failed.
   Empty output means no Python code changed. File paths given as arguments are followed as
   whole modules (wider). `--base main` falls back to `origin/main`.
2. One test: `docker compose run --rm -T api pytest -q tests/test_refunds.py -k partial`.
3. Before saying "done": the whole suite, `make test` (~50 s), and `make lint`.

Use `-T` in non-interactive runs. Add `-p no:cacheprovider` if the run must not write
`.pytest_cache` into the repo.

## Write

- Pick the fixture from this table. Read [reference/fixtures.md](reference/fixtures.md)
  when you need factory signatures, the probe routes or the Alembic fixture.

  | Need | Fixture |
  |---|---|
  | DB rows, rolled back after the test | `db_session` + `tests/factories.py` (`f.make_paid_order(...)`) |
  | HTTP as a role | `as_manager`, `as_support`, `as_analyst` (same transaction as `db_session`) |
  | HTTP without a token | `client` |
  | Several requests really in parallel | `committed_db` (real commits, truncated after) |

- Amounts are integer cents; build orders with factories, never hand-compute totals (the
  factory uses `app.services.pricing`).
- A new route must be added to `MATRIX` in `tests/test_permissions_matrix.py`, or
  `test_matrix_covers_every_route` fails. Assert 403 `forbidden` for denied roles.
- Concurrency test (race on refunds, promo `max_uses`, stock, receipts): read
  [reference/concurrency.md](reference/concurrency.md) first. Never mix `committed_db` with
  `db_session` / `as_*` in one test.

## When it fails

- 503 `lock_timeout` after ~5 s (dev API, or a test that overrides `get_db` with
  `make_engine`): a row lock held by another transaction.
- A `committed_db` test hangs: a session left open holds a lock, and the test engine has
  no `lock_timeout`. See [reference/concurrency.md](reference/concurrency.md).
- `UnsafeTestDatabase`: `TEST_DATABASE_URL` is wrong. Fix the env, never the guard.
- Passes alone, fails in the suite: a test committed data outside `committed_db`.
