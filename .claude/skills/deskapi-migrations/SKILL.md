---
name: deskapi-migrations
description: Write, change or review a DeskAPI Alembic migration, or decide what migration a model change needs (new column or NOT NULL, index, constraint, type change, rename, drop, backfill or other data migration). Use it so the migration doesn't lock or rewrite big tables like orders or audit_log, can be re-run after a failure, can be downgraded, and backfills in batches; it has a checker script for blocking operations. Not for writing ordinary queries, seed data or running the test suite (deskapi-testing).
---

# DeskAPI migrations

Big tables: everything except `users`, `api_tokens`, `products`, `promo_codes`. `audit_log`
is the biggest, `orders` and `order_items` the busiest. Assume production has millions of
rows and live traffic, whatever the seed has.

## Steps

1. **Create** `migrations/versions/000N_<what>.py` with `revision = "000N"` and
   `down_revision` = the current head (`docker compose run --rm -T api alembic heads`).
   `0001` is frozen: schema changes always go in a new file. For a new column, constraint or
   backfill on a big table, start from
   [templates/add_column_big_table.py](templates/add_column_big_table.py).
2. **Big table touched?** Read [reference/large-tables.md](reference/large-tables.md) for the
   pattern of that change (index, NOT NULL, constraint, type change, rename, drop).
   **Data changed?** Read [reference/data-migrations.md](reference/data-migrations.md).
3. **Check** it, and fix every error:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_migration.py"          # changed migrations
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_migration.py" --list-rules
   ```
   Standard library only, Python ≥ 3.10. Where `python3` is missing (Windows) use `python`,
   or `uv run --no-project python`.
   Each finding says what is wrong and how to fix it. A warning you accept needs a reason:
   `# migration-check: ignore M160 -- column unused since release 12`.
4. **Docstring**: what changes, which lock each step takes, and how to recover from a
   failure half-way (see `0004`).
5. **Test** in `tests/test_migration_000N.py`, starting from
   [templates/migration_test_template.py](templates/migration_test_template.py): schema after
   upgrade, the DB rejects bad rows, the backfill from real rows, downgrade then upgrade again.
6. **Verify**:
   ```bash
   docker compose build                               # the migrate image bakes the code in
   docker compose run --rm -T api alembic check       # models and migrations agree
   docker compose run --rm -T api pytest -q tests/test_migration_000N.py tests/test_migrations.py tests/test_migration_rerun.py
   ```
   Then the whole suite (`make test`; see the deskapi-testing skill).

## Always

- Never import `app` code (models change, migrations must not); use `op`, `sa.table()` or SQL.
- `downgrade()` really reverses `upgrade()`, or raises with the reason it can't.
- Money columns are `BIGINT` `*_cents`; never `float`/`numeric` for money.
- The model change and the migration go in the same commit, so `alembic check` stays green.
