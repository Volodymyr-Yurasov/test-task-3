"""Tests for check_endpoints.py. Run: pytest .claude/skills/deskapi-new-endpoint/scripts"""

import json
import textwrap
from pathlib import Path

import check_endpoints as ce
import pytest

REPO = Path(__file__).resolve().parents[4]

MAIN = """\
from fastapi import APIRouter
from app.api.v1 import notes, orders

api_v1 = APIRouter()
api_v1.include_router(orders.router)
api_v1.include_router(notes.router)
"""

ORDERS = '''\
from typing import Annotated
from fastapi import APIRouter, Depends, Path
from app.auth import CurrentUser, RequestContext, get_request_context, require_role
from app.models.enums import UserRole

router = APIRouter(tags=["orders"])
OrderId = Annotated[int, Path(ge=1)]
SupportOrManager = Depends(require_role(UserRole.SUPPORT, UserRole.MANAGER))
Ctx = Annotated[RequestContext, Depends(get_request_context)]


@router.get("/orders/{order_id}", response_model=dict)
def get_order(order_id: OrderId, _user: CurrentUser):
    """Any role."""


@router.post("/orders", response_model=dict, status_code=201, dependencies=[SupportOrManager])
def create_order(ctx: Ctx):
    """Support, manager."""
'''

MATRIX = """\
ALL = frozenset({"manager", "support", "analyst"})
STAFF = frozenset({"manager", "support"})
MANAGER = frozenset({"manager"})

MATRIX = [
    Call("GET", "/api/v1/orders/{order_id}", ALL, 200, _order()),
    Call("POST", "/api/v1/orders", STAFF, 201, _new_order),
    Call("POST", "/api/v1/notes", MANAGER, 201, _note),
]
"""


def make_repo(tmp_path: Path, notes: str, matrix: str = MATRIX, main: str = MAIN) -> Path:
    files = {
        "app/main.py": main,
        "app/api/v1/__init__.py": "",
        "app/api/v1/orders.py": ORDERS,
        "app/api/v1/notes.py": textwrap.dedent(notes),
        "tests/test_permissions_matrix.py": matrix,
    }
    for rel, body in files.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return tmp_path


GOOD_NOTES = '''\
from typing import Annotated
from fastapi import APIRouter, Depends
from app.api.v1.orders import Ctx
from app.auth import require_role
from app.models.enums import UserRole

router = APIRouter(tags=["notes"])


@router.post(
    "/notes",
    response_model=dict,
    status_code=201,
    dependencies=[Depends(require_role(UserRole.MANAGER))],
)
def create_note(ctx: Ctx):
    """Manager only."""
'''


def run(tmp_path, notes=GOOD_NOTES, **kw) -> list[tuple[str, str]]:
    root = make_repo(tmp_path, notes, **kw)
    return [(f.code, f.route) for f in ce.check_repo(root) if f.level != ce.IGNORED]


def test_good_repo_is_clean(tmp_path):
    assert run(tmp_path) == []


def test_route_missing_from_matrix(tmp_path):
    matrix = MATRIX.replace('    Call("POST", "/api/v1/notes", MANAGER, 201, _note),\n', "")
    assert ("R101", "POST /api/v1/notes") in run(tmp_path, matrix=matrix)


def test_matrix_roles_differ_from_router(tmp_path):
    matrix = MATRIX.replace('"/api/v1/notes", MANAGER', '"/api/v1/notes", STAFF')
    assert run(tmp_path, matrix=matrix) == [("R102", "POST /api/v1/notes")]


def test_matrix_row_without_route(tmp_path):
    matrix = MATRIX.replace("]\n", '    Call("GET", "/api/v1/gone", ALL, 200, _x),\n]\n')
    assert run(tmp_path, matrix=matrix) == [("R103", "GET /api/v1/gone")]


def test_inline_frozenset_in_matrix(tmp_path):
    matrix = MATRIX.replace('"/api/v1/notes", MANAGER', '"/api/v1/notes", frozenset({"manager"})')
    assert run(tmp_path, matrix=matrix) == []


def test_router_not_included_in_main(tmp_path):
    main = MAIN.replace("api_v1.include_router(notes.router)\n", "")
    found = run(tmp_path, main=main)
    assert ("R111", "app/api/v1/notes.py") in found


def test_role_from_imported_alias_and_param_annotation(tmp_path):
    notes = (
        GOOD_NOTES.replace("dependencies=[Depends(require_role(UserRole.MANAGER))],", "")
        .replace("def create_note(ctx: Ctx):", "def create_note(ctx: Ctx, _u: Manager):")
        .replace(
            'router = APIRouter(tags=["notes"])',
            'router = APIRouter(tags=["notes"])\n'
            "Manager = Annotated[object, Depends(require_role(UserRole.MANAGER))]",
        )
    )
    assert run(tmp_path, notes) == []


