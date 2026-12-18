import pytest

from app.models.enums import UserRole

M, S, A = (r.value for r in UserRole if r in (UserRole.MANAGER, UserRole.SUPPORT, UserRole.ANALYST))

MATRIX = [
    ("/_probe/manager", {"manager": 200, "support": 403, "analyst": 403}),
    ("/_probe/manager-support", {"manager": 200, "support": 200, "analyst": 403}),
]


@pytest.mark.parametrize("role", ["manager", "support", "analyst"])
@pytest.mark.parametrize("path,expected", MATRIX)
def test_role_matrix(request, probe_app, role, path, expected):
    c = request.getfixturevalue(f"as_{role}")
    assert c.get(path).status_code == expected[role]


def test_forbidden_body(probe_app, as_support):
    resp = as_support.get("/_probe/manager")
    assert resp.status_code == 403
    err = resp.json()["error"]
    assert err["code"] == "forbidden"
    assert "manager" in err["message"] and "support" in err["message"]
    assert err["hint"] == "This action requires role manager."
    assert set(resp.json()) == {"error"}


def test_forbidden_multi_role_hint(probe_app, as_analyst):
    err = as_analyst.get("/_probe/manager-support").json()["error"]
    assert "manager" in err["hint"] and "support" in err["hint"]


def test_anonymous_gets_401_not_403(probe_client):
    assert probe_client.get("/_probe/manager").status_code == 401
