from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
    text,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigIntPK, CreatedAt, enum_check, non_negative
from app.models.enums import PromoKind
from app.models.user import User

CODE_PATTERN = "^[A-Z0-9_-]{3,32}$"


class PromoCode(Base):
    """Discount code. percent_bp is in basis points (1000 = 10%)."""

    __tablename__ = "promo_codes"
    __table_args__ = (
        CheckConstraint("code = upper(code)", name="code_uppercase"),
        # Codes appear in price explanations shown to customers / agents: keep them plain.
        CheckConstraint(f"code ~ '{CODE_PATTERN}'", name="code_format"),
        enum_check("kind", PromoKind),
        # Exactly one of percent_bp / amount_cents, matching kind. IS NOT NULL guards are
        # required: a NULL comparison would make the CHECK pass.
        CheckConstraint(
            "(kind = 'percent' AND percent_bp IS NOT NULL AND percent_bp BETWEEN 1 AND 10000"
            " AND amount_cents IS NULL)"
            " OR (kind = 'fixed' AND amount_cents IS NOT NULL AND amount_cents > 0"
            " AND percent_bp IS NULL)",
            name="kind_fields",
        ),
        non_negative("min_order_cents"),
        non_negative("used_count"),
        CheckConstraint("max_uses IS NULL OR max_uses > 0", name="max_uses_positive"),
        CheckConstraint(
            "max_uses IS NULL OR used_count <= max_uses", name="used_count_within_max_uses"
        ),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="valid_range"),
    )

    id: Mapped[BigIntPK]
    code: Mapped[str] = mapped_column(String(64), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    percent_bp: Mapped[int | None] = mapped_column(Integer)
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)
    min_order_cents: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    valid_to: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_uses: Mapped[int | None] = mapped_column(Integer)
    used_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_by_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[CreatedAt]

    created_by: Mapped[User] = relationship()
