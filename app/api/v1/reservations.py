from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.api.v1.orders import SupportOrManager
from app.auth import CurrentUser, RequestContext, get_request_context
from app.db import get_db
from app.models.enums import ReservationStatus
from app.schemas.orders import DB_INT_MAX
from app.schemas.reservations import ReservationCreate, ReservationList, ReservationOut
from app.services import reservations as service

router = APIRouter(tags=["reservations"])

DB = Annotated[Session, Depends(get_db)]
Ctx = Annotated[RequestContext, Depends(get_request_context)]
ReservationId = Annotated[int, Path(ge=1, le=DB_INT_MAX)]


@router.get("/reservations", response_model=ReservationList)
def list_reservations(
    _user: CurrentUser,
    db: DB,
    status: Annotated[
        ReservationStatus | None, Query(description="Effective status (lapsed active = expired)")
    ] = None,
    product_id: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """Reservations, newest first, keyset-paginated. Any role."""
    items, next_cursor = service.list_reservations(db, status, product_id, limit, cursor)
    return {"items": items, "next_cursor": next_cursor}


@router.post(
    "/reservations",
    response_model=ReservationOut,
    status_code=201,
    dependencies=[SupportOrManager],
    responses={409: {"description": "insufficient_stock"}},
)
def create_reservation(body: ReservationCreate, db: DB, ctx: Ctx):
    """Hold `quantity` units of a product for `ttl_minutes` (default 15). Support, manager.
    Stock is not changed; the hold lowers the product's `available` until it expires or is
    released."""
    return service.create_reservation(db, ctx, body)


@router.post(
    "/reservations/{reservation_id}/release",
    response_model=ReservationOut,
    dependencies=[SupportOrManager],
    responses={
        404: {"description": "reservation_not_found"},
        409: {"description": "reservation_not_active"},
    },
)
def release_reservation(reservation_id: ReservationId, db: DB, ctx: Ctx):
    """Release an active reservation (support, manager)."""
    return service.release_reservation(db, ctx, reservation_id)
