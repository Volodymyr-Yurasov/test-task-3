from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    Base,
    BigIntPK,
    CreatedAt,
    enum_check,
    eur_only,
    non_negative,
    positive,
)
from app.models.enums import RefundStatus, RequestSource
from app.models.order import Order, OrderItem
from app.models.payment import Payment
from app.models.user import User


class Refund(Base):
    """Refund of (part of) a payment.

    amount_cents = Σ items.amount_cents + shipping_refund_cents. Shipping + its VAT are
    returned only by the refund that leaves no refundable units (service rule, PLAN §9.4).

    Idempotency: (created_by_user_id, idempotency_key) is unique; request_fingerprint (sha256
    of the request) lets the service answer a reused key with a different payload with
    `idempotency_key_reused`.
    """

    __tablename__ = "refunds"
    __table_args__ = (
        positive("amount_cents"),
        non_negative("shipping_refund_cents"),
        CheckConstraint(
            "shipping_refund_cents <= amount_cents", name="shipping_refund_within_amount"
        ),
        eur_only(),
        CheckConstraint("reason ~ '\\S'", name="reason_not_blank"),  # some non-whitespace
        enum_check("status", RefundStatus),
        enum_check("source", RequestSource),
        # The payment must belong to the same order as the refund.
        ForeignKeyConstraint(
            ["payment_id", "order_id"], ["payments.id", "payments.order_id"], ondelete="RESTRICT"
        ),
        # NULL keys never collide, so keyless refunds are unrestricted.
        UniqueConstraint("created_by_user_id", "idempotency_key"),
        CheckConstraint(
            "idempotency_key IS NULL OR request_fingerprint IS NOT NULL",
            name="fingerprint_with_key",
        ),
        CheckConstraint(
            "request_fingerprint ~ '^[0-9a-f]{64}$'", name="request_fingerprint_sha256_hex"
        ),
    )

    id: Mapped[BigIntPK]
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="RESTRICT"), index=True
    )
    payment_id: Mapped[int] = mapped_column(BigInteger)  # composite FK above
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    shipping_refund_cents: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'EUR'"))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16))
    created_by_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT")
    )
    source: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str | None] = mapped_column(String(255))
    request_fingerprint: Mapped[str | None] = mapped_column(CHAR(64))
    request_id: Mapped[str | None] = mapped_column(String(128))
    created_at: Mapped[CreatedAt]

    order: Mapped[Order] = relationship(back_populates="refunds")
    # Joined on payment_id only (id is unique); order_id is owned by `order`, not copied here.
    payment: Mapped[Payment] = relationship(primaryjoin="Payment.id == foreign(Refund.payment_id)")
    created_by: Mapped[User] = relationship()
    items: Mapped[list["RefundItem"]] = relationship(
        back_populates="refund", order_by="RefundItem.id"
    )


class RefundItem(Base):
    __tablename__ = "refund_items"
    __table_args__ = (
        # Also serves lookups by refund_id (leading column).
        UniqueConstraint("refund_id", "order_item_id"),
        positive("quantity"),
        non_negative("amount_cents"),
    )

    id: Mapped[BigIntPK]
    refund_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("refunds.id", ondelete="RESTRICT")
    )
    order_item_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("order_items.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(BigInteger)

    refund: Mapped[Refund] = relationship(back_populates="items")
    order_item: Mapped[OrderItem] = relationship()
