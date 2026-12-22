"""TEMPLATE -> app/api/v1/<area>.py, then in app/main.py:
    from app.api.v1 import notes
    api_v1.include_router(notes.router)

The router is thin: parse, check the role, call the service. Auth (401) is already applied to
all of /api/v1 in app/main.py; the role (403) is your decision here, and must match the row
you add to MATRIX in tests/test_permissions_matrix.py and the table in docs/PLAN.md §3.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.api.v1.orders import OrderId, SupportOrManager  # reuse the bounded id and role aliases
from app.auth import CurrentUser, RequestContext, get_request_context
from app.db import get_db
from app.schemas.notes import NoteCreate, NoteList, NoteOut
from app.services import notes as service

router = APIRouter(tags=["orders"])

DB = Annotated[Session, Depends(get_db)]
Ctx = Annotated[RequestContext, Depends(get_request_context)]


@router.post(
    "/orders/{order_id}/notes",
    response_model=NoteOut,
    status_code=201,
    dependencies=[SupportOrManager],  # roles: support, manager
    responses={404: {"description": "order_not_found"}, 409: {"description": "too_many_notes"}},
)
def create_note(order_id: OrderId, body: NoteCreate, db: DB, ctx: Ctx):
    """Add an internal note to an order (support, manager). At most 100 notes per order
    (409 `too_many_notes`). Audited as `order_note.created`."""
    return service.create_note(db, ctx, order_id, body)


@router.get(
    "/orders/{order_id}/notes",
    response_model=NoteList,
    responses={400: {"description": "invalid_cursor"}, 404: {"description": "order_not_found"}},
)
def list_notes(
    order_id: OrderId,
    _user: CurrentUser,  # any role, on purpose
    db: DB,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """An order's notes, oldest first, keyset-paginated. Any role. 404 `order_not_found`,
    400 `invalid_cursor`."""
    items, next_cursor = service.list_notes(db, order_id, limit, cursor)
    return {"items": items, "next_cursor": next_cursor}
