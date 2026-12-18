from sqlalchemy import CHAR, BigInteger, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigIntPK, CreatedAt, UpdatedAt, enum_check, eur_only, positive
from app.models.enums import PaymentStatus
from app.models.order import Order


class Payment(Base):
    """Payment attempt via the mock gateway (no network)."""

    __tablename__ = "payments"
    __table_args__ = (
        positive("amount_cents"),
        eur_only(),
        enum_check("status", PaymentStatus),
        # At most one succeeded payment per order (retries after failures are allowed).
        Index(
            "uq_payments_order_id_succeeded",
            "order_id",
            unique=True,
            postgresql_where=text("status = 'succeeded'"),
        ),
        # Target of refunds' composite FK: a refund's payment must belong to its order.
        UniqueConstraint("id", "order_id"),
    )

    id: Mapped[BigIntPK]
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="RESTRICT"), index=True
    )
    provider: Mapped[str] = mapped_column(String(32), server_default=text("'mock'"))
    provider_ref: Mapped[str] = mapped_column(String(128), unique=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'EUR'"))
    status: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]

    order: Mapped[Order] = relationship(back_populates="payments")
