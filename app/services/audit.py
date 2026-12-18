"""Audit log writer, shared by every service that changes state."""

from typing import Any

from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.models import AuditLog
from app.models.enums import AuditSource


def record(
    session: Session,
    ctx: RequestContext,
    action: str,
    entity_type: str,
    entity_id: int,
    payload: dict[str, Any] | None = None,
) -> AuditLog:
    """Add (not commit) an audit row in the caller's transaction.

    Actor, source (api/mcp) and request id come from the request context; the token id is
    added to the payload so a change can be traced to the exact token used.
    """
    row = AuditLog(
        actor_user_id=ctx.user.id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        source=AuditSource(ctx.source.value),
        request_id=ctx.request_id,
        payload={**(payload or {}), "token_id": ctx.token_id},
    )
    session.add(row)
    return row


def record_system(
    session: Session,
    action: str,
    entity_type: str,
    entity_id: int,
    payload: dict[str, Any] | None = None,
) -> AuditLog:
    """Add an audit row for a change made by the system (jobs): no actor, no request."""
    row = AuditLog(
        actor_user_id=None,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        source=AuditSource.SYSTEM,
        request_id=None,
        payload=payload or {},
    )
    session.add(row)
    return row
