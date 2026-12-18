import pytest

from tests import factories as f


def test_lists_active_products_only(as_analyst, db_session):
    a = f.make_product(db_session, sku="A-1", name="Alpha", unit_price_cents=1999, stock=5)
    b = f.make_product(db_session, sku="B-1", name="Beta", unit_price_cents=0, stock=0)
    f.make_product(db_session, sku="C-1", is_active=False)
    resp = as_analyst.get("/api/v1/products")
    assert resp.status_code == 200
    assert resp.json() == {
        "items": [
            {
                "id": a.id,
                "sku": "A-1",
                "name": "Alpha",
                "unit_price_cents": 1999,
                "stock": 5,
                "available": 5,
            },
            {
                "id": b.id,
                "sku": "B-1",
                "name": "Beta",
                "unit_price_cents": 0,
                "stock": 0,
                "available": 0,
            },
        ],
        "next_cursor": None,
    }


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 200), ("anonymous", 401)],
)
def test_products_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get("/api/v1/products").status_code == status


# --- pagination -----------------------------------------------------------------------------


def _page(client, **params):
    resp = client.get("/api/v1/products", params=params)
    assert resp.status_code == 200, resp.text
    return [p["id"] for p in resp.json()["items"]], resp.json()["next_cursor"]


def test_first_page_shape_has_next_cursor_null_when_done(as_analyst, db_session):
    f.make_product(db_session)
    ids, cursor = _page(as_analyst)
    assert len(ids) == 1 and cursor is None


def test_products_pagination_walks_all_active_rows(as_analyst, db_session):
    active = []
    for i in range(11):
        p = f.make_product(db_session, is_active=i % 4 != 3)  # some inactive in between
        if p.is_active:
            active.append(p.id)
    seen, cursor, pages = [], None, 0
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        ids, cursor = _page(as_analyst, **params)
        assert 1 <= len(ids) <= 3
        seen += ids
        pages += 1
        if cursor is None:
            break
    assert seen == active  # by id, no duplicates, no gaps
    assert pages == 3  # 8 active rows / 3 per page


def test_products_limit_default_and_bounds(as_analyst, db_session):
    for _ in range(21):
        f.make_product(db_session)
    ids, cursor = _page(as_analyst)
    assert len(ids) == 20 and cursor
    assert len(_page(as_analyst, limit=100)[0]) == 21
    for bad in (0, 101):
        resp = as_analyst.get("/api/v1/products", params={"limit": bad})
        assert resp.status_code == 422
        assert resp.json()["error"]["code"] == "validation_error"


def test_products_invalid_and_tampered_cursor_is_400(as_analyst, db_session):
    for _ in range(3):
        f.make_product(db_session)
    _, cursor = _page(as_analyst, limit=1)
    assert cursor and cursor[0] != "A"
    orders_style = "eyJjcmVhdGVkX2F0IjoiMjAyNi0wMy0wMVQxMjowMDowMCswMDowMCIsImlkIjo3fQ"
    for bad in ("!!!", cursor[:-3], "A" + cursor[1:], orders_style, "x" * 600):
        resp = as_analyst.get("/api/v1/products", params={"cursor": bad})
        assert resp.status_code == 400, bad
        assert resp.json()["error"]["code"] == "invalid_cursor"
