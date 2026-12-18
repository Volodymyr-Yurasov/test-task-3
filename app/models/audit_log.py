from typing import Any

from sqlalchemy import BigInteger, ForeignKey, Index, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, BigIntPK, CreatedAt, enum_check
from app.models.enums import AuditSource
from app.models.user import User


class AuditLog(Base):
    """Append-only audit trail; the largest table.

    Payment and refund events are logged against their order (entity_type='order',
    entity_id=order id) with the payment/refund id in payload, so an order's history is one
    indexed query on (entity_type, entity_id, created_at, id).
    """

    __tablename__ = "audit_log"
    __table_args__ = (
        Index(
            "ix_audit_log_entity_type_entity_id_created_at_id",
            "entity_type",
            "entity_id",
            "created_at",
            "id",
        ),
        Index("ix_audit_log_created_at_id", "created_at", "id"),
        enum_check("source", AuditSource),
    )

    id: Mapped[BigIntPK]
    actor_user_id: Mapped[int | None] = mapped_column(  # NULL = system action
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT")
    )
    action: Mapped[str] = mapped_column(String(64))
    entity_type: Mapped[str] = mapped_column(String(64))
    entity_id: Mapped[int] = mapped_column(BigInteger)
    source: Mapped[str] = mapped_column(String(16))
    request_id: Mapped[str | None] = mapped_column(String(128))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[CreatedAt]

    actor: Mapped[User | None] = relationship()
