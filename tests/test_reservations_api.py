"""Reservations: create / release / list, available stock on products, expiry job."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, update

from app import jobs
from app.models import AuditLog, Product, Reservation
from app.models.enums import ReservationStatus
from tests import factories as f


def reserve(client, product_id, quantity=1, **kw):
    return client.post(
        "/api/v1/reservations", json={"product_id": product_id, "quantity": quantity, **kw}
    )


def _count(db, model=Reservation) -> int:
    return db.scalar(select(func.count()).select_from(model))


def _expire_now(db, reservation_id):
    """Move expires_at into the past (DB clock), as if the TTL had run out."""
    db.execute(
        update(Reservation)
        .where(Reservation.id == reservation_id)
        .values(expires_at=func.now() - timedelta(seconds=1))
    )
    db.flush()


# --- create ---------------------------------------------------------------------------------


def test_create_reservation(as_support, db_session):
    product = f.make_product(db_session, stock=5)
    resp = reserve(as_support, product.id, 2, ttl_minutes=30)
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert (body["product_id"], body["sku"], body["quantity"]) == (product.id, product.sku, 2)
    assert body["status"] == "active" and body["order_id"] is None
    ttl = datetime.fromisoformat(body["expires_at"]) - datetime.fromisoformat(body["created_at"])
    assert timedelta(minutes=29) < ttl <= timedelta(minutes=30, seconds=1)
    assert body["created_by_user_id"] == as_support.user.id
    db_session.expire_all()
    assert db_session.get(Product, product.id).stock == 5  # stock itself never changes


def test_default_ttl_is_15_minutes(as_support, db_session):
    body = reserve(as_support, f.make_product(db_session).id).json()
    ttl = datetime.fromisoformat(body["expires_at"]) - datetime.fromisoformat(body["created_at"])
    assert timedelta(minutes=14) < ttl <= timedelta(minutes=15, seconds=1)


def test_insufficient_stock(as_support, db_session):
    product = f.make_product(db_session, stock=3)
    assert reserve(as_support, product.id, 2).status_code == 201
    resp = reserve(as_support, product.id, 2)
    assert resp.status_code == 409
    err = resp.json()["error"]
    assert err["code"] == "insufficient_stock"
    assert err["details"] == {"product_id": product.id, "requested": 2, "available": 1}
    assert reserve(as_support, product.id, 1).status_code == 201  # exactly the rest


def test_expired_and_released_reservations_do_not_hold_stock(as_support, db_session):
    product = f.make_product(db_session, stock=2)
    a = reserve(as_support, product.id, 1).json()
    b = reserve(as_support, product.id, 1).json()
    assert reserve(as_support, product.id, 1).status_code == 409
    _expire_now(db_session, a["id"])  # expired by time, not yet swept by the job
    assert as_support.post(f"/api/v1/reservations/{b['id']}/release").status_code == 200
    assert reserve(as_support, product.id, 2).status_code == 201


@pytest.mark.parametrize("active", [False, None])
def test_unknown_or_inactive_product_is_422(as_support, db_session, active):
    product_id = f.make_product(db_session, is_active=False).id if active is False else 999_999
    resp = reserve(as_support, product_id)
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "product_unavailable"
    assert _count(db_session) == 0


@pytest.mark.parametrize(
    "body",
    [
        {"quantity": 1},
        {"product_id": 1, "quantity": 0},
        {"product_id": 1, "quantity": 101},
        {"product_id": 1, "quantity": "1"},
        {"product_id": "1", "quantity": 1},
        {"product_id": 1, "quantity": 1, "ttl_minutes": 0},
        {"product_id": 1, "quantity": 1, "ttl_minutes": 1441},
        {"product_id": 1, "quantity": 1, "status": "converted"},
        {"product_id": 2**63, "quantity": 1},
    ],
)
def test_invalid_create_bodies(as_support, body):
    resp = as_support.post("/api/v1/reservations", json=body)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "validation_error"


def test_create_is_audited(as_support, db_session):
    product = f.make_product(db_session)
    resp = as_support.post(
        "/api/v1/reservations",
        json={"product_id": product.id, "quantity": 1},
        headers={"X-DeskAPI-Client": "mcp", "X-Request-ID": "res-1"},
    )
    row = db_session.scalars(select(AuditLog).where(AuditLog.action == "reservation.created")).one()
    assert (row.entity_type, row.entity_id) == ("reservation", resp.json()["id"])
    assert (row.source, row.request_id, row.actor_user_id) == ("mcp", "res-1", as_support.user.id)
    assert row.payload["product_id"] == product.id and row.payload["quantity"] == 1


# --- release --------------------------------------------------------------------------------


def test_release(as_manager, db_session):
    res = reserve(as_manager, f.make_product(db_session).id).json()
    resp = as_manager.post(f"/api/v1/reservations/{res['id']}/release")
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "released"
    assert (
        db_session.scalars(select(AuditLog).where(AuditLog.action == "reservation.released"))
        .one()
        .entity_id
        == res["id"]
    )


def test_release_twice_is_409(as_support, db_session):
    res = reserve(as_support, f.make_product(db_session).id).json()
    as_support.post(f"/api/v1/reservations/{res['id']}/release")
    resp = as_support.post(f"/api/v1/reservations/{res['id']}/release")
    assert resp.status_code == 409
    err = resp.json()["error"]
    assert err["code"] == "reservation_not_active" and err["details"]["status"] == "released"


def test_release_expired_is_409(as_support, db_session):
    res = reserve(as_support, f.make_product(db_session).id).json()
    _expire_now(db_session, res["id"])
    resp = as_support.post(f"/api/v1/reservations/{res['id']}/release")
    assert resp.status_code == 409
    assert resp.json()["error"]["details"]["status"] == "expired"


def test_release_unknown_is_404(as_support):
    resp = as_support.post("/api/v1/reservations/999999/release")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "reservation_not_found"


# --- roles ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 201), ("support", 201), ("analyst", 403), ("anonymous", 401)],
)
def test_create_role_matrix(request, db_session, who, status):
    product = f.make_product(db_session)
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert reserve(c, product.id).status_code == status


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 403), ("anonymous", 401)],
)
def test_release_role_matrix(request, db_session, who, status):
    res = f.make_reservation(db_session)
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.post(f"/api/v1/reservations/{res.id}/release").status_code == status


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 200), ("anonymous", 401)],
)
def test_list_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get("/api/v1/reservations").status_code == status


# --- list -----------------------------------------------------------------------------------


def test_list_effective_status_filter_and_pagination(as_analyst, db_session):
    product = f.make_product(db_session, stock=50)
    active = [f.make_reservation(db_session, product=product) for _ in range(3)]
    released = f.make_reservation(db_session, product=product, status=ReservationStatus.RELEASED)
    lapsed = f.make_reservation(
        db_session, product=product, expires_at=datetime.now(UTC) - timedelta(minutes=1)
    )  # still 'active' in the table, past its expiry
    rows = as_analyst.get("/api/v1/reservations", params={"limit": 100}).json()["items"]
    status_by_id = {r["id"]: r["status"] for r in rows}
    assert status_by_id[lapsed.id] == "expired"
    assert status_by_id[released.id] == "released"

    def ids(status):
        resp = as_analyst.get("/api/v1/reservations", params={"status": status})
        return {r["id"] for r in resp.json()["items"]}

    assert ids("active") == {r.id for r in active}
    assert ids("expired") == {lapsed.id}
    assert ids("released") == {released.id}

    seen, cursor = [], None
    while True:
        params = {"limit": 2, **({"cursor": cursor} if cursor else {})}
        body = as_analyst.get("/api/v1/reservations", params=params).json()
        seen += [r["id"] for r in body["items"]]
        cursor = body["next_cursor"]
        if cursor is None:
            break
    assert sorted(seen) == sorted(status_by_id) and len(seen) == len(set(seen))


def test_list_filter_by_product(as_analyst, db_session):
    a, b = f.make_product(db_session), f.make_product(db_session)
    ra = f.make_reservation(db_session, product=a)
    f.make_reservation(db_session, product=b)
    rows = as_analyst.get("/api/v1/reservations", params={"product_id": a.id}).json()["items"]
    assert [r["id"] for r in rows] == [ra.id]


def test_list_bad_params(as_analyst):
    assert as_analyst.get("/api/v1/reservations", params={"status": "bogus"}).status_code == 422
    resp = as_analyst.get("/api/v1/reservations", params={"cursor": "zzz"})
    assert resp.status_code == 400 and resp.json()["error"]["code"] == "invalid_cursor"


# --- products.available ---------------------------------------------------------------------


def test_products_show_available(as_support, db_session):
    product = f.make_product(db_session, stock=10)
    reserve(as_support, product.id, 3)
    lapsed = f.make_reservation(db_session, product=product, quantity=4)
    _expire_now(db_session, lapsed.id)
    f.make_reservation(db_session, product=product, quantity=2, status=ReservationStatus.RELEASED)
    row = as_support.get("/api/v1/products").json()["items"][0]
    assert (row["stock"], row["available"]) == (10, 7)


# --- expiry job -----------------------------------------------------------------------------


def test_expire_job_marks_lapsed_and_audits_as_system(db_session):
    product = f.make_product(db_session)
    lapsed = [f.make_reservation(db_session, product=product) for _ in range(3)]
    keep = f.make_reservation(db_session, product=product)
    for r in lapsed:
        _expire_now(db_session, r.id)
    assert jobs.expire_reservations(db_session, batch_size=2) == 3
    db_session.expire_all()
    assert {db_session.get(Reservation, r.id).status for r in lapsed} == {"expired"}
    assert db_session.get(Reservation, keep.id).status == "active"
    rows = db_session.scalars(
        select(AuditLog).where(AuditLog.action == "reservation.expired")
    ).all()
    assert sorted(r.entity_id for r in rows) == sorted(r.id for r in lapsed)
    assert {(r.source, r.actor_user_id, r.entity_type) for r in rows} == {
        ("system", None, "reservation")
    }
    assert jobs.expire_reservations(db_session) == 0  # idempotent


def test_expire_job_cli(db_session, capsys):
    r = f.make_reservation(db_session)
    _expire_now(db_session, r.id)
    assert jobs.main(["expire-reservations"], session=db_session) == 0
    assert "expired 1 reservation" in capsys.readouterr().out


@pytest.mark.parametrize("size", ["0", "-1", "10001", "x"])
def test_expire_job_rejects_bad_batch_size(db_session, size):
    with pytest.raises(SystemExit):
        jobs.main(["expire-reservations", "--batch-size", size], session=db_session)


def test_expire_due_rejects_non_positive_batch(db_session):
    from app.services.reservations import expire_due

    with pytest.raises(ValueError):
        expire_due(db_session, batch_size=0)
