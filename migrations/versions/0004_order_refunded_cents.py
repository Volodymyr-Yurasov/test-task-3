"""orders.refunded_cents: database-level guard against over-refunding

Adds orders.refunded_cents (Σ succeeded refunds) with CHECKs refunded_cents >= 0 and
refunded_cents <= total_cents. The refund service increments it in the refund's transaction,
so even if the order row lock were lost, the database refuses to refund more than the total.

Written in the safe pattern for a large, busy table:

1. ADD COLUMN ... NOT NULL DEFAULT 0. A constant default is stored in the catalog on
   PostgreSQL >= 11: no table rewrite, the ACCESS EXCLUSIVE lock is held only for a moment.
2. ADD CONSTRAINT ... CHECK (...) NOT VALID. Existing rows are not scanned (instant); new
   and updated rows are checked from now on.
   Steps 1-2 run in the migration transaction, which then commits, so the short ACCESS
   EXCLUSIVE lock is released before the slow steps.
3. Backfill in autocommit batches by id range: each batch is its own short transaction,
   so no long-running lock or huge transaction. It sets an absolute value
   (= Σ succeeded refunds), so it is idempotent and can be re-run.
4. VALIDATE CONSTRAINT scans the table under SHARE UPDATE EXCLUSIVE only: reads and
   writes continue while it runs.

Deploy note: deploy the code that maintains the column together with this migration.
Refunds written by older code between step 3 and the deploy would not be counted; re-running
the backfill statement fixes that. If the migration fails after step 2, the column already
exists: drop it (or downgrade) before retrying.

Re-runnable: inconsistent data is reported (offending ids) before any DDL; the column and
CHECKs are added only if missing, so a retry after a mid-way failure completes.
WARNING: the backfill races refunds written meanwhile by code that does not maintain the
column; deploy the code together with this migration, or run it before traffic.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-17 18:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

BATCH_SIZE = 10_000
CHECKS = {
    # short name (the naming convention adds the ck_orders_ prefix) -> condition
    "refunded_cents_non_negative": "refunded_cents >= 0",
    "refunded_cents_within_total": "refunded_cents <= total_cents",
}
BACKFILL = sa.text(
    """
    UPDATE orders AS o
    SET refunded_cents = COALESCE(
        (SELECT sum(r.amount_cents) FROM refunds r
         WHERE r.order_id = o.id AND r.status = 'succeeded'), 0)
    WHERE o.id >= :lo AND o.id < :hi
    """
)


PRECHECK = sa.text(
    """
    SELECT o.id FROM orders o
    JOIN (SELECT order_id, sum(amount_cents) AS total FROM refunds
          WHERE status = 'succeeded' GROUP BY order_id) r ON r.order_id = o.id
    WHERE r.total > o.total_cents
    ORDER BY o.id
    """
)


def _add_check_if_missing(name: str, condition: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_orders_{name}'
                  AND conrelid = 'orders'::regclass
            ) THEN
                ALTER TABLE orders ADD CONSTRAINT ck_orders_{name}
                    CHECK ({condition}) NOT VALID;
            END IF;
        END $$;
        """
    )


def upgrade() -> None:
    # 0. Refuse inconsistent data up front, naming the rows, before any DDL is committed.
    bad = op.get_bind().execute(PRECHECK).scalars().all()
    if bad:
        raise RuntimeError(
            f"Cannot add orders.refunded_cents: {len(bad)} order(s) would violate its CHECK "
            f"(first ids: {bad[:20]}). Fix the refund data, then re-run the migration."
        )
    op.execute(
        "ALTER TABLE orders ADD COLUMN IF NOT EXISTS refunded_cents BIGINT NOT NULL DEFAULT 0"
    )
    for name, condition in CHECKS.items():
        _add_check_if_missing(name, condition)

    with op.get_context().autocommit_block():
        conn = op.get_bind()
        lo, hi = conn.execute(sa.text("SELECT min(id), max(id) FROM orders")).one()
        if lo is not None:
            for start in range(lo, hi + 1, BATCH_SIZE):
                conn.execute(BACKFILL, {"lo": start, "hi": start + BATCH_SIZE})
        for name in CHECKS:
            conn.execute(sa.text(f"ALTER TABLE orders VALIDATE CONSTRAINT ck_orders_{name}"))


def downgrade() -> None:
    for name in reversed(list(CHECKS)):
        op.drop_constraint(name, "orders", type_="check")
    op.drop_column("orders", "refunded_cents")
