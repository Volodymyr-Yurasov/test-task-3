"""Reservations: temporary stock holds (PLAN §9.14).

A reservation holds stock while status = 'active' AND expires_at > now() (DB clock). Stock
itself never changes: available = stock − Σ holding reservations, computed while the product
row is locked, so concurrent reservations for the last units serialise.
"""

from typing import Any

from sqlalchemy import and_, case, func, literal, select, tuple_, update
from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.errors import APIError
from app.models import Product, Reservation
from app.models.enums import ReservationStatus
from app.schemas.reservations import ReservationCreate
from app.services import audit
from app.services.cursor import decode_cursor, encode_cursor

ACTIVE = ReservationStatus.ACTIVE.value
EXPIRED = ReservationStatus.EXPIRED.value

# Stock-holding reservations (DB clock).
HOLDING = and_(Reservation.status == ACTIVE, Reservation.expires_at > func.now())
# Status as clients should see it: an active reservation past its expiry is expired, even
# before the expiry job has written that down.
EFFECTIVE_STATUS = case(
    (and_(Reservation.status == ACTIVE, Reservation.expires_at <= func.now()), literal(EXPIRED)),
    else_=Reservation.status,
)


def held_quantity(product_id_col: Any):
    """Scalar subquery: units of `product_id_col` held by reservations right now."""
    return (
        select(func.coalesce(func.sum(Reservation.quantity), 0))
        .where(Reservation.product_id == product_id_col, HOLDING)
        .scalar_subquery()
    )


def _row_query():
    return select(
        Reservation.id,
        Reservation.product_id,
        Product.sku,
        Reservation.quantity,
        EFFECTIVE_STATUS.label("status"),
        Reservation.order_id,
        Reservation.expires_at,
        Reservation.created_at,
        Reservation.created_by_user_id,
    ).join(Product, Product.id == Reservation.product_id)


def _get_row(db: Session, reservation_id: int) -> dict[str, Any]:
    return dict(db.execute(_row_query().where(Reservation.id == reservation_id)).one()._mapping)


def _not_found(reservation_id: int) -> APIError:
    return APIError(
        404,
        "reservation_not_found",
        f"Reservation {reservation_id} does not exist.",
        hint="Use GET /reservations to list reservations.",
        details={"reservation_id": reservation_id},
    )


def create_reservation(db: Session, ctx: RequestContext, data: ReservationCreate) -> dict:
    try:
        product = db.scalars(
            select(Product)
            .where(Product.id == data.product_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).first()
        if product is None or not product.is_active:
            raise APIError(
                422,
                "product_unavailable",
                f"Product {data.product_id} does not exist or is no longer sold.",
                hint="Use GET /products to list available products.",
                details={"product_ids": [data.product_id]},
            )
        available = product.stock - db.scalar(select(held_quantity(literal(product.id))))
        if data.quantity > available:
            raise APIError(
                409,
                "insufficient_stock",
                f"Only {available} unit(s) of {product.sku} are available; "
                f"{data.quantity} requested.",
                hint="Reserve fewer units, or wait for other reservations to expire.",
                details={
                    "product_id": product.id,
                    "requested": data.quantity,
                    "available": available,
                },
            )
        reservation = Reservation(
            product_id=product.id,
            quantity=data.quantity,
            status=ReservationStatus.ACTIVE,
            expires_at=func.now() + func.make_interval(0, 0, 0, 0, 0, data.ttl_minutes),
            created_by_user_id=ctx.user.id,
        )
        db.add(reservation)
        db.flush()
        audit.record(
            db,
            ctx,
            "reservation.created",
            "reservation",
            reservation.id,
            {
                "product_id": product.id,
                "quantity": data.quantity,
                "ttl_minutes": data.ttl_minutes,
            },
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return _get_row(db, reservation.id)


def release_reservation(db: Session, ctx: RequestContext, reservation_id: int) -> dict:
    try:
        row = db.execute(
            select(Reservation, EFFECTIVE_STATUS.label("effective"))
            .where(Reservation.id == reservation_id)
            .with_for_update(of=Reservation)
            .execution_options(populate_existing=True)
        ).first()
        if row is None:
            raise _not_found(reservation_id)
        reservation, effective = row
        if effective != ACTIVE:
            raise APIError(
                409,
                "reservation_not_active",
                f"Reservation {reservation_id} is '{effective}'; only active reservations can "
                "be released.",
                hint="Nothing to do: the reservation no longer holds stock.",
                details={"reservation_id": reservation_id, "status": effective},
            )
        reservation.status = ReservationStatus.RELEASED
        audit.record(
            db,
            ctx,
            "reservation.released",
            "reservation",
            reservation.id,
            {"product_id": reservation.product_id, "quantity": reservation.quantity},
        )
        db.commit()
    except Exception:
        db.rollback()
        raise
    return _get_row(db, reservation_id)


def list_reservations(
    db: Session,
    status: ReservationStatus | None,
    product_id: int | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[dict[str, Any]], str | None]:
    """Newest first (created_at DESC, id DESC), keyset-paginated; `status` is effective."""
    q = _row_query()
    if status is not None:
        q = q.where(status.value == EFFECTIVE_STATUS)
    if product_id is not None:
        q = q.where(Reservation.product_id == product_id)
    if cursor is not None:
        q = q.where(tuple_(Reservation.created_at, Reservation.id) < tuple_(*decode_cursor(cursor)))
    q = q.order_by(Reservation.created_at.desc(), Reservation.id.desc()).limit(limit + 1)
    rows = [dict(r._mapping) for r in db.execute(q)]
    if len(rows) > limit:
        rows = rows[:limit]
        return rows, encode_cursor(rows[-1]["created_at"], rows[-1]["id"])
    return rows, None


def expire_due(db: Session, batch_size: int = 1000) -> int:
    """Write status 'expired' for active reservations past expires_at, in batches (one short
    transaction each; SKIP LOCKED so a concurrent release is never blocked). Each expired row
    is audited with source=system. Returns the number expired."""
    if batch_size < 1:
        raise ValueError("batch_size must be at least 1")  # LIMIT 0 would loop forever
    total = 0
    while True:
        due = (
            select(Reservation.id)
            .where(Reservation.status == ACTIVE, Reservation.expires_at <= func.now())
            .order_by(Reservation.id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
            .scalar_subquery()
        )
        expired = db.execute(
            update(Reservation)
            .where(Reservation.id.in_(due))
            .values(status=EXPIRED, updated_at=func.now())
            .returning(Reservation.id, Reservation.product_id, Reservation.quantity)
            .execution_options(synchronize_session=False)
        ).all()
        for r in expired:
            audit.record_system(
                db,
                "reservation.expired",
                "reservation",
                r.id,
                {"product_id": r.product_id, "quantity": r.quantity},
            )
        db.commit()
        total += len(expired)
        if len(expired) < batch_size:
            return total
