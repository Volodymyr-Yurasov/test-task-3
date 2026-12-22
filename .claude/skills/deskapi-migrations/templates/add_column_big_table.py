"""TEMPLATE: add a NOT NULL column with a CHECK to a big table, backfilled in batches.

Copy to migrations/versions/000N_<what>.py, then replace every TODO: the revision ids, TABLE,
COLUMN, the type and default, the CHECK and the backfill SQL. Delete what you don't need.
It is the 0004 pattern plus a lock_timeout; once copied into migrations/versions/ with the
right down_revision, check_migration.py reports nothing on it.

Docstring of the real migration: say what the column is for, which locks each step takes and
how to recover (keep the numbered list below, adapted):

1. SET LOCAL lock_timeout: a step that can't get its lock within 5 s fails instead of
   queueing every query on TABLE behind it. Re-run the migration later. LOCAL: it ends when
   the transaction commits, which the autocommit_block of step 4 does, so the batches and
   VALIDATE are not limited by it. DDL added after that block needs its own SET LOCAL.
2. ADD COLUMN ... NOT NULL DEFAULT <constant>: catalog-only on PostgreSQL >= 11, no rewrite.
3. ADD CONSTRAINT ... CHECK (...) NOT VALID: instant; new and updated rows are checked.
   Steps 2-3 commit with the migration transaction, releasing the short ACCESS EXCLUSIVE lock.
4. Backfill in autocommit batches by id range: each batch is its own short transaction. It
   writes an absolute value, so it is idempotent.
5. VALIDATE CONSTRAINT: scans under SHARE UPDATE EXCLUSIVE; reads and writes continue.

Re-runnable: every step is guarded (IF NOT EXISTS, pg_constraint check), so after a failure
fix the cause and run `alembic upgrade head` again. Deploy the code that writes COLUMN
together with this migration (rows written by old code in between: re-run the backfill).

Revision ID: 0007
Revises: 0006
"""

import sqlalchemy as sa
from alembic import op

revision = "0007"  # TODO
down_revision = "0006"  # TODO: the current head (`alembic heads`)
branch_labels = None
depends_on = None

TABLE = "orders"  # TODO
COLUMN = "example_cents"  # TODO
CHECK = "example_cents_non_negative"  # short name: the naming convention adds ck_<table>_
CONDITION = "example_cents >= 0"  # TODO
BATCH_SIZE = 10_000
BACKFILL = sa.text(  # TODO: an absolute value per row, never `x = x + ...`
    """
    UPDATE orders SET example_cents = total_cents - refunded_cents
    WHERE id >= :lo AND id < :hi
    """
)


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")  # ends with the migration transaction
    op.execute(f"ALTER TABLE {TABLE} ADD COLUMN IF NOT EXISTS {COLUMN} BIGINT NOT NULL DEFAULT 0")
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_{TABLE}_{CHECK}' AND conrelid = '{TABLE}'::regclass
            ) THEN
                ALTER TABLE {TABLE} ADD CONSTRAINT ck_{TABLE}_{CHECK} CHECK ({CONDITION}) NOT VALID;
            END IF;
        END $$;
        """
    )
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        lo, hi = conn.execute(sa.text(f"SELECT min(id), max(id) FROM {TABLE}")).one()
        if lo is not None:
            for start in range(lo, hi + 1, BATCH_SIZE):
                conn.execute(BACKFILL, {"lo": start, "hi": start + BATCH_SIZE})
        conn.execute(sa.text(f"ALTER TABLE {TABLE} VALIDATE CONSTRAINT ck_{TABLE}_{CHECK}"))


def downgrade() -> None:
    op.drop_constraint(CHECK, TABLE, type_="check")
    op.drop_column(TABLE, COLUMN)
