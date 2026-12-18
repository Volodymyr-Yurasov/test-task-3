"""order_items.refunded_quantity: database-level guard against over-refunding a line

Adds order_items.refunded_quantity (units refunded by succeeded refunds) with CHECKs
refunded_quantity >= 0 and refunded_quantity <= quantity. The refund service increments it per
line in the refund's transaction, so even without the order row lock the database refuses to
refund more units of a line than were bought (0004 guards only the money total).

Same safe pattern for a large table as 0004:

1. ADD COLUMN ... NOT NULL DEFAULT 0: constant default, no table rewrite on PostgreSQL >= 11.
2. ADD CONSTRAINT ... CHECK (...) NOT VALID: instant, no scan; new/updated rows are checked.
   Steps 1-2 commit in the migration transaction, releasing the short ACCESS EXCLUSIVE lock.
3. Backfill in autocommit batches by id range (short transactions). It sets an absolute value
   (= Σ succeeded refund_items.quantity), so it is idempotent and can be re-run.
4. VALIDATE CONSTRAINT: scans under SHARE UPDATE EXCLUSIVE; reads and writes continue.

Deploy the code that maintains the column together with this migration; re-run the backfill
statement for refunds written by older code in between. If it fails after step 2, drop the
column (or downgrade) before retrying.

Re-runnable: inconsistent data is reported (offending ids) before any DDL; the column and
CHECKs are added only if missing, so a retry after a mid-way failure completes.
WARNING: the backfill races refunds written meanwhile by code that does not maintain the
column; deploy the code together with this migration, or run it before traffic.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-17 20:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

BATCH_SIZE = 10_000
CHECKS = {
    # short name (the naming convention adds the ck_order_items_ prefix) -> condition
    "refunded_quantity_non_negative": "refunded_quantity >= 0",
    "refunded_quantity_within_quantity": "refunded_quantity <= quantity",
}
BACKFILL = sa.text(
    """
    UPDATE order_items AS oi
    SET refunded_quantity = COALESCE(
        (SELECT sum(ri.quantity) FROM refund_items ri
         JOIN refunds r ON r.id = ri.refund_id
         WHERE ri.order_item_id = oi.id AND r.status = 'succeeded'), 0)
    WHERE oi.id >= :lo AND oi.id < :hi
    """
)


PRECHECK = sa.text(
    """
    SELECT oi.id FROM order_items oi
    JOIN (SELECT ri.order_item_id, sum(ri.quantity) AS units FROM refund_items ri
          JOIN refunds r ON r.id = ri.refund_id
          WHERE r.status = 'succeeded' GROUP BY ri.order_item_id) x ON x.order_item_id = oi.id
    WHERE x.units > oi.quantity
    ORDER BY oi.id
    """
)


def _add_check_if_missing(name: str, condition: str) -> None:
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = 'ck_order_items_{name}'
                  AND conrelid = 'order_items'::regclass
            ) THEN
                ALTER TABLE order_items ADD CONSTRAINT ck_order_items_{name}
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
            f"Cannot add order_items.refunded_quantity: {len(bad)} order item(s) would violate "
            f"its CHECK (first ids: {bad[:20]}). Fix the refund data, then re-run the migration."
        )
    op.execute(
        "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS refunded_quantity"
        " INTEGER NOT NULL DEFAULT 0"
    )
    for name, condition in CHECKS.items():
        _add_check_if_missing(name, condition)

    with op.get_context().autocommit_block():
        conn = op.get_bind()
        lo, hi = conn.execute(sa.text("SELECT min(id), max(id) FROM order_items")).one()
        if lo is not None:
            for start in range(lo, hi + 1, BATCH_SIZE):
                conn.execute(BACKFILL, {"lo": start, "hi": start + BATCH_SIZE})
        for name in CHECKS:
            conn.execute(
                sa.text(f"ALTER TABLE order_items VALIDATE CONSTRAINT ck_order_items_{name}")
            )


def downgrade() -> None:
    for name in reversed(list(CHECKS)):
        op.drop_constraint(name, "order_items", type_="check")
    op.drop_column("order_items", "refunded_quantity")
