"""GET /policies/refunds: the refund policy as a document, matching the enforced rules."""

import pytest

from app.services.refunds import SUPPORT_REFUND_LIMIT_CENTS


def test_refund_policy(as_analyst):
    resp = as_analyst.get("/api/v1/policies/refunds")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["name"] == "refunds"
    assert body["version"] and body["updated"]
    assert body["content_type"] == "text/markdown"
    text = body["content"]
    assert text.startswith("# ")
    assert "---" not in text.splitlines()[0]  # front matter stripped
    # The document states the rules the API enforces.
    assert f"{SUPPORT_REFUND_LIMIT_CENTS // 100:.2f} EUR" in text
    for phrase in ("shipping", "Idempotency-Key", "dry run", "manager"):
        assert phrase.lower() in text.lower(), phrase


@pytest.mark.parametrize(
    ("who", "status"),
    [("manager", 200), ("support", 200), ("analyst", 200), ("anonymous", 401)],
)
def test_policy_role_matrix(request, who, status):
    c = request.getfixturevalue("client" if who == "anonymous" else f"as_{who}")
    assert c.get("/api/v1/policies/refunds").status_code == status


def test_unknown_policy_404(as_analyst):
    resp = as_analyst.get("/api/v1/policies/nope")
    assert resp.status_code == 404


def test_unknown_policy_does_not_echo_input(as_analyst):
    resp = as_analyst.get("/api/v1/policies/evil%00name")
    assert resp.status_code == 404
    assert "evil" not in resp.text
    assert resp.json()["error"]["details"] == {"available": ["refunds"]}
