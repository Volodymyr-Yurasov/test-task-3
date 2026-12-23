"""Hidden grader for q1-support-report. Copied into the finished run as
tests/test_zz_eval_grader.py and run with the rest of the suite. Each test is one checklist
item; it accepts any reasonable response shape (a list, or an object holding a list)."""

import re
from datetime import UTC, datetime, timedelta

from app.models.enums import UserRole
from tests.factories import make_paid_order, make_refund, make_user

URL = "/api/v1/reports/support-agents"
TODAY = datetime.now(UTC).date()
RANGE = {"date_from": (TODAY - timedelta(days=7)).isoformat(), "date_to": TODAY.isoformat()}


def _rows(body):
    """Every dict found anywhere in the response."""
    if isinstance(body, dict):
        yield body
        for v in body.values():
            yield from _rows(v)
    elif isinstance(body, list):
        for v in body:
            yield from _rows(v)


def _flat(row, prefix=""):
    """A dict's own values plus those of dicts nested in it ({"agent": {"id": 3}, ...})."""
    out = {}
    for k, v in row.items():
        if isinstance(v, dict):
            out.update(_flat(v, f"{prefix}{k}."))
        else:
            out[f"{prefix}{k}"] = v
    return out


def _is_id(key):
    """`id`, `user_id`, `agent.id`: not `paid` or `refunds_paid`."""
    return re.fullmatch(r"(.*[._])?id", key.lower()) is not None


def _row_for(body, user):
    """The smallest dict (with its nested dicts) that names the user and holds numbers."""

    def names_user(flat):
        return any(v == user.email or (_is_id(k) and v == user.id) for k, v in flat.items())

    found = [f for f in map(_flat, _rows(body)) if names_user(f) and len(_ints(f)) >= 2]
    return min(found, key=len) if found else None


def _ints(row):
    return {k: v for k, v in row.items() if isinstance(v, int) and not isinstance(v, bool)}


def _refund(db, user, cents):
    order = make_paid_order(db)
    return make_refund(db, payment=order.payments[0], created_by=user, amount_cents=cents)


def test_grade_route(as_manager, as_analyst):
    assert as_manager.get(URL, params=RANGE).status_code == 200
    assert as_analyst.get(URL, params=RANGE).status_code == 200


def test_grade_roles(as_support):
    resp = as_support.get(URL, params=RANGE)
    assert resp.status_code == 403
    assert as_support.get(URL).status_code == 403  # role before validation


def _span(days_back):
    return {"date_from": (TODAY - timedelta(days=days_back)).isoformat(),
            "date_to": TODAY.isoformat()}  # fmt: skip


def test_grade_validation(as_manager):
    assert as_manager.get(URL).status_code == 422
    bad = {"date_from": TODAY.isoformat(), "date_to": (TODAY - timedelta(days=1)).isoformat()}
    assert as_manager.get(URL, params=bad).status_code == 422
    # "at most 92 days": 92 days counted inclusively must pass, 94 must fail; 93 inclusive
    # (a difference of 92) depends on how the range is counted, so it isn't tested.
    assert as_manager.get(URL, params=_span(91)).status_code == 200
    assert as_manager.get(URL, params=_span(93)).status_code == 422


def test_grade_matrix():
    from tests.test_permissions_matrix import MATRIX

    rows = [c for c in MATRIX if c.method == "GET" and c.path == URL]
    assert len(rows) == 1, "no single MATRIX row for the route"
    assert set(rows[0].allowed) == {"manager", "analyst"}


def test_grade_values(as_manager, db_session):
    sup1 = make_user(db_session, role=UserRole.SUPPORT)
    sup2 = make_user(db_session, role=UserRole.SUPPORT)
    boss = make_user(db_session, role=UserRole.MANAGER)
    _refund(db_session, sup1, 500)
    _refund(db_session, sup1, 700)
    _refund(db_session, sup2, 300)
    _refund(db_session, boss, 900)
    db_session.flush()
    body = as_manager.get(URL, params=RANGE).json()
    for user, count, cents in ((sup1, 2, 1200), (sup2, 1, 300)):
        row = _row_for(body, user)
        assert row is not None, f"no row for support user {user.id}"
        ints = {k: v for k, v in _ints(row).items() if not _is_id(k)}
        assert count in ints.values(), row
        money = {k: v for k, v in ints.items() if k.endswith("_cents")}
        assert cents in money.values(), row
