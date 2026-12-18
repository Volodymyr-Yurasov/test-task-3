"""GET /reports/sales (analyst, manager)."""

from datetime import UTC, datetime

import pytest

from app.models.enums import OrderStatus, PromoKind
from tests import factories as f

DAY1 = datetime(2026, 3, 1, 10, 0, tzinfo=UTC)
DAY2 = datetime(2026, 3, 2, 23, 59, tzinfo=UTC)
OUTSIDE = datetime(2026, 3, 5, 0, 0, tzinfo=UTC)


def report(client, date_from="2026-03-01", date_to="2026-03-02"):
    return client.get("/api/v1/reports/sales", params={"date_from": date_from, "date_to": date_to})


def paid_at(db, order, when):
    order.paid_at = when
    db.flush()
    return order


@pytest.fixture
def sales(db_session):
    """Two paid orders in the period (one with a promo), one outside, one pending; a refund
    inside the period on an order paid before it."""
    chair = f.make_product(db_session, sku="CHAIR", name="Chair", unit_price_cents=2000)
    lamp = f.make_product(db_session, sku="LAMP", name="Lamp", unit_price_cents=1000)
    promo = f.make_promo_code(db_session, code="TENOFF", kind=PromoKind.FIXED, amount_cents=1000)
    a = paid_at(db_session, f.make_paid_order(db_session, items=[(chair, 2)]), DAY1)
    b = paid_at(
        db_session,
        f.make_paid_order(db_session, items=[(lamp, 3), (chair, 1)], promo_code=promo),
        DAY2,
    )
    early = paid_at(db_session, f.make_paid_order(db_session, items=[(lamp, 1)]), OUTSIDE)
    f.make_order(db_session, items=[(chair, 5)], status=OrderStatus.PENDING)
    refund = f.make_refund(db_session, payment=early.payments[0], amount_cents=500)
    refund.created_at = DAY2
    late_refund = f.make_refund(db_session, payment=a.payments[0], amount_cents=300)
    late_refund.created_at = OUTSIDE
    db_session.flush()
    return a, b


def test_sales_report_totals(as_analyst, sales):
    a, b = sales
    resp = report(as_analyst)
    assert resp.status_code == 200, resp.text
    r = resp.json()
    assert r["period"] == {"date_from": "2026-03-01", "date_to": "2026-03-02"}
    assert r["currency"] == "EUR"
    assert r["orders_paid"] == 2
    assert r["gross_cents"] == a.total_cents + b.total_cents
    assert r["discount_cents"] == 1000
    assert r["shipping_cents"] == a.shipping_cents + b.shipping_cents
    assert r["tax_cents"] == a.tax_cents + b.tax_cents
    assert (r["refunds_count"], r["refunds_cents"]) == (1, 500)  # by refund date
    assert r["net_cents"] == r["gross_cents"] - 500
    gross = a.total_cents + b.total_cents
    assert r["average_order_cents"] == (gross + 1) // 2  # half-up


def test_sales_report_breakdowns(as_manager, sales):
    a, b = sales
    r = report(as_manager).json()
    assert r["by_day"] == [
        {"date": "2026-03-01", "orders_paid": 1, "gross_cents": a.total_cents, "refunds_cents": 0},
        {
            "date": "2026-03-02",
            "orders_paid": 1,
            "gross_cents": b.total_cents,
            "refunds_cents": 500,
        },
    ]
    assert [(p["sku"], p["units"]) for p in r["top_products"]] == [("CHAIR", 3), ("LAMP", 3)]
    chair = r["top_products"][0]
    assert chair["line_total_cents"] == 6000 and chair["name"] == "Chair"
    assert r["promo_usage"] == [{"code": "TENOFF", "orders": 1, "discount_cents": 1000}]


def test_empty_period(as_analyst, sales):
    r = report(as_analyst, "2027-01-01", "2027-01-31").json()
    assert (r["orders_paid"], r["gross_cents"], r["net_cents"], r["average_order_cents"]) == (
        0,
        0,
        0,
        0,
    )
    assert r["by_day"] == [] and r["top_products"] == [] and r["promo_usage"] == []


@pytest.mark.parametrize(
    ("params", "code"),
    [
        ({"date_from": "2026-03-01"}, "validation_error"),
        ({"date_to": "2026-03-01"}, "validation_error"),
        ({"date_from": "2026-03-02", "date_to": "2026-03-01"}, "invalid_date_range"),
        ({"date_from": "2025-01-01", "date_to": "2026-01-02"}, "invalid_date_range"),  # > 366 d
        ({"date_from": "1999-12-31", "date_to": "2000-01-01"}, "validation_error"),
        ({"date_from": "2026-03-01", "date_to": "9999-12-31"}, "validation_error"),
    ],
)
def test_bad_ranges(as_analyst, params, code):
    resp = as_analyst.get("/api/v1/reports/sales", params=params)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == code


def test_366_days_is_allowed(as_analyst):
    assert report(as_analyst, "2024-01-01", "2024-12-31").status_code == 200  # leap year


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 403), ("analyst", 200), ("anonymous", 401)],
)
def test_report_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert report(c).status_code == status


def test_top_products_group_by_product_even_if_renamed(as_analyst, db_session):
    chair = f.make_product(db_session, sku="CHAIR", name="Chair", unit_price_cents=2000)
    a = paid_at(db_session, f.make_paid_order(db_session, items=[(chair, 1)]), DAY1)
    b = paid_at(db_session, f.make_paid_order(db_session, items=[(chair, 2)]), DAY1)
    b.items[0].name = "Chair (renamed)"  # snapshot differs between orders
    db_session.flush()
    top = report(as_analyst).json()["top_products"]
    assert [(p["product_id"], p["units"]) for p in top] == [(chair.id, 3)]
    assert a.id != b.id


def test_paid_at_uses_the_db_clock(as_support, db_session):
    from sqlalchemy import func, select

    order = f.make_order(db_session)
    as_support.post(f"/api/v1/orders/{order.id}/pay")
    db_session.expire_all()
    db_now = db_session.scalar(select(func.now()))  # transaction start in the test session
    db_session.refresh(order)
    assert order.paid_at == db_now
