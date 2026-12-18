ERROR_KEYS = {"code", "message", "hint", "details"}


def assert_shape(resp, status, code):
    assert resp.status_code == status
    body = resp.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == ERROR_KEYS
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    assert body["error"]["hint"] is None or isinstance(body["error"]["hint"], str)
    assert body["error"]["details"] is None or isinstance(body["error"]["details"], dict)
    assert resp.headers["x-request-id"]
    return body["error"]


def test_404(client):
    assert_shape(client.get("/no/such/route"), 404, "not_found")


def test_405(client):
    assert_shape(client.post("/health"), 405, "method_not_allowed")


def test_401_shape(client):
    assert_shape(client.get("/api/v1/me"), 401, "unauthorized")


def test_403_shape(probe_app, as_support):
    assert_shape(as_support.get("/_probe/manager"), 403, "forbidden")


def test_422_shape(probe_app, as_manager):
    resp = as_manager.post("/_probe/validate?limit=abc", json={"qty": "SECRET123"})
    err = assert_shape(resp, 422, "validation_error")
    fields = {e["field"] for e in err["details"]["errors"]}
    assert {"body.qty", "query.limit"} <= fields
    for e in err["details"]["errors"]:
        assert set(e) == {"field", "problem"} and e["problem"]
    assert "input" not in resp.text
    assert "SECRET123" not in resp.text


def test_500_generic(probe_app, probe_client, caplog):
    with caplog.at_level("ERROR"):
        resp = probe_client.get("/_probe/boom", headers={"X-Request-ID": "rid-500"})
    err = assert_shape(resp, 500, "internal_error")
    assert err["details"] == {"request_id": "rid-500"}
    assert resp.headers["x-request-id"] == "rid-500"
    low = resp.text.lower()
    assert "secret internal detail" not in low
    assert "traceback" not in low and "runtimeerror" not in low
    assert "secret internal detail xyz" in caplog.text  # logged server-side
