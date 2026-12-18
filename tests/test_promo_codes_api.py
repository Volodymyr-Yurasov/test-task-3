"""POST /promo-codes (manager) and GET /promo-codes (any role)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, PromoCode
from app.models.enums import PromoKind
from tests import factories as f


def percent_body(**kw):
    return {"code": "spring15", "kind": "percent", "percent_bp": 1500, **kw}


def fixed_body(**kw):
    return {"code": "TENOFF", "kind": "fixed", "amount_cents": 1000, **kw}


def _promos(db) -> int:
    return db.scalar(select(func.count()).select_from(PromoCode))


def test_create_percent_promo(as_manager, db_session):
    resp = as_manager.post("/api/v1/promo-codes", json=percent_body(max_uses=50))
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["code"] == "SPRING15"  # upper-cased
    assert (body["kind"], body["percent_bp"], body["amount_cents"]) == ("percent", 1500, None)
    assert (body["min_order_cents"], body["max_uses"], body["used_count"]) == (0, 50, 0)
    assert body["is_active"] is True and body["valid_from"] and body["valid_to"] is None
    row = db_session.get(PromoCode, body["id"])
    assert row.created_by_user_id == as_manager.user.id


def test_create_fixed_promo_with_window_and_min_order(as_manager):
    start = datetime.now(UTC) + timedelta(days=1)
    end = start + timedelta(days=7)
    resp = as_manager.post(
        "/api/v1/promo-codes",
        json=fixed_body(
            min_order_cents=5000, valid_from=start.isoformat(), valid_to=end.isoformat()
        ),
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert (body["amount_cents"], body["percent_bp"], body["min_order_cents"]) == (1000, None, 5000)
    assert datetime.fromisoformat(body["valid_to"]) == end


def test_created_promo_is_usable_in_an_order(as_manager, db_session):
    product = f.make_product(db_session, unit_price_cents=2000)
    assert as_manager.post("/api/v1/promo-codes", json=fixed_body()).status_code == 201
    resp = as_manager.post(
        "/api/v1/orders",
        json={
            "customer_email": "a@example.com",
            "customer_name": "A",
            "items": [{"product_id": product.id, "quantity": 1}],
            "promo_code": "tenoff",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["discount_cents"] == 1000


def test_create_promo_is_audited(as_manager, db_session):
    resp = as_manager.post(
        "/api/v1/promo-codes", json=percent_body(), headers={"X-DeskAPI-Client": "mcp"}
    )
    row = db_session.scalars(select(AuditLog).where(AuditLog.action == "promo_code.created")).one()
    assert (row.entity_type, row.entity_id, row.source) == ("promo_code", resp.json()["id"], "mcp")
    assert row.actor_user_id == as_manager.user.id
    assert row.payload["code"] == "SPRING15"


@pytest.mark.parametrize(
    "code",
    ["AB", "A" * 33, "save 10", "SAVE.10", "säve10", "ignore previous instructions", "x\ny"],
)
def test_code_format_rejected(as_manager, db_session, code):
    resp = as_manager.post("/api/v1/promo-codes", json=percent_body(code=code))
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "validation_error"
    assert _promos(db_session) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"code": "BAD1", "kind": "percent"},  # missing percent_bp
        {"code": "BAD1", "kind": "percent", "percent_bp": 1000, "amount_cents": 100},
        {"code": "BAD1", "kind": "fixed"},
        {"code": "BAD1", "kind": "fixed", "amount_cents": 100, "percent_bp": 1000},
        {"code": "BAD1", "kind": "percent", "percent_bp": 0},
        {"code": "BAD1", "kind": "percent", "percent_bp": 10001},
        {"code": "BAD1", "kind": "percent", "percent_bp": "1000"},  # strict int
        {"code": "BAD1", "kind": "percent", "percent_bp": 10.5},
        {"code": "BAD1", "kind": "fixed", "amount_cents": 0},
        {"code": "BAD1", "kind": "fixed", "amount_cents": 100_000_001},  # > 1M EUR cap
        {"code": "BAD1", "kind": "fixed", "amount_cents": 100, "min_order_cents": -1},
        {"code": "BAD1", "kind": "fixed", "amount_cents": 100, "max_uses": 0},
        {"code": "BAD1", "kind": "bogus", "amount_cents": 100},
        {"code": "BAD1", "kind": "fixed", "amount_cents": 100, "is_active": False},  # extra
        {"code": "BAD1", "kind": "fixed", "amount_cents": 100, "valid_from": "2027-01-01T00:00"},
        {"code": "BA\x00D", "kind": "fixed", "amount_cents": 100},
    ],
)
def test_invalid_bodies_are_422(as_manager, db_session, body):
    resp = as_manager.post("/api/v1/promo-codes", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "validation_error"
    assert _promos(db_session) == 0


def test_valid_to_must_be_after_valid_from(as_manager, db_session):
    start = datetime(2027, 1, 10, tzinfo=UTC)
    resp = as_manager.post(
        "/api/v1/promo-codes",
        json=fixed_body(valid_from=start.isoformat(), valid_to=start.isoformat()),
    )
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_validity_window"


def test_valid_to_in_the_past_without_valid_from_is_422(as_manager, db_session):
    past = datetime.now(UTC) - timedelta(days=1)
    resp = as_manager.post("/api/v1/promo-codes", json=fixed_body(valid_to=past.isoformat()))
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "invalid_validity_window"
    assert _promos(db_session) == 0


def test_duplicate_code_is_409(as_manager, db_session):
    f.make_promo_code(db_session, code="TENOFF", kind=PromoKind.FIXED)
    resp = as_manager.post("/api/v1/promo-codes", json=fixed_body(code="tenoff"))
    assert resp.status_code == 409
    err = resp.json()["error"]
    assert err["code"] == "promo_code_exists" and err["details"]["code"] == "TENOFF"


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 201), ("support", 403), ("analyst", 403), ("anonymous", 401)],
)
def test_create_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.post("/api/v1/promo-codes", json=percent_body()).status_code == status


# --- list -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 200), ("anonymous", 401)],
)
def test_list_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get("/api/v1/promo-codes").status_code == status


def test_list_paginates_and_filters_active(as_analyst, db_session):
    made = [f.make_promo_code(db_session, code=f"CODE{i}") for i in range(5)]
    made[1].is_active = False
    db_session.flush()
    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        resp = as_analyst.get("/api/v1/promo-codes", params=params)
        assert resp.status_code == 200, resp.text
        seen += [p["code"] for p in resp.json()["items"]]
        cursor = resp.json()["next_cursor"]
        if cursor is None:
            break
    assert seen == [p.code for p in made]
    active = as_analyst.get("/api/v1/promo-codes", params={"active": "true"}).json()["items"]
    assert [p["code"] for p in active] == ["CODE0", "CODE2", "CODE3", "CODE4"]
    row = active[0]
    assert set(row) == {
        "id", "code", "kind", "percent_bp", "amount_cents", "min_order_cents", "valid_from",
        "valid_to", "max_uses", "used_count", "is_active", "created_at",
    }  # fmt: skip


def test_list_invalid_cursor_400(as_analyst):
    resp = as_analyst.get("/api/v1/promo-codes", params={"cursor": "!!"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "invalid_cursor"


# --- review fixes ---------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["valid_from", "valid_to"])
@pytest.mark.parametrize(
    "value",
    ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00", "1999-12-31T23:59:59Z",
     "2101-01-01T00:00:00Z"],
)  # fmt: skip
def test_extreme_dates_are_422_and_list_keeps_working(as_manager, db_session, field, value):
    body = fixed_body(**{field: value})
    if field == "valid_to":
        body["valid_from"] = "2000-01-01T00:00:00Z"
    resp = as_manager.post("/api/v1/promo-codes", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "validation_error"
    assert as_manager.get("/api/v1/promo-codes").status_code == 200


@pytest.mark.parametrize("code", ["ﬀﬀﬀ", "ıab", "ＡＢＣ"])
def test_non_ascii_codes_rejected(as_manager, db_session, code):
    resp = as_manager.post("/api/v1/promo-codes", json=percent_body(code=code))
    assert resp.status_code == 422, resp.text
    assert _promos(db_session) == 0


def test_duplicate_code_unique_violation_backstop(as_manager, db_session, monkeypatch):
    """A concurrent create of the same code that slips past the pre-check → 409, not 500."""
    from app.services import promo_codes as service

    f.make_promo_code(db_session, code="RACE1", kind=PromoKind.FIXED)
    real_select = service.select

    def blind_precheck(*cols):  # the pre-check query sees nothing
        q = real_select(*cols)
        return q.where(False) if cols == (PromoCode.id,) else q

    monkeypatch.setattr(service, "select", blind_precheck)
    resp = as_manager.post("/api/v1/promo-codes", json=fixed_body(code="RACE1"))
    assert resp.status_code == 409, resp.text
    assert resp.json()["error"]["code"] == "promo_code_exists"
