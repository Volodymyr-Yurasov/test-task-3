from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import CurrentUser, RequestContext, get_request_context, require_role
from app.db import get_db
from app.models.enums import UserRole
from app.schemas.promo_codes import PromoCodeCreate, PromoCodeList, PromoCodeOut
from app.services import promo_codes as service

router = APIRouter(tags=["promo-codes"])

DB = Annotated[Session, Depends(get_db)]


@router.post(
    "/promo-codes",
    response_model=PromoCodeOut,
    status_code=201,
    dependencies=[Depends(require_role(UserRole.MANAGER))],
    responses={409: {"description": "promo_code_exists"}},
)
def create_promo_code(
    body: PromoCodeCreate,
    db: DB,
    ctx: Annotated[RequestContext, Depends(get_request_context)],
):
    """Create a promo code (manager only). `code` is upper-cased and must match
    ^[A-Z0-9_-]{3,32}$. `percent` needs percent_bp (basis points, 1000 = 10%); `fixed` needs
    amount_cents. valid_from defaults to now; times must include a UTC offset."""
    return service.create_promo_code(db, ctx, body)


@router.get("/promo-codes", response_model=PromoCodeList)
def list_promo_codes(
    _user: CurrentUser,
    db: DB,
    active: Annotated[bool | None, Query(description="Only active (true) or inactive")] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """Promo codes by id, keyset-paginated. Any role."""
    items, next_cursor = service.list_promo_codes(db, limit, cursor, active)
    return {"items": items, "next_cursor": next_cursor}
