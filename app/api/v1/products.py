from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.auth import CurrentUser
from app.db import get_db
from app.schemas.products import ProductList
from app.services import products as service

router = APIRouter(tags=["products"])


@router.get("/products", response_model=ProductList)
def list_products(
    _user: CurrentUser,
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    cursor: Annotated[str | None, Query(description="next_cursor of the previous page")] = None,
):
    """Active products by id, keyset-paginated (pass `next_cursor` back). Any role."""
    items, next_cursor = service.list_products(db, limit, cursor)
    return {"items": items, "next_cursor": next_cursor}
