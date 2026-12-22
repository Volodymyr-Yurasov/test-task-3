# Changing a big table without blocking it

PostgreSQL 16. Most `ALTER TABLE` forms take an `ACCESS EXCLUSIVE` lock, at least for a
moment (see the table for the exceptions). What matters is **how long** it is held, and that
a waiting lock also blocks every query that arrives after it. The codes (M1xx) are the ones
`check_migration.py` reports.

| Lock | Blocks | Taken by |
|---|---|---|
| `ACCESS EXCLUSIVE` | everything, reads too | most `ALTER TABLE`, `DROP INDEX`, `VACUUM FULL`, `CLUSTER` |
| `SHARE` | writes | `CREATE INDEX` (no CONCURRENTLY) |
| `SHARE ROW EXCLUSIVE` | writes | `ADD FOREIGN KEY` (both tables) |
| `SHARE UPDATE EXCLUSIVE` | other DDL and VACUUM only | `CREATE INDEX CONCURRENTLY`, `VALIDATE CONSTRAINT` |

## lock-timeout

(M191) Start the upgrade with `op.execute("SET LOCAL lock_timeout = '5s'")`. Without it, an
`ALTER TABLE orders` waiting behind a long report query queues every request on `orders`
behind it: the API stalls although the DDL itself is instant. With it, the migration fails
after 5 s; run it again later. `migrations/env.py` sets no timeout, so each migration must.

`SET LOCAL` lasts until the transaction commits. `migrations/env.py` does not set
`transaction_per_migration`, so without an `autocommit_block` the transaction is the whole
`alembic upgrade head` run (later migrations inherit it too). An `autocommit_block` commits
when it starts and opens a new transaction when it ends, so:

- **DDL after an `autocommit_block`**: repeat `SET LOCAL lock_timeout` right after the block.
- **Inside the block** there is no transaction and PostgreSQL ignores `SET LOCAL` (with a
  warning). If DDL there needs a timeout (most steps in a block are `CONCURRENTLY` or
  batches, which should not get one), use a plain `SET lock_timeout`. It lasts for the
  connection, so reset it with `SET lock_timeout = 0` at the end of the block.

The checker follows this per transaction: DDL after a block with no new `SET LOCAL` gets M191.

## new-column

| Want | Do |
|---|---|
| Nullable column | `op.add_column` — instant |
| NOT NULL with a constant default | `ADD COLUMN ... NOT NULL DEFAULT 0` — instant on PG ≥ 11 (stored in the catalog) |
| NOT NULL, value computed per row | add it with a constant default (or nullable), backfill in batches ([data-migrations.md](data-migrations.md)), then enforce |
| `NOT NULL` without a default | fails on a table with rows (M130) |
| Volatile default (`clock_timestamp()`, `gen_random_uuid()`, `nextval`), `SERIAL`, identity, generated (stored) column, `sa.Computed` | rewrites the whole table under `ACCESS EXCLUSIVE` (M131). Add it without the default, backfill, then `ALTER COLUMN ... SET DEFAULT` for new rows |

`now()` / `CURRENT_TIMESTAMP` are *stable*, not volatile: evaluated once, no rewrite.

## not-null

(M141) `SET NOT NULL` scans the whole table under `ACCESS EXCLUSIVE`. Instead:

```sql
ALTER TABLE orders ADD CONSTRAINT ck_orders_x_not_null CHECK (x IS NOT NULL) NOT VALID;  -- instant
ALTER TABLE orders VALIDATE CONSTRAINT ck_orders_x_not_null;  -- autocommit step, no write block
SET LOCAL lock_timeout = '5s';                                -- again: the block committed
ALTER TABLE orders ALTER COLUMN x SET NOT NULL;               -- PG 12+: uses the CHECK, no scan
ALTER TABLE orders DROP CONSTRAINT ck_orders_x_not_null;
```

Each step is its own statement. `ADD CONSTRAINT ... NOT VALID, ALTER COLUMN x SET NOT NULL`
in one ALTER still scans the table, because the CHECK is not validated yet. The checker knows
this pattern: `SET NOT NULL` on `x` is not reported when a `CHECK (x IS NOT NULL)` with that
name was validated **earlier** in the migration.

