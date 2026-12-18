from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from app.api.v1.orders import OrderId
from app.auth import CurrentUser, RequestContext, get_request_context, require_role
from app.db import get_db
from app.errors import APIError
from app.models.enums import UserRole
from app.schemas.orders import DB_INT_MAX
from app.schemas.refunds import (
    IDEMPOTENCY_KEY_PATTERN,
    MAX_IDEMPOTENCY_KEY_LENGTH,
    RefundList,
    RefundRequest,
    RefundResult,
)
from app.schemas.types import DbSafeStr
from app.services import refunds as service

router = APIRouter(tags=["refunds"])

DB = Annotated[Session, Depends(get_db)]
Ctx = Annotated[RequestContext, Depends(get_request_context)]

_support_or_manager = require_role(UserRole.SUPPORT, UserRole.MANAGER)


DRY_RUN_DOC = "Validate and compute only; writes nothing"
_BOOL = TypeAdapter(bool)


def _raw_dry_run(request: Request) -> bool:
    """dry_run as the endpoint will parse it; an invalid value counts as a real call."""
    try:
        return _BOOL.validate_python(request.query_params.get("dry_run", "false"))
    except ValidationError:
        return False


def _raw_order_id(request: Request) -> int | None:
    raw = request.path_params.get("order_id", "")
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= DB_INT_MAX else None


def refund_role_guard(request: Request, ctx: Ctx, db: DB) -> None:
    """Same 403 as require_role(support, manager), decided before any parameter validation
    (so another role always gets 403). A real (non-dry-run) attempt is also audited as
    `refund.denied` on the order. It reads order_id / dry_run from the raw request: the
    endpoint declares and validates them, once. Router-level auth runs first."""
    try:
        _support_or_manager(ctx.user)
    except APIError as exc:
        order_id = _raw_order_id(request)
        if order_id is not None and not _raw_dry_run(request):
            service.record_denial(db, ctx, order_id, exc.code, role=ctx.user.role)
        raise


@router.post(
    "/orders/{order_id}/refunds",
    response_model=RefundResult,
    status_code=201,
    dependencies=[Depends(refund_role_guard)],
    responses={
        200: {"description": "Dry run, or replay of an earlier request with the same key"},
        403: {"description": "forbidden / refund_limit_exceeded"},
        409: {"description": "order_not_refundable, nothing_to_refund, idempotency_key_reused"},
        422: {"description": "item_not_in_order, refund_quantity_exceeds_remaining, ..."},
    },
)
def create_refund(
    order_id: OrderId,
    body: RefundRequest,
    response: Response,
    db: DB,
    ctx: Ctx,
    dry_run: Annotated[bool, Query(description=DRY_RUN_DOC)] = False,
    idempotency_key: Annotated[
        DbSafeStr | None,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=MAX_IDEMPOTENCY_KEY_LENGTH,
            pattern=IDEMPOTENCY_KEY_PATTERN,
            description="Printable ASCII, no spaces. Repeating a request with the same key "
            "returns the original refund",
        ),
    ] = None,
):
    """Refund a paid order (support ≤ 200.00 EUR per refund, manager unlimited).

    No `items`: everything still refundable. With `items`: those lines (`quantity` defaults to
    the line's remaining units). Amounts are computed from the stored line shares; shipping is
    returned by the refund that leaves nothing refundable. 201 created, 200 for a dry run
    (`id` null) or an idempotent replay.
    """
    result, created = service.create_refund(
        db, ctx, order_id, body, dry_run=dry_run, idempotency_key=idempotency_key
    )
    if not created:
        response.status_code = 200
    return result


@router.get("/orders/{order_id}/refunds", response_model=RefundList)
def list_refunds(order_id: OrderId, _user: CurrentUser, db: DB):
    """Refunds of an order, oldest first, with their lines. Any role."""
    return {"order_id": order_id, "refunds": service.list_refunds(db, order_id)}
