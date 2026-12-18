"""Permission matrix (PLAN §3), checked end to end through the real routes.

Every request is valid for the endpoint, so an allowed role gets the success status and a
denied role gets 403 `forbidden` (never 422 or 404: the role check comes first). A route that
is not in MATRIX fails `test_matrix_covers_every_route`, so a new endpoint cannot ship without
a decision about who may call it.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy.orm import Session

from app.main import create_app
from app.services.refunds import SUPPORT_REFUND_LIMIT_CENTS
from tests.factories import make_order, make_paid_order, make_product, make_reservation
from tests.routes import v1_operations

ALL = frozenset({"manager", "support", "analyst"})
STAFF = frozenset({"manager", "support"})
INSIGHT = frozenset({"manager", "analyst"})
MANAGER = frozenset({"manager"})


@dataclass(frozen=True)
class Call:
    method: str
    path: str  # route template, as FastAPI registers it
    allowed: frozenset[str]
    ok: int
    # Builds (path, request kwargs) from fresh fixture rows.
    build: Callable[[Session], tuple[str, dict[str, Any]]]


def _static(path: str, **kw: Any) -> Callable[[Session], tuple[str, dict[str, Any]]]:
    return lambda db: (path, kw)


def _order(suffix: str = "", **kw: Any):
    return lambda db: (f"/api/v1/orders/{make_paid_order(db).id}{suffix}", kw)


def _new_order(db: Session):
    product = make_product(db)
    body = {
        "customer_email": "matrix@example.com",
        "customer_name": "Matrix Test",
        "items": [{"product_id": product.id, "quantity": 1}],
    }
    return "/api/v1/orders", {"json": body}


def _pay(db: Session):
    return f"/api/v1/orders/{make_order(db).id}/pay", {}


def _reserve(db: Session):
    body = {"product_id": make_product(db).id, "quantity": 1}
    return "/api/v1/reservations", {"json": body}


def _release(db: Session):
    return f"/api/v1/reservations/{make_reservation(db).id}/release", {}


def _new_promo(db: Session):
    return "/api/v1/promo-codes", {
        "json": {"code": "MATRIX10", "kind": "percent", "percent_bp": 1000}
    }


TODAY = datetime.now(UTC).date()  # reports use UTC days
SALES = {"date_from": (TODAY - timedelta(days=30)).isoformat(), "date_to": TODAY.isoformat()}

MATRIX = [
    Call("GET", "/api/v1/me", ALL, 200, _static("/api/v1/me")),
    Call("GET", "/api/v1/products", ALL, 200, _static("/api/v1/products")),
    Call("GET", "/api/v1/policies/{name}", ALL, 200, _static("/api/v1/policies/refunds")),
    Call("GET", "/api/v1/orders", ALL, 200, _static("/api/v1/orders")),
    Call("GET", "/api/v1/orders/{order_id}", ALL, 200, _order()),
    Call("GET", "/api/v1/orders/{order_id}/history", ALL, 200, _order("/history")),
    Call("GET", "/api/v1/orders/{order_id}/price-breakdown", ALL, 200, _order("/price-breakdown")),
    Call("GET", "/api/v1/orders/{order_id}/refunds", ALL, 200, _order("/refunds")),
    Call("POST", "/api/v1/orders", STAFF, 201, _new_order),
    Call("POST", "/api/v1/orders/{order_id}/pay", STAFF, 201, _pay),
    Call("POST", "/api/v1/orders/{order_id}/receipt/resend", STAFF, 202, _order("/receipt/resend")),
    Call(
        "POST",
        "/api/v1/orders/{order_id}/refunds",
        STAFF,
        201,
        _order("/refunds", json={"reason": "Matrix test"}),
    ),  # fmt: skip
    Call("GET", "/api/v1/reservations", ALL, 200, _static("/api/v1/reservations")),
    Call("POST", "/api/v1/reservations", STAFF, 201, _reserve),
    Call("POST", "/api/v1/reservations/{reservation_id}/release", STAFF, 200, _release),
    Call("GET", "/api/v1/promo-codes", ALL, 200, _static("/api/v1/promo-codes")),
    Call("POST", "/api/v1/promo-codes", MANAGER, 201, _new_promo),
    Call(
        "GET", "/api/v1/reports/sales", INSIGHT, 200, _static("/api/v1/reports/sales", params=SALES)
    ),
    Call("GET", "/api/v1/audit-log", INSIGHT, 200, _static("/api/v1/audit-log")),
]


def _cases():
    for call in MATRIX:
        for role in sorted(ALL):
            yield pytest.param(call, role, id=f"{call.method} {call.path} as {role}")


@pytest.mark.parametrize(("call", "role"), list(_cases()))
def test_permission_matrix(request, db_session: Session, call: Call, role: str) -> None:
    client = request.getfixturevalue(f"as_{role}")
    path, kw = call.build(db_session)
    resp = client.request(call.method, path, **kw)
    if role in call.allowed:
        assert resp.status_code == call.ok, resp.text
    else:
        assert resp.status_code == 403, resp.text
        error = resp.json()["error"]
        assert error["code"] == "forbidden"
        assert error["details"] == {"required_roles": sorted(call.allowed), "role": role}


def test_matrix_covers_every_route() -> None:
    """Every /api/v1 route (hidden ones too) has exactly one row, and every row is real."""
    rows = [(c.method, c.path) for c in MATRIX]
    assert len(rows) == len(set(rows)), "duplicate MATRIX row"
    operations = v1_operations(create_app())
    assert operations
    assert operations == set(rows)


@pytest.mark.parametrize(("role", "status"), [("support", 403), ("manager", 201)])
def test_support_refund_limit(request, db_session: Session, role: str, status: int) -> None:
    """The ≤ 200 EUR cell: support may refund small amounts only; a manager has no limit."""
    product = make_product(db_session, unit_price_cents=SUPPORT_REFUND_LIMIT_CENTS)
    order = make_paid_order(db_session, items=[(product, 1)])
    assert order.total_cents > SUPPORT_REFUND_LIMIT_CENTS
    client = request.getfixturevalue(f"as_{role}")
    resp = client.post(f"/api/v1/orders/{order.id}/refunds", json={"reason": "Matrix test"})
    assert resp.status_code == status, resp.text
    if status == 403:
        assert resp.json()["error"]["code"] == "refund_limit_exceeded"
