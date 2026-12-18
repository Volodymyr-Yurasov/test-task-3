from starlette.testclient import TestClient

from app.auth import current_user
from app.main import api_v1, create_app
from tests.routes import effective_routes


def _calls(dependant):
    yield dependant.call
    for sub in dependant.dependencies:
        yield from _calls(sub)


_effective_routes = effective_routes


def test_every_v1_route_requires_current_user():
    app = create_app()
    v1 = [r for r in _effective_routes(app) if r.path.startswith("/api/v1")]
    assert v1, "no /api/v1 routes found"
    missing = [r.path for r in v1 if current_user not in set(_calls(r.dependant))]
    assert missing == []


def test_route_without_explicit_deps_is_401_anonymously():
    @api_v1.get("/_bare")
    def bare():
        return {"open": True}

    try:
        with TestClient(create_app()) as c:
            assert c.get("/api/v1/_bare").status_code == 401
    finally:
        api_v1.routes[:] = [r for r in api_v1.routes if getattr(r, "path", "") != "/_bare"]


def test_health_stays_public(client):
    assert client.get("/health").status_code == 200


def _v1_operations(app):
    for path, item in app.openapi()["paths"].items():
        if path.startswith("/api/v1"):
            for method in item:
                if method in {"get", "post", "put", "patch", "delete"}:
                    yield method, path


def _anonymous_statuses(app):
    import re

    out = {}
    with TestClient(app) as c:
        for method, path in _v1_operations(app):
            url = re.sub(r"\{[^}]+\}", "1", path)
            out[(method, path)] = c.request(method, url, json={}).status_code
    return out


def test_every_v1_operation_is_401_anonymously():
    statuses = _anonymous_statuses(create_app())
    assert statuses, "no /api/v1 operations in openapi"
    assert {k: v for k, v in statuses.items() if v != 401} == {}


def test_behaviour_check_catches_unauthenticated_route():
    app = create_app()

    @app.get("/api/v1/_leak")
    def leak():
        return {}

    assert _anonymous_statuses(app)[("get", "/api/v1/_leak")] == 200