## constraints

- **CHECK** (M150): `ADD CONSTRAINT ... CHECK (...) NOT VALID` in the migration transaction,
  then `VALIDATE CONSTRAINT` inside `op.get_context().autocommit_block()`. Wrap the ADD in a
  `DO $$ ... IF NOT EXISTS (SELECT 1 FROM pg_constraint ...)` block so a re-run works. `0004`
  and `0005` are the examples. Before the DDL, look for rows that would fail and raise with
  their ids (`PRECHECK` in `0004`), so the error names the data to fix.
- **FOREIGN KEY** (M151): same, `... FOREIGN KEY (...) REFERENCES ... NOT VALID`, then
  `VALIDATE`.
- **UNIQUE** (M152): `CREATE UNIQUE INDEX CONCURRENTLY`, then
  `ALTER TABLE ... ADD CONSTRAINT uq_... UNIQUE USING INDEX ix_...` (instant).
- **PRIMARY KEY** (M152): `... PRIMARY KEY USING INDEX` is instant only if the columns are
  already `NOT NULL`; otherwise it sets NOT NULL implicitly, with the full scan. Make them
  NOT NULL first (see not-null above). The checker reports every PRIMARY KEY on a big table.
- **Inline FOREIGN KEY on a new column** (`sa.Column(..., sa.ForeignKey(...))`,
  `ADD COLUMN ... REFERENCES`): without a default the new column is all NULL and PostgreSQL
  skips the check, so the cost is the brief lock on both tables. With a default
  (`server_default`, `DEFAULT`), every row is checked in the same ALTER and it can't be
  NOT VALID (M151): add the column, then the constraint `NOT VALID`, then `VALIDATE`.

Constraint names: the naming convention prefixes CHECKs with `ck_<table>_`. In
`op.create_check_constraint` / `op.drop_constraint` use the short name; in raw SQL the full
one.

## indexes

(M120–M123) On a big table always:

```python
with op.get_context().autocommit_block():
    if _index_valid(bind) is False:  # a failed earlier build left it INVALID
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
    op.create_index(
        INDEX_NAME, "audit_log", ["created_at"], postgresql_concurrently=True, if_not_exists=True
    )
    if _index_valid(bind) is not True:
        raise RuntimeError("index not built or INVALID; check the log, re-run upgrade")
```

`CONCURRENTLY` can't run inside a transaction (M121), hence `autocommit_block`. A failed
build leaves an `INVALID` index; `IF NOT EXISTS` alone would then skip it forever (M122).
`0006` is the full example (`_index_valid`). Drop indexes with
`postgresql_concurrently=True` too (M123).

Indexes on a table created in the same migration need none of this: the table is empty.

## type-change

(M140) Changing a column's type rewrites the table (exceptions: `varchar(n)` → larger `n` or
`text`). Expand/contract instead, over several releases:

1. add the new column (nullable); the code writes both;
2. backfill in batches;
3. switch reads to the new column; enforce NOT NULL as above;
4. a later migration drops the old column.

## rename-and-drop

(M142, M160) Running API processes still use the old name during and after the deploy.
Rename = add new + write both + switch + drop old (as above). Drop a column only in a
migration *after* the release that stopped using it, and say so in the docstring. `DROP
COLUMN` itself is instant (catalog only).

## never in a migration

(M181) `VACUUM FULL`, `CLUSTER`, `LOCK TABLE`, `TRUNCATE`, `REINDEX` without `CONCURRENTLY`:
an exclusive lock for the whole run.

## re-runs

Anything that commits part-way (`autocommit_block`) can fail after the first commit. The
next `alembic upgrade head` then repeats the earlier steps, so they must be idempotent
(M192): `ADD COLUMN IF NOT EXISTS`, `if_not_exists=True`, the `pg_constraint` check. Never
recover by downgrading: the version is still the previous one, so downgrade would revert the
*previous* migration. `tests/test_migration_rerun.py` simulates the half-applied state.
