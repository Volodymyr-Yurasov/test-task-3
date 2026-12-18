"""GET /orders: filters, keyset pagination, compact rows."""

import base64
import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, event
from sqlalchemy.orm import Session

from app.models.enums import OrderStatus
from tests import factories as f

T0 = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
ROW_KEYS = {
    "id",
    "number",
    "status",
    "customer_email",
    "customer_name",
    "total_cents",
    "currency",
    "created_at",
    "line_count",
}


def _ids(resp) -> list[int]:
    assert resp.status_code == 200, resp.text
    return [row["id"] for row in resp.json()["items"]]


def _order(db: Session, created_at: datetime = T0, **kw):
    return f.make_order(db, created_at=created_at, **kw)


def test_list_rows_are_compact_and_newest_first(as_analyst, db_session):
    p = f.make_product(db_session)
    old = _order(db_session, T0 - timedelta(days=1), customer_comment="secret note")
    new = _order(db_session, T0, items=[(p, 1), (f.make_product(db_session), 3)])
    resp = as_analyst.get("/api/v1/orders")
    assert _ids(resp) == [new.id, old.id]
    body = resp.json()
    assert body["next_cursor"] is None
    for row in body["items"]:
        assert set(row) == ROW_KEYS
        assert "secret note" not in json.dumps(row)
    first = body["items"][0]
    assert first["line_count"] == 2  # number of lines
    assert first["number"] == new.number and first["currency"] == "EUR"
    assert first["total_cents"] == new.total_cents
    assert first["status"] == "pending"
    assert datetime.fromisoformat(first["created_at"]) == T0


def test_filter_by_email_is_exact_and_case_insensitive_input(as_analyst, db_session):
    a = _order(db_session, customer_email="jane@example.com")
    _order(db_session, customer_email="jane@example.org")
    _order(db_session, customer_email="xjane@example.com")
    assert _ids(as_analyst.get("/api/v1/orders", params={"email": " Jane@Example.COM"})) == [a.id]


def test_filter_by_number(as_analyst, db_session):
    a = _order(db_session)
    _order(db_session)
    assert _ids(as_analyst.get("/api/v1/orders", params={"number": a.number})) == [a.id]
    assert _ids(as_analyst.get("/api/v1/orders", params={"number": a.number.lower()})) == [a.id]
    assert _ids(as_analyst.get("/api/v1/orders", params={"number": a.number[:-1]})) == []


def test_filter_by_status(as_analyst, db_session):
    pending = _order(db_session)
    paid = _order(db_session, status=OrderStatus.PAID)
    assert _ids(as_analyst.get("/api/v1/orders", params={"status": "paid"})) == [paid.id]
    assert _ids(as_analyst.get("/api/v1/orders", params={"status": "pending"})) == [pending.id]


def test_invalid_status_is_422(as_analyst):
    resp = as_analyst.get("/api/v1/orders", params={"status": "shipped"})
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "validation_error"


def test_date_bounds_are_inclusive_whole_utc_days(as_analyst, db_session):
    day = datetime(2026, 3, 1, tzinfo=UTC)
    before = _order(db_session, day - timedelta(microseconds=1))
    start = _order(db_session, day)
    end = _order(db_session, day + timedelta(days=1) - timedelta(microseconds=1))
    after = _order(db_session, day + timedelta(days=1))
    one_day = {"date_from": "2026-03-01", "date_to": "2026-03-01"}
    assert _ids(as_analyst.get("/api/v1/orders", params=one_day)) == [end.id, start.id]
    assert _ids(as_analyst.get("/api/v1/orders", params={"date_from": "2026-03-02"})) == [after.id]
    assert _ids(as_analyst.get("/api/v1/orders", params={"date_to": "2026-02-28"})) == [before.id]


def test_date_from_after_date_to_is_422(as_analyst):
    resp = as_analyst.get(
        "/api/v1/orders", params={"date_from": "2026-03-02", "date_to": "2026-03-01"}
    )
    assert resp.status_code == 422
    err = resp.json()["error"]
    assert err["code"] == "invalid_date_range"
    assert err["details"] == {"date_from": "2026-03-02", "date_to": "2026-03-01"}


@pytest.mark.parametrize("bad", ["2026-13-01", "yesterday", "2026-03-01T10:00:00"])
def test_invalid_date_is_422(as_analyst, bad):
    assert as_analyst.get("/api/v1/orders", params={"date_from": bad}).status_code == 422


def test_combined_filters(as_analyst, db_session):
    hit = _order(db_session, customer_email="a@example.com", status=OrderStatus.PAID)
    _order(db_session, customer_email="a@example.com")  # wrong status
    _order(db_session, customer_email="b@example.com", status=OrderStatus.PAID)  # wrong email
    _order(
        db_session, T0 - timedelta(days=5), customer_email="a@example.com", status=OrderStatus.PAID
    )  # wrong date
    params = {
        "email": "a@example.com",
        "status": "paid",
        "date_from": "2026-03-01",
        "date_to": "2026-03-01",
    }
    assert _ids(as_analyst.get("/api/v1/orders", params=params)) == [hit.id]
    params["number"] = hit.number
    assert _ids(as_analyst.get("/api/v1/orders", params=params)) == [hit.id]


# --- pagination -----------------------------------------------------------------------------


