from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    CHAR,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Sequence,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import (
    Base,
    BigIntPK,
    CreatedAt,
    UpdatedAt,
    enum_check,
    eur_only,
    non_negative,
    positive,
)
from app.models.enums import OrderStatus
from app.models.product import Product
from app.models.promo_code import PromoCode

if TYPE_CHECKING:
    from app.models.payment import Payment
    from app.models.refund import Refund


# Source of order numbers (DA-000123); created by migration 0002. Never reset or reused.
order_number_seq = Sequence("order_number_seq", metadata=Base.metadata)


class Order(Base):
    """Customer order. customer_name / customer_comment are untrusted free text.

    tax_cents is the whole VAT; shipping_tax_cents is the part of it allocated to shipping.
    Cross-row invariant (kept by the pricing service, cannot be a CHECK):
    Σ items.total_cents + shipping_cents + shipping_tax_cents = total_cents.
    refunded_cents = Σ succeeded refunds.amount_cents (service-maintained, CHECK ≤ total_cents).
    """

    __tablename__ = "orders"
    __table_args__ = (
        Index("ix_orders_created_at_id", "created_at", "id"),  # keyset pagination
        Index("ix_orders_status_created_at_id", "status", "created_at", "id"),  # filter + page
        CheckConstraint("customer_email = lower(customer_email)", name="customer_email_lowercase"),
        enum_check("status", OrderStatus),
        non_negative("subtotal_cents"),
        non_negative("discount_cents"),
        non_negative("shipping_cents"),
        non_negative("tax_cents"),
        non_negative("shipping_tax_cents"),
        non_negative("total_cents"),
        CheckConstraint("shipping_tax_cents <= tax_cents", name="shipping_tax_within_tax"),
        CheckConstraint(
            "shipping_cents > 0 OR shipping_tax_cents = 0", name="shipping_tax_requires_shipping"
        ),
        CheckConstraint("discount_cents <= subtotal_cents", name="discount_within_subtotal"),
        # DB-level over-refund guard (migration 0004); kept in step by the refund service.
        non_negative("refunded_cents"),
        CheckConstraint("refunded_cents <= total_cents", name="refunded_cents_within_total"),
        CheckConstraint(
            "total_cents = subtotal_cents - discount_cents + shipping_cents + tax_cents",
            name="total_consistent",
        ),
        eur_only(),
    )

    id: Mapped[BigIntPK]
    number: Mapped[str] = mapped_column(String(32), unique=True)  # e.g. DA-000123
    status: Mapped[str] = mapped_column(String(32))
    customer_email: Mapped[str] = mapped_column(String(320), index=True)
    customer_name: Mapped[str] = mapped_column(String(255))
    customer_comment: Mapped[str | None] = mapped_column(Text)
    promo_code_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("promo_codes.id", ondelete="RESTRICT")
    )
    subtotal_cents: Mapped[int] = mapped_column(BigInteger)
    discount_cents: Mapped[int] = mapped_column(BigInteger)
    shipping_cents: Mapped[int] = mapped_column(BigInteger)
    tax_cents: Mapped[int] = mapped_column(BigInteger)
    shipping_tax_cents: Mapped[int] = mapped_column(BigInteger)
    total_cents: Mapped[int] = mapped_column(BigInteger)
    # Σ succeeded refunds; incremented atomically with each refund (refund service).
    refunded_cents: Mapped[int] = mapped_column(BigInteger, server_default=text("0"))
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'EUR'"))
    price_breakdown: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    promo_code: Mapped[PromoCode | None] = relationship()
    items: Mapped[list["OrderItem"]] = relationship(back_populates="order", order_by="OrderItem.id")
    payments: Mapped[list["Payment"]] = relationship(back_populates="order", order_by="Payment.id")
    refunds: Mapped[list["Refund"]] = relationship(back_populates="order", order_by="Refund.id")


class OrderItem(Base):
    """Order line with sku/name/price snapshot taken at order time.

    discount_cents / tax_cents are the line's share of the order discount and VAT
    (largest-remainder allocation); total_cents is the line's refundable amount. It excludes
    shipping: shipping + its VAT are refunded only together with the last remaining item
    (service rule, step 5).
    """

    __tablename__ = "order_items"
    __table_args__ = (
        non_negative("unit_price_cents"),
        positive("quantity"),
        CheckConstraint(
            "line_total_cents = unit_price_cents * quantity", name="line_total_consistent"
        ),
        non_negative("discount_cents"),
        CheckConstraint("discount_cents <= line_total_cents", name="discount_within_line"),
        non_negative("tax_cents"),
        CheckConstraint(
            "total_cents = line_total_cents - discount_cents + tax_cents", name="total_consistent"
        ),
        # DB-level per-line over-refund guard (migration 0005); kept by the refund service.
        non_negative("refunded_quantity"),
        CheckConstraint("refunded_quantity <= quantity", name="refunded_quantity_within_quantity"),
    )

    id: Mapped[BigIntPK]
    order_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="RESTRICT"), index=True
    )
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT")
    )
    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(255))
    unit_price_cents: Mapped[int] = mapped_column(BigInteger)
    quantity: Mapped[int] = mapped_column(Integer)
    line_total_cents: Mapped[int] = mapped_column(BigInteger)
    discount_cents: Mapped[int] = mapped_column(BigInteger)
    tax_cents: Mapped[int] = mapped_column(BigInteger)
    total_cents: Mapped[int] = mapped_column(BigInteger)
    # Units refunded by succeeded refunds; incremented with each refund (refund service).
    refunded_quantity: Mapped[int] = mapped_column(Integer, server_default=text("0"))

    order: Mapped[Order] = relationship(back_populates="items")
    product: Mapped[Product] = relationship()
