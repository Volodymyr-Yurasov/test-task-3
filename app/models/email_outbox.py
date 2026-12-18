from sqlalchemy import BigInteger, ForeignKey, Index, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigIntPK, CreatedAt, enum_check
from app.models.enums import EmailKind
from app.models.order import Order


class EmailOutbox(Base):
    """Mock mailer: emails are recorded here instead of being sent."""

    __tablename__ = "email_outbox"
    __table_args__ = (
        enum_check("kind", EmailKind),
        # Receipt-resend throttle: "last receipt queued for this order".
        Index("ix_email_outbox_order_id_created_at", "order_id", "created_at"),
    )

    id: Mapped[BigIntPK]
    order_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("orders.id", ondelete="RESTRICT"))
    kind: Mapped[str] = mapped_column(String(16))
    to_email: Mapped[str] = mapped_column(String(320))
    created_at: Mapped[CreatedAt]

    order: Mapped[Order] = relationship()
