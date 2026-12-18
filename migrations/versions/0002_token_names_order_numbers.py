"""active token names unique per user; order number sequence

- Partial unique index api_tokens (user_id, name) WHERE revoked_at IS NULL: a user cannot have
  two active tokens with the same name; a revoked token's name can be reused.
- Sequence order_number_seq: orders are numbered 'DA-' + zero-padded nextval (app side);
  it starts after the highest existing DA- number.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17 12:00:00
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_api_tokens_user_id_name_active",
        "api_tokens",
        ["user_id", "name"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.execute(sa.schema.CreateSequence(sa.Sequence("order_number_seq")))
    # Continue after the highest existing DA- number (e.g. after downgrade + upgrade), so new
    # numbers never collide; on an empty table the first number is 1. is_called=false: the
    # next nextval returns exactly this value.
    op.execute(
        "SELECT setval('order_number_seq', COALESCE((SELECT max(substring(number FROM 4)::bigint)"
        " FROM orders WHERE number ~ '^DA-[0-9]{1,18}$'), 0) + 1, false)"
    )


def downgrade() -> None:
    op.execute(sa.schema.DropSequence(sa.Sequence("order_number_seq")))
    op.drop_index("uq_api_tokens_user_id_name_active", table_name="api_tokens")
