"""promo code format CHECK + email_outbox (order_id, created_at) index

1. promo_codes.code must match ^[A-Z0-9_-]{3,32}$. Promo codes are written into the price
   breakdown explanations that support agents (and the MCP explain_price tool) read out to
   customers, so a code must not be able to carry free text such as instructions.
   promo_codes is small: a plain ADD CONSTRAINT (validating scan) is fine. Existing codes that
   break the rule are reported by id before any change, so the migration can be re-run after
   fixing them.
2. ix_email_outbox_order_id_created_at serves the receipt-resend throttle. email_outbox grows
   with every receipt, so the index is built CONCURRENTLY (no write lock) in an autocommit
   block. A failed CONCURRENTLY build leaves an INVALID index behind (and alembic_version still
   at 0005); IF NOT EXISTS alone would then skip it. So a re-run first drops an INVALID index
   (DROP INDEX CONCURRENTLY), builds it again, and checks it is valid before the revision is
   recorded. Recovery after any failure: fix the cause and simply run `alembic upgrade head`
   again (do not downgrade: that would revert 0005).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-17 22:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

CODE_PATTERN = "^[A-Z0-9_-]{3,32}$"
CHECK_NAME = "ck_promo_codes_code_format"
INDEX_NAME = "ix_email_outbox_order_id_created_at"


def upgrade() -> None:
    bind = op.get_bind()
    bad = (
        bind.execute(
            sa.text("SELECT id FROM promo_codes WHERE code !~ :p ORDER BY id LIMIT 20"),
            {"p": CODE_PATTERN},
        )
        .scalars()
        .all()
    )
    if bad:
        raise RuntimeError(
            f"0006: promo_codes ids {bad} have codes not matching {CODE_PATTERN}; "
            "rename or delete them, then re-run the migration."
        )
    op.execute(
        f"""
        DO $$
        BEGIN
            IF NOT EXISTS (
                SELECT 1 FROM pg_constraint
                WHERE conname = '{CHECK_NAME}' AND conrelid = 'promo_codes'::regclass
            ) THEN
                ALTER TABLE promo_codes ADD CONSTRAINT {CHECK_NAME}
                    CHECK (code ~ '{CODE_PATTERN}');
            END IF;
        END $$;
        """
    )
    with op.get_context().autocommit_block():
        if _index_valid(bind) is False:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {INDEX_NAME}")
        op.create_index(
            INDEX_NAME,
            "email_outbox",
            ["order_id", "created_at"],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        if _index_valid(bind) is not True:
            raise RuntimeError(
                f"0006: index {INDEX_NAME} was not built or is INVALID; "
                "check the server log, then re-run `alembic upgrade head`."
            )


def _index_valid(bind) -> bool | None:
    """True/False for an existing index's pg_index.indisvalid, None if it does not exist."""
    return bind.execute(
        sa.text("SELECT indisvalid FROM pg_index WHERE indexrelid = to_regclass(:n)"),
        {"n": INDEX_NAME},
    ).scalar_one_or_none()


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            INDEX_NAME, table_name="email_outbox", postgresql_concurrently=True, if_exists=True
        )
    op.drop_constraint("code_format", "promo_codes", type_="check")
