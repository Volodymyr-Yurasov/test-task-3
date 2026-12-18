import logging
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session, joinedload

from app.db import get_db
from app.errors import APIError
from app.models import ApiToken, User
from app.models.enums import RequestSource, UserRole
from app.security.tokens import TOKEN_RE, hash_token

logger = logging.getLogger("deskapi.auth")

# auto_error=False: we raise our own 401 in the standard error format.
_bearer = HTTPBearer(auto_error=False, description="API token (dk_...)")


def _unauthorized() -> APIError:
    return APIError(
        401,
        "unauthorized",
        "Missing, invalid or revoked API token.",
        hint="Send 'Authorization: Bearer <token>' with a valid token.",
        headers={"WWW-Authenticate": "Bearer"},
    )


LAST_USED_THROTTLE = timedelta(minutes=5)


def _touch_last_used(db: Session, token_id: int) -> None:
    """Write `last_used_at` at most once per 5 minutes per token.

    Conditional UPDATE in the request session; commits only when a row changed. Because a
    commit would release any row lock held by the session, auth must be the FIRST DB-touching
    dependency of every route (enforced by the router-level `current_user` dependency).
    """
    result = db.execute(
        update(ApiToken)
        .where(
            ApiToken.id == token_id,
            or_(
                ApiToken.last_used_at.is_(None),
                ApiToken.last_used_at < func.now() - LAST_USED_THROTTLE,
            ),
        )
        .values(last_used_at=func.now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount == 1:
        db.commit()


def current_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[Session, Depends(get_db)],
) -> ApiToken:
    """Authenticate the request; returns the ApiToken (with `.user` loaded in the same query)."""
    if credentials is None:
        logger.info("auth failed: missing or non-Bearer Authorization header")
        raise _unauthorized()
    if not TOKEN_RE.fullmatch(credentials.credentials):
        # Never touches the DB; the token is deliberately not logged.
        logger.info("auth failed: malformed token (length=%d)", len(credentials.credentials))
        raise _unauthorized()
    token = db.scalars(
        select(ApiToken)
        .options(joinedload(ApiToken.user))
        .where(ApiToken.token_hash == hash_token(credentials.credentials))
    ).first()
    if token is None:
        logger.info("auth failed: unknown token")
        raise _unauthorized()
    if token.revoked_at is not None:
        logger.info("auth failed: revoked token id=%s", token.id)
        raise _unauthorized()
    if not token.user.is_active:
        logger.info("auth failed: inactive user id=%s (token id=%s)", token.user.id, token.id)
        raise _unauthorized()
    _touch_last_used(db, token.id)
    return token


def current_user(token: Annotated[ApiToken, Depends(current_token)]) -> User:
    return token.user


CurrentUser = Annotated[User, Depends(current_user)]


def require_role(*roles: UserRole):
    """Dependency factory: 403 unless the caller's role is one of `roles`."""
    allowed = {UserRole(r) for r in roles}
    names = ", ".join(sorted(r.value for r in allowed))

    def dependency(user: CurrentUser) -> User:
        if user.role not in allowed:
            raise APIError(
                403,
                "forbidden",
                f"Role '{user.role}' may not perform this action; required: {names}.",
                hint=f"This action requires role {names}.",
                details={"required_roles": sorted(r.value for r in allowed), "role": user.role},
            )
        return user

    return dependency


@dataclass(frozen=True)
class RequestContext:
    user: User
    source: RequestSource
    request_id: str
    token_id: int


def get_request_context(
    request: Request, token: Annotated[ApiToken, Depends(current_token)]
) -> RequestContext:
    return RequestContext(
        user=token.user,
        token_id=token.id,
        source=request.state.source,
        request_id=request.state.request_id,
    )
