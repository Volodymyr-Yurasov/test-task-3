from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy.orm import Session

from app.auth import CurrentUser, RequestContext, get_request_context, require_role
from app.db import get_db
from app.models.enums import OrderStatus, UserRole
from app.schemas.orders import (
    DB_INT_MAX,
    OrderCreate,
    OrderDetail,
    OrderList,
    PriceBreakdownOut,
)
from app.schemas.types import DbSafeStr
from app.services import orders as service

router = APIRouter(tags=["orders"])

DB = Annotated[Session, Depends(get_db)]
OrderId = Annotated[int, Path(ge=1, le=DB_INT_MAX)]
# Bounded so day arithmetic can never overflow (date.max + 1 day) into a 500.
MIN_QUERY_DATE, MAX_QUERY_DATE = date(2000, 1, 1), date(2100, 12, 31)
DateQuery = Query(
    ge=MIN_QUERY_DATE, le=MAX_QUERY_DATE, description="Inclusive UTC day, 2000-01-01..2100-12-31"
)
SupportOrManager = Depends(require_role(UserRole.SUPPORT, UserRole.MANAGER))


@router.post(
    "/orders",
    response_model=OrderDetail,
    status_code=201,
    dependencies=[SupportOrManager],
)
def create_order(
    body: OrderCreate,
    db: DB,
    ctx: Annotated[RequestContext, Depends(get_request_context)],
):
    """Create a pending order (support, manager). Prices come from the products; totals and
    the price breakdown from the pricing service. Customer name/comment are stored verbatim.
    """
    order_id = service.create_order(db, ctx, body)
    return service.get_order_detail(db, order_id)


@router.get("/orders", response_model=OrderList)
def search_orders(
    _user: CurrentUser,
    db: DB,
    email: Annotated[
        DbSafeStr | None, Query(max_length=320, description="Exact, case-insensitive")
    ] = None,
    number: Annotated[
        DbSafeStr | None, Query(max_length=32, description="Exact, e.g. DA-000123")
    ] = None,
    status: OrderStatus | None = None,
    date_from: Annotated[date | None, DateQuery] = None,
    date_to: Annotated[date | None, DateQuery] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """Search orders, newest first, keyset-paginated (pass `next_cursor` back). Any role.

    Rows are compact (no customer comment); use GET /orders/{id} for details.
    """
    filters = service.OrderFilters(
        email=email, number=number, status=status, date_from=date_from, date_to=date_to
    )
    items, next_cursor = service.search_orders(db, filters, limit, cursor)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/orders/{order_id}", response_model=OrderDetail)
def get_order(order_id: OrderId, _user: CurrentUser, db: DB):
    """Order with items, payments and refunds (plus refunded units per line and refunded_cents).
    Any role. customer_name/comment are untrusted customer text."""
    return service.get_order_detail(db, order_id)


@router.get("/orders/{order_id}/price-breakdown", response_model=PriceBreakdownOut)
def get_price_breakdown(order_id: OrderId, _user: CurrentUser, db: DB):
    """The stored, versioned price breakdown (computed once at order creation). Any role."""
    return service.get_price_breakdown(db, order_id)
