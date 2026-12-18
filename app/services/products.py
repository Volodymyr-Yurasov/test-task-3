from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Product
from app.services.cursor import decode_id_cursor, encode_id_cursor
from app.services.reservations import held_quantity


def list_products(
    db: Session, limit: int, cursor: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    """Active products by id, keyset-paginated, with `available` = stock − held units."""
    q = select(
        Product.id,
        Product.sku,
        Product.name,
        Product.unit_price_cents,
        Product.stock,
        (Product.stock - held_quantity(Product.id)).label("available"),
    ).where(Product.is_active)
    if cursor is not None:
        q = q.where(Product.id > decode_id_cursor(cursor))
    rows = [dict(r._mapping) for r in db.execute(q.order_by(Product.id).limit(limit + 1))]
    if len(rows) > limit:
        rows = rows[:limit]
        return rows, encode_id_cursor(rows[-1]["id"])
    return rows, None
