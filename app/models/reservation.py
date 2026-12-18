from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigIntPK, CreatedAt, UpdatedAt, enum_check, positive
from app.models.enums import ReservationStatus
from app.models.order import Order
from app.models.product import Product
from app.models.user import User


class Reservation(Base):
    """Temporary stock hold. It never changes products.stock: available stock is
    stock − Σ active reservations, computed under a row lock on the product (step 6).
    """

    __tablename__ = "reservations"
    __table_args__ = (
        Index("ix_reservations_status_expires_at", "status", "expires_at"),  # expiry job
        positive("quantity"),
        enum_check("status", ReservationStatus),
        CheckConstraint(
            "status <> 'converted' OR order_id IS NOT NULL", name="converted_has_order"
        ),
    )

    id: Mapped[BigIntPK]
    product_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("products.id", ondelete="RESTRICT"), index=True
    )
    quantity: Mapped[int] = mapped_column(Integer)
    order_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("orders.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(16))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_by_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT")
    )
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]

    product: Mapped[Product] = relationship()
    order: Mapped[Order | None] = relationship()
    created_by: Mapped[User] = relationship()
