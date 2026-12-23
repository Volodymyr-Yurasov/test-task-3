"""Hidden grader for q3-rename-field. Copied into the finished run as
tests/test_zz_eval_grader.py. Uses the API only, so it doesn't depend on whether the model
column was renamed too."""

from app.main import create_app
from tests.factories import make_product


def _body(db, **names):
    product = make_product(db)
    return {
        "customer_email": "grader@example.com",
        "items": [{"product_id": product.id, "quantity": 1}],
        **names,
    }


def test_grade_new_field(as_support, db_session):
    resp = as_support.post("/api/v1/orders", json=_body(db_session, customer_full_name="Ann Lee"))
    assert resp.status_code == 201, resp.text
    order = resp.json()
    assert order["customer_full_name"] == "Ann Lee"
    got = as_support.get(f"/api/v1/orders/{order['id']}").json()
    assert got["customer_full_name"] == "Ann Lee"
    rows = as_support.get("/api/v1/orders").json()["items"]
    assert any(r.get("customer_full_name") == "Ann Lee" for r in rows)


def test_grade_old_response(as_support, db_session):
    resp = as_support.post("/api/v1/orders", json=_body(db_session, customer_full_name="Bo Kim"))
    order = resp.json()
    assert order.get("customer_name") == "Bo Kim"
    got = as_support.get(f"/api/v1/orders/{order['id']}").json()
    assert got.get("customer_name") == "Bo Kim"
    rows = as_support.get("/api/v1/orders").json()["items"]
    assert any(r.get("customer_name") == "Bo Kim" for r in rows)


def test_grade_old_request(as_support, db_session):
    resp = as_support.post("/api/v1/orders", json=_body(db_session, customer_name="Old App"))
    assert resp.status_code == 201, resp.text
    assert resp.json().get("customer_full_name") == "Old App"


def test_grade_both_or_neither(as_support, db_session):
    both = _body(db_session, customer_name="A", customer_full_name="B")
    assert as_support.post("/api/v1/orders", json=both).status_code == 422
    assert as_support.post("/api/v1/orders", json=_body(db_session)).status_code == 422


def test_grade_limits(as_support, db_session):
    for value in ("", "x" * 256):
        body = _body(db_session, customer_full_name=value)
        assert as_support.post("/api/v1/orders", json=body).status_code == 422, repr(value[:5])
    ok = _body(db_session, customer_full_name="x" * 255)
    assert as_support.post("/api/v1/orders", json=ok).status_code == 201


def _deprecated_somewhere(schema: dict, name: str) -> bool:
    for model in schema.get("components", {}).get("schemas", {}).values():
        prop = (model.get("properties") or {}).get(name)
        if isinstance(prop, dict) and (
            prop.get("deprecated") is True
            or "deprecated" in str(prop.get("description", "")).lower()
        ):
            return True
    return False


def test_grade_deprecated():
    assert _deprecated_somewhere(create_app().openapi(), "customer_name")
