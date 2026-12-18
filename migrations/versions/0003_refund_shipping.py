"""refunds.shipping_refund_cents

Shipping + shipping VAT are refunded only by the refund that leaves no refundable units
(PLAN §9.4); this column records that part of refunds.amount_cents. Existing rows get 0
(metadata-only ADD COLUMN with a constant default on PostgreSQL 11+).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-17 15:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "refunds",
        sa.Column(
            "shipping_refund_cents", sa.BigInteger(), server_default=sa.text("0"), nullable=False
        ),
    )
    op.create_check_constraint(
        "shipping_refund_cents_non_negative", "refunds", "shipping_refund_cents >= 0"
    )
    op.create_check_constraint(
        "shipping_refund_within_amount",
        "refunds",
        "shipping_refund_cents <= amount_cents",
    )


def downgrade() -> None:
    op.drop_constraint("shipping_refund_within_amount", "refunds", type_="check")
    op.drop_constraint("shipping_refund_cents_non_negative", "refunds", type_="check")
    op.drop_column("refunds", "shipping_refund_cents")