def test_role_from_custom_guard_function(tmp_path):
    notes = GOOD_NOTES.replace(
        "dependencies=[Depends(require_role(UserRole.MANAGER))],",
        "dependencies=[Depends(note_guard)],",
    ).replace(
        'router = APIRouter(tags=["notes"])',
        'router = APIRouter(tags=["notes"])\n_manager = require_role(UserRole.MANAGER)\n\n\n'
        "def note_guard(ctx: Ctx) -> None:\n    _manager(ctx.user)\n",
    )
    assert run(tmp_path, notes) == []


def test_no_explicit_role_is_a_warning(tmp_path):
    notes = GOOD_NOTES.replace("dependencies=[Depends(require_role(UserRole.MANAGER))],", "")
    notes = notes.replace("def create_note(ctx: Ctx):", "def create_note():")
    root = make_repo(tmp_path, notes)
    by_code = {f.code: f for f in ce.check_repo(root)}
    assert by_code["R109"].level == ce.ERROR  # a write route: error, not just a warning
    assert "R102" in by_code  # treated as any role: the matrix says manager


def test_missing_response_model_docstring_tags_and_ctx(tmp_path):
    notes = """\
from fastapi import APIRouter, Depends
from app.auth import require_role
from app.models.enums import UserRole

router = APIRouter()


@router.post("/notes", status_code=201, dependencies=[Depends(require_role(UserRole.MANAGER))])
def create_note():
    pass
"""
    codes = sorted(c for c, _ in run(tmp_path, notes))
    assert codes == ["R105", "R106", "R108", "R110"]


def test_204_needs_no_response_model(tmp_path):
    notes = GOOD_NOTES.replace("response_model=dict,\n    status_code=201,", "status_code=204,")
    assert run(tmp_path, notes) == []


def test_bare_int_path_parameter(tmp_path):
    notes = GOOD_NOTES.replace('"/notes"', '"/notes/{note_id}"').replace(
        "def create_note(ctx: Ctx):", "def create_note(note_id: int, ctx: Ctx):"
    )
    matrix = MATRIX.replace('"/api/v1/notes"', '"/api/v1/notes/{note_id}"')
    assert run(tmp_path, notes, matrix=matrix) == [("R107", "POST /api/v1/notes/{note_id}")]


def test_router_prefix_is_part_of_the_path(tmp_path):
    notes = GOOD_NOTES.replace(
        'APIRouter(tags=["notes"])', 'APIRouter(prefix="/notes", tags=["notes"])'
    )
    notes = notes.replace('"/notes",\n', '"",\n')
    assert run(tmp_path, notes) == []


def test_ignore_comment_with_reason(tmp_path):
    notes = GOOD_NOTES.replace(
        "def create_note(ctx: Ctx):",
        "def create_note(note_id: int, ctx: Ctx):  # endpoint-check: ignore R107 -- int id, no DB",
    ).replace('"/notes"', '"/notes/{note_id}"')
    matrix = MATRIX.replace('"/api/v1/notes"', '"/api/v1/notes/{note_id}"')
    assert run(tmp_path, notes, matrix=matrix) == []


def test_ignore_without_reason_is_an_error(tmp_path):
    notes = GOOD_NOTES.replace(
        "def create_note(ctx: Ctx):",
        "def create_note(note_id: int, ctx: Ctx):  # endpoint-check: ignore R107",
    ).replace('"/notes"', '"/notes/{note_id}"')
    matrix = MATRIX.replace('"/api/v1/notes"', '"/api/v1/notes/{note_id}"')
    assert [c for c, _ in run(tmp_path, notes, matrix=matrix)] == ["R190"]


def test_syntax_error_in_router(tmp_path):
    assert ("R100", "app/api/v1/notes.py") in run(tmp_path, "def (:\n")


def test_every_rule_has_level_and_fix():
    for code, (level, what, fix) in ce.RULES.items():
        assert code.startswith("R") and level in (ce.ERROR, ce.WARNING) and what and fix


# --- the real repo ----------------------------------------------------------------------------


def test_real_repo_routes_are_found_with_roles():
    routes = {r.key: r for r in ce.collect_routes(REPO)}
    assert routes["POST /api/v1/promo-codes"].roles == {"manager"}
    assert routes["POST /api/v1/orders/{order_id}/refunds"].roles == {"manager", "support"}
    assert routes["GET /api/v1/reports/sales"].roles == {"analyst", "manager"}
    assert routes["GET /api/v1/me"].roles == {"analyst", "manager", "support"}
    assert len(routes) == 19


def test_real_repo_has_no_errors():
    errors = [f for f in ce.check_repo(REPO) if f.level == ce.ERROR]
    assert errors == [], errors


def test_cli(tmp_path, capsys):
    root = make_repo(tmp_path, GOOD_NOTES)
    assert ce.main(["--root", str(root)]) == 0
    matrix = MATRIX.replace('"/api/v1/notes", MANAGER', '"/api/v1/notes", STAFF')
    make_repo(tmp_path, GOOD_NOTES, matrix=matrix)
    capsys.readouterr()
    assert ce.main(["--root", str(root), "--json"]) == 1
    [item] = json.loads(capsys.readouterr().out)
    assert item["code"] == "R102" and item["fix"]
    assert ce.main(["--list-rules"]) == 0
    assert "R101" in capsys.readouterr().out


