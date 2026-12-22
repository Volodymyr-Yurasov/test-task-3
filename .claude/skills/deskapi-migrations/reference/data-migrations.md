# Data migrations and backfills

A data migration changes rows, not the schema: filling a new column, fixing bad values,
moving data between columns. On a big table the danger is one huge transaction: every
updated row stays locked until it commits, autovacuum can't clean up, and a failure after
20 minutes rolls everything back.

## The pattern (0004, 0005)

```python
BATCH_SIZE = 10_000
BACKFILL = sa.text("""
    UPDATE orders AS o
    SET refunded_cents = COALESCE((SELECT sum(r.amount_cents) FROM refunds r
                                   WHERE r.order_id = o.id AND r.status = 'succeeded'), 0)
    WHERE o.id >= :lo AND o.id < :hi
""")


def upgrade():
    ...  # schema steps first, in the migration transaction
    with op.get_context().autocommit_block():  # each statement commits on its own
        conn = op.get_bind()
        lo, hi = conn.execute(sa.text("SELECT min(id), max(id) FROM orders")).one()
        if lo is not None:
            for start in range(lo, hi + 1, BATCH_SIZE):
                conn.execute(BACKFILL, {"lo": start, "hi": start + BATCH_SIZE})
```

Rules:

1. **Batches by primary-key range** (`id >= :lo AND id < :hi`), not `LIMIT/OFFSET` (gets
   slower each batch) and not one `UPDATE` (M170).
2. **Each batch commits**: the loop runs inside `autocommit_block` (M171).
3. **Absolute values**, never `x = x + 1`: a re-run after a failure must give the same
   result. The backfill is then idempotent and can be repeated by hand.
4. **SQL, not models.** `from app.models import Order` breaks the day the model changes
   (M190). For simple statements use `sa.table("orders", sa.column("id"), ...)` or `sa.text`.
5. **Money stays integer cents.** Compute in SQL with integers and never divide by a float
   literal. Integer division truncates, so a half-up percentage of a non-negative amount is
   `(amount_cents * bp + 5000) / 10000` (bp = basis points, 1000 = 10%), the rounding rule of
   `app/services/pricing.py`.
6. **Check the data before the DDL.** If existing rows would violate a new CHECK, query them
   first and raise with their ids (`PRECHECK` in 0004). The error tells the operator which
   rows to fix; nothing is half-applied.

## The race with running code

Between the backfill and the deploy of the code that maintains the column, old code keeps
writing rows without it. Options, in order of preference:

- deploy the code and the migration together, then re-run the backfill statement once;
- make the code write the column first (release 1), backfill (release 2);
- run the migration before traffic (maintenance window).

Write the chosen option in the docstring ("Deploy note" in 0004).

## Deleting data

`DELETE` in batches like the `UPDATE`, and only data you can recreate. Audit rows
(`audit_log`) are evidence: never delete them in a migration.

## Testing

`committed_db` creates real rows, `command.downgrade(alembic_config, "<previous>")`, then
`command.upgrade(alembic_config, "head")` runs the backfill on them; assert the values
(`tests/test_migration_0005.py::test_upgrade_backfills_from_succeeded_refund_items`).
