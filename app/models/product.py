from sqlalchemy import BigInteger, Boolean, Integer, String, true
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, BigIntPK, CreatedAt, UpdatedAt, non_negative


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (non_negative("unit_price_cents"), non_negative("stock"))

    id: Mapped[BigIntPK]
    sku: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(255))
    unit_price_cents: Mapped[int] = mapped_column(BigInteger)  # net price
    stock: Mapped[int] = mapped_column(Integer)
    is_active: Mapped[bool] = mapped_column(Boolean, server_default=true())
    created_at: Mapped[CreatedAt]
    updated_at: Mapped[UpdatedAt]