@pytest.mark.parametrize("missing", ["app/main.py", "tests/test_permissions_matrix.py"])
def test_missing_file_is_usage_error(tmp_path, missing):
    root = make_repo(tmp_path, GOOD_NOTES)
    (root / missing).unlink()
    assert ce.main(["--root", str(root)]) == 2


# --- review regressions ---------------------------------------------------------------------


def test_write_route_with_only_ctx_is_not_a_role_decision(tmp_path):
    notes = GOOD_NOTES.replace("dependencies=[Depends(require_role(UserRole.MANAGER))],", "")
    matrix = MATRIX.replace('"/api/v1/notes", MANAGER', '"/api/v1/notes", ALL')
    assert run(tmp_path, notes, matrix=matrix) == [("R109", "POST /api/v1/notes")]


def test_aliases_are_per_module_and_follow_imports(tmp_path):
    # promo-like module defines its own SupportOrManager meaning manager only; it must not
    # change what orders.py's SupportOrManager means for routes in orders.py.
    notes = GOOD_NOTES.replace(
        "dependencies=[Depends(require_role(UserRole.MANAGER))],",
        "dependencies=[SupportOrManager],",
    ).replace(
        'router = APIRouter(tags=["notes"])',
        'router = APIRouter(tags=["notes"])\n'
        "SupportOrManager = Depends(require_role(UserRole.MANAGER))",
    )
    assert run(tmp_path, notes) == []


def test_imported_alias_is_resolved_from_its_module(tmp_path):
    notes = GOOD_NOTES.replace(
        "from app.api.v1.orders import Ctx", "from app.api.v1.orders import Ctx, SupportOrManager"
    ).replace(
        "dependencies=[Depends(require_role(UserRole.MANAGER))],",
        "dependencies=[SupportOrManager],",
    )
    matrix = MATRIX.replace('"/api/v1/notes", MANAGER', '"/api/v1/notes", STAFF')
    assert run(tmp_path, notes, matrix=matrix) == []


def test_router_level_dependencies_and_tuple_and_security(tmp_path):
    notes = GOOD_NOTES.replace(
        "dependencies=[Depends(require_role(UserRole.MANAGER))],", ""
    ).replace(
        'router = APIRouter(tags=["notes"])',
        'router = APIRouter(tags=["notes"], '
        "dependencies=(Security(require_role(UserRole.MANAGER)),))",
    )
    assert run(tmp_path, notes) == []


def test_include_router_prefix_and_dependencies_in_main(tmp_path):
    notes = GOOD_NOTES.replace('"/notes",\n', '"",\n').replace(
        "dependencies=[Depends(require_role(UserRole.MANAGER))],", ""
    )
    main = MAIN.replace(
        "api_v1.include_router(notes.router)",
        'api_v1.include_router(notes.router, prefix="/notes", '
        "dependencies=[Depends(require_role(UserRole.MANAGER))])",
    )
    assert run(tmp_path, notes, main=main) == []


def test_unreadable_route_path_is_reported(tmp_path):
    notes = GOOD_NOTES.replace('"/notes",\n', "NOTES_PATH,\n")
    found = run(tmp_path, notes)
    assert ("R112", "app/api/v1/notes.py") in found


def test_ignore_codes_separated_by_spaces(tmp_path):
    notes = """\
from fastapi import APIRouter
from app.api.v1.orders import Ctx

router = APIRouter(tags=["notes"])


@router.post("/notes", response_model=dict, status_code=201)
def create_note(ctx: Ctx):  # endpoint-check: ignore R109 R106 -- legacy, removed next release
    pass
"""
    matrix = MATRIX.replace('"/api/v1/notes", MANAGER', '"/api/v1/notes", ALL')
    assert run(tmp_path, notes, matrix=matrix) == []


def test_ignore_without_reason_in_a_clean_file_is_reported(tmp_path):
    notes = GOOD_NOTES.replace(
        '"""Manager only."""', '"""Manager only."""  # endpoint-check: ignore R106'
    )
    assert [c for c, _ in run(tmp_path, notes)] == ["R190"]


def test_duplicate_matrix_row(tmp_path):
    matrix = MATRIX.replace("]\n", '    Call("POST", "/api/v1/notes", MANAGER, 201, _note),\n]\n')
    assert ("R113", "POST /api/v1/notes") in run(tmp_path, matrix=matrix)


def test_read_route_without_role_is_only_a_warning(tmp_path):
    notes = (
        GOOD_NOTES.replace("@router.post(", "@router.get(")
        .replace("dependencies=[Depends(require_role(UserRole.MANAGER))],", "")
        .replace("status_code=201,", "")
    )
    matrix = MATRIX.replace(
        'Call("POST", "/api/v1/notes", MANAGER, 201', 'Call("GET", "/api/v1/notes", ALL, 200'
    )
    [f] = [f for f in ce.check_repo(make_repo(tmp_path, notes, matrix=matrix)) if f.code == "R104"]
    assert f.level == ce.WARNING
