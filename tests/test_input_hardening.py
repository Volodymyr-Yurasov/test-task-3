"""User input that PostgreSQL cannot store or compute must be a 422, never a 500."""

from datetime import date

import pytest
from sqlalchemy import func, select

from app.models import Order
from tests import factories as f


@pytest.fixture
def product(db_session):
    return f.make_product(db_session)


def _body(product, **overrides):
    body = {
        "customer_email": "jane@example.com",
        "customer_name": "Jane",
        "items": [{"product_id": product.id, "quantity": 1}],
    }
    body.update(overrides)
    return body


def _assert_validation_error(resp, field):
    assert resp.status_code == 422, resp.text
    err = resp.json()["error"]
    assert err["code"] == "validation_error"
    assert field in [e["field"] for e in err["details"]["errors"]]


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("customer_email", "ja\x00ne@example.com"),
        ("customer_name", "Ja\x00ne"),
        ("customer_comment", "hello\x00world"),
        ("promo_code", "SAVE\x0010"),
    ],
)
def test_nul_in_order_body_is_422(as_support, db_session, product, field, value):
    resp = as_support.post("/api/v1/orders", json=_body(product, **{field: value}))
    _assert_validation_error(resp, f"body.{field}")
    assert "NUL" in resp.json()["error"]["details"]["errors"][0]["problem"]
    assert db_session.scalar(select(func.count()).select_from(Order)) == 0


@pytest.mark.parametrize("param", ["email", "number"])
def test_nul_in_search_params_is_422(as_analyst, param):
    resp = as_analyst.get("/api/v1/orders", params={param: "a\x00b"})
    _assert_validation_error(resp, f"query.{param}")


@pytest.mark.parametrize("param", ["date_from", "date_to"])
@pytest.mark.parametrize("value", [date.max, date.min, date(1999, 12, 31), date(2101, 1, 1)])
def test_out_of_range_dates_are_422(as_analyst, param, value):
    resp = as_analyst.get("/api/v1/orders", params={param: value.isoformat()})
    _assert_validation_error(resp, f"query.{param}")


@pytest.mark.parametrize("value", [date(2000, 1, 1), date(2100, 12, 31)])
def test_date_bounds_themselves_are_accepted(as_analyst, value):
    params = {"date_from": value.isoformat(), "date_to": value.isoformat()}
    assert as_analyst.get("/api/v1/orders", params=params).status_code == 200


@pytest.mark.parametrize(
    ("field", "escaped"),
    [
        ("customer_email", "ja\\ud800ne@example.com"),
        ("customer_name", "A\\ud800B"),
        ("customer_comment", "\\udfff"),
        ("promo_code", "SAVE\\udc0010"),
    ],
)
def test_lone_surrogate_in_order_body_is_422(as_support, db_session, product, field, escaped):
    import json

    body = _body(product)
    body.pop(field, None)
    raw = json.dumps(body)[:-1] + f', "{field}": "{escaped}"}}'  # raw JSON escape, not a str
    resp = as_support.post(
        "/api/v1/orders", content=raw, headers={"Content-Type": "application/json"}
    )
    _assert_validation_error(resp, f"body.{field}")
    assert "surrogate" in resp.json()["error"]["details"]["errors"][0]["problem"]
    assert db_session.scalar(select(func.count()).select_from(Order)) == 0
