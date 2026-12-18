"""Receipt resend, sales report, audit log, order history."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.v1.orders import DateQuery, OrderId, SupportOrManager
from app.auth import CurrentUser, RequestContext, get_request_context, require_role
from app.db import get_db
from app.models.enums import AuditSource, UserRole
from app.schemas.orders import DB_INT_MAX
from app.schemas.reports import AuditList, OrderHistory, ReceiptResendOut, SalesReport
from app.schemas.types import DbSafeStr
from app.services import audit_queries, receipts, reports

router = APIRouter()

DB = Annotated[Session, Depends(get_db)]
AnalystOrManager = Depends(require_role(UserRole.ANALYST, UserRole.MANAGER))


@router.post(
    "/orders/{order_id}/receipt/resend",
    response_model=ReceiptResendOut,
    status_code=202,
    tags=["orders"],
    dependencies=[SupportOrManager],
    responses={409: {"description": "order_not_paid"}, 429: {"description": "throttled"}},
)
def resend_receipt(
    order_id: OrderId, db: DB, ctx: Annotated[RequestContext, Depends(get_request_context)]
):
    """Queue the order's receipt email again (support, manager). Paid orders only; at most
    once per order every 5 minutes (429 `receipt_recently_sent` with Retry-After)."""
    return receipts.resend_receipt(db, ctx, order_id)


@router.get(
    "/reports/sales",
    response_model=SalesReport,
    tags=["reports"],
    dependencies=[AnalystOrManager],
)
def sales_report(
    db: DB,
    date_from: Annotated[date, DateQuery],
    date_to: Annotated[date, DateQuery],
):
    """Sales for inclusive UTC days (≤ 366), cash basis: orders counted by paid_at, refunds by
    refund date; net = gross − refunds. Analyst, manager. Amounts in cents."""
    return reports.sales_report(db, date_from, date_to)


@router.get("/audit-log", response_model=AuditList, tags=["audit"], dependencies=[AnalystOrManager])
def audit_log(
    db: DB,
    entity_type: Annotated[DbSafeStr | None, Query(max_length=64)] = None,
    entity_id: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None,
    action: Annotated[DbSafeStr | None, Query(max_length=64)] = None,
    actor_user_id: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None,
    source: AuditSource | None = None,
    date_from: Annotated[date | None, DateQuery] = None,
    date_to: Annotated[date | None, DateQuery] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """Audit log, newest first, keyset-paginated. Analyst, manager."""
    flt = audit_queries.AuditFilters(
        entity_type=entity_type,
        entity_id=entity_id,
        action=action,
        actor_user_id=actor_user_id,
        source=source,
        date_from=date_from,
        date_to=date_to,
    )
    items, next_cursor = audit_queries.list_audit_log(db, flt, limit, cursor)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/orders/{order_id}/history", response_model=OrderHistory, tags=["orders"])
def order_history(
    order_id: OrderId,
    _user: CurrentUser,
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """What happened to the order (created, payments, refunds, denied refunds, receipts),
    oldest first, keyset-paginated. Any role."""
    events, next_cursor = audit_queries.order_history(db, order_id, limit, cursor)
    return {"order_id": order_id, "events": events, "next_cursor": next_cursor}
