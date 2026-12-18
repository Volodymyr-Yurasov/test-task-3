def test_openapi_schema_served(client):
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    schema = resp.json()
    assert "/health" in schema["paths"]


def test_docs_served(client):
    assert client.get("/docs").status_code == 200
