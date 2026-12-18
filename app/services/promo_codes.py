"""Promo codes: create (manager) and list."""

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import RequestContext
from app.errors import APIError
from app.models import PromoCode
from app.schemas.promo_codes import PromoCodeCreate
from app.services import audit
from app.services.cursor import decode_id_cursor, encode_id_cursor

UNIQUE_CODE = "uq_promo_codes_code"


def _exists(code: str) -> APIError:
    return APIError(
        409,
        "promo_code_exists",
        f"Promo code {code} already exists.",
        hint="Choose another code, or use GET /promo-codes to inspect the existing one.",
        details={"code": code},
    )


def create_promo_code(db: Session, ctx: RequestContext, data: PromoCodeCreate) -> PromoCode:
    # One clock: the DB's, like the atomic promo-use UPDATE in orders._consume_promo. An
    # app-clock default could make a code created "now" not yet valid under clock skew.
    valid_from = data.valid_from or db.scalar(select(func.now()))
    if data.valid_to is not None and data.valid_to <= valid_from:
        raise APIError(
            422,
            "invalid_validity_window",
            "valid_to must be later than valid_from (now, when valid_from is omitted).",
            hint="Move valid_to into the future or omit it for a code without end date.",
            details={"valid_from": valid_from.isoformat(), "valid_to": data.valid_to.isoformat()},
        )
    if db.scalar(select(PromoCode.id).where(PromoCode.code == data.code)) is not None:
        raise _exists(data.code)
    promo = PromoCode(
        code=data.code,
        kind=data.kind,
        percent_bp=data.percent_bp,
        amount_cents=data.amount_cents,
        min_order_cents=data.min_order_cents,
        valid_from=valid_from,
        valid_to=data.valid_to,
        max_uses=data.max_uses,
        created_by_user_id=ctx.user.id,
    )
    try:
        db.add(promo)
        db.flush()
        audit.record(
            db,
            ctx,
            "promo_code.created",
            "promo_code",
            promo.id,
            {
                "code": promo.code,
                "kind": promo.kind,
                "percent_bp": promo.percent_bp,
                "amount_cents": promo.amount_cents,
                "max_uses": promo.max_uses,
            },
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Backstop for a concurrent create of the same code.
        if getattr(getattr(exc.orig, "diag", None), "constraint_name", None) == UNIQUE_CODE:
            raise _exists(data.code) from exc
        raise
    except Exception:
        db.rollback()
        raise
    db.refresh(promo)
    return promo


def list_promo_codes(
    db: Session, limit: int, cursor: str | None, active: bool | None
) -> tuple[list[PromoCode], str | None]:
    """Promo codes by id, keyset-paginated; `active` filters on is_active."""
    q = select(PromoCode)
    if active is not None:
        q = q.where(PromoCode.is_active.is_(active))
    if cursor is not None:
        q = q.where(PromoCode.id > decode_id_cursor(cursor))
    rows = list(db.scalars(q.order_by(PromoCode.id).limit(limit + 1)))
    if len(rows) > limit:
        rows = rows[:limit]
        return rows, encode_id_cursor(rows[-1].id)
    return rows, None