def _walk(client, params, limit):
    seen, cursor, pages = [], None, 0
    while True:
        q = dict(params, limit=limit)
        if cursor:
            q["cursor"] = cursor
        resp = client.get("/api/v1/orders", params=q)
        page = _ids(resp)
        assert len(page) <= limit
        seen.extend(page)
        pages += 1
        cursor = resp.json()["next_cursor"]
        if cursor is None:
            return seen, pages
        assert page, "non-final page must not be empty"


def test_pagination_walks_all_rows_with_shared_created_at(as_analyst, db_session):
    same = [_order(db_session, T0) for _ in range(17)]
    other = [_order(db_session, T0 - timedelta(seconds=i + 1)) for i in range(6)]
    expected = [o.id for o in sorted(same, key=lambda o: -o.id)] + [o.id for o in other]
    seen, pages = _walk(as_analyst, {}, limit=5)
    assert seen == expected
    assert len(set(seen)) == len(seen) == 23
    assert pages == 5


def test_pagination_exact_multiple_has_no_empty_last_page(as_analyst, db_session):
    for _ in range(6):
        _order(db_session)
    seen, pages = _walk(as_analyst, {}, limit=3)
    assert len(seen) == 6 and pages == 2


def test_pagination_keeps_filters(as_analyst, db_session):
    want = [_order(db_session, status=OrderStatus.PAID) for _ in range(5)]
    for _ in range(5):
        _order(db_session)
    seen, _ = _walk(as_analyst, {"status": "paid"}, limit=2)
    assert sorted(seen) == sorted(o.id for o in want)


def test_limit_default_and_cap(as_analyst, db_session):
    for _ in range(21):
        _order(db_session)
    resp = as_analyst.get("/api/v1/orders")
    assert len(_ids(resp)) == 20 and resp.json()["next_cursor"]
    assert len(_ids(as_analyst.get("/api/v1/orders", params={"limit": 100}))) == 21
    for bad in (0, 101, -1):
        resp = as_analyst.get("/api/v1/orders", params={"limit": bad})
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "validation_error"


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


@pytest.mark.parametrize(
    "cursor",
    [
        "!!!",
        "not-base64-$",
        _b64(b"not json"),
        _b64(b"[1, 2]"),
        _b64(json.dumps({"created_at": "2026-03-01T12:00:00+00:00"}).encode()),
        _b64(json.dumps({"created_at": "2026-03-01T12:00:00+00:00", "id": "7"}).encode()),
        _b64(json.dumps({"created_at": "2026-03-01T12:00:00", "id": 7}).encode()),  # naive
        _b64(json.dumps({"created_at": "yesterday", "id": 7}).encode()),
        _b64(json.dumps({"created_at": "2026-03-01T12:00:00+00:00", "id": 2**63}).encode()),
        _b64(json.dumps({"created_at": "2026-03-01T12:00:00+00:00", "id": True}).encode()),
        _b64(json.dumps({"created_at": "2026-03-01T12:00:00+00:00", "id": 7, "x": 1}).encode()),
        "x" * 600,
    ],
)
def test_invalid_cursor_is_400(as_analyst, cursor):
    resp = as_analyst.get("/api/v1/orders", params={"cursor": cursor})
    assert resp.status_code == 400, resp.text
    err = resp.json()["error"]
    assert err["code"] == "invalid_cursor"
    assert err["hint"]


def test_tampered_cursor_is_400(as_analyst, db_session):
    for _ in range(3):
        _order(db_session)
    cursor = as_analyst.get("/api/v1/orders", params={"limit": 1}).json()["next_cursor"]
    assert cursor
    assert as_analyst.get("/api/v1/orders", params={"cursor": cursor}).status_code == 200
    assert cursor[0] != "A"
    for tampered in (cursor[:-3], cursor[2:], "A" + cursor[1:]):
        resp = as_analyst.get("/api/v1/orders", params={"cursor": tampered})
        assert resp.status_code == 400, tampered
        assert resp.json()["error"]["code"] == "invalid_cursor"


def test_cursor_is_opaque_urlsafe(as_analyst, db_session):
    for _ in range(2):
        _order(db_session)
    cursor = as_analyst.get("/api/v1/orders", params={"limit": 1}).json()["next_cursor"]
    assert all(c.isalnum() or c in "-_" for c in cursor)


# --- query count ----------------------------------------------------------------------------


class _Counter:
    def __init__(self):
        self.n = 0

    def __call__(self, *args, **kwargs):
        self.n += 1


def _count_queries(engine: Engine, fn) -> int:
    counter = _Counter()
    event.listen(engine, "before_cursor_execute", counter)
    try:
        fn()
    finally:
        event.remove(engine, "before_cursor_execute", counter)
    return counter.n


def test_query_count_does_not_grow_with_page_size(as_analyst, db_session, engine):
    ps = [f.make_product(db_session) for _ in range(3)]
    for _ in range(25):
        _order(db_session, items=[(p, 1) for p in ps])
    as_analyst.get("/api/v1/orders")  # warm-up: last_used_at write happens once
    small = _count_queries(engine, lambda: _ids(as_analyst.get("/api/v1/orders?limit=2")))
    large = _count_queries(engine, lambda: _ids(as_analyst.get("/api/v1/orders?limit=25")))
    assert small == large
    assert large <= 4  # auth lookup + last_used check + the list query


# --- roles ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 200), ("anonymous", 401)],
)
def test_search_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get("/api/v1/orders").status_code == status
