"""Tests for related_tests.py. Run: pytest .claude/skills/deskapi-testing/scripts"""

import shutil
import subprocess
from pathlib import Path

import pytest
import related_tests as rt

REPO = Path(__file__).resolve().parents[4]


def make_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body)
    return root


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    return make_tree(
        tmp_path,
        {
            "app/__init__.py": "",
            "app/api/v1/refunds.py": "",
            "app/services/refunds.py": "",
            "app/services/pricing.py": "",
            "app/services/lonely.py": "",
            "app/models/refund.py": "",
            "app/schemas/promo_codes.py": "",
            "app/services/policies.py": "",
            "migrations/versions/0003_refund_shipping.py": "",
            "tests/conftest.py": "",
            "tests/test_refunds.py": "from app.services.refunds import x\n",
            "tests/test_refund_concurrency.py": "",
            "tests/test_orders_api.py": "from app.services import pricing\n",
            "tests/test_pricing.py": "",
            "tests/test_promo_concurrency.py": "",
            "tests/test_policies_api.py": "",
            "tests/test_permissions_matrix.py": "",
            "tests/test_openapi.py": "",
            "tests/test_router_auth.py": "",
            "tests/test_constraints.py": "def assert_violates(): ...\n",
            "tests/test_migration_0003.py": "from tests.test_constraints import assert_violates\n",
            "tests/test_migrations.py": "",
            "tests/test_migration_rerun.py": "",
        },
    )


def names(sel: rt.Selection) -> set[str]:
    return {Path(t).name for t in sel.tests}


def test_changed_test_file_selects_itself(tree):
    sel = rt.select(["tests/test_pricing.py"], tree)
    assert not sel.run_all
    assert names(sel) == {"test_pricing.py"}


def test_deleted_test_file_is_skipped(tree):
    sel = rt.select(["tests/test_gone.py"], tree)
    assert not sel.run_all and sel.tests == set()


def test_service_module_matches_by_name_and_singular(tree):
    sel = rt.select(["app/services/refunds.py"], tree)
    assert names(sel) == {"test_refunds.py", "test_refund_concurrency.py"}


def test_model_change_runs_everything(tree):
    # every factory builds model rows, so a model change can break any test
    sel = rt.select(["app/models/refund.py"], tree)
    assert sel.run_all


def test_compound_name_matches_on_first_word(tree):
    sel = rt.select(["app/schemas/promo_codes.py"], tree)
    assert "test_promo_concurrency.py" in names(sel)


@pytest.mark.parametrize("path", ["app/services/__init__.py", "scripts/__init__.py"])
def test_package_init_runs_everything(tree, path):
    assert rt.select([path], tree).run_all


def test_ies_plural(tree):
    assert names(rt.select(["app/services/policies.py"], tree)) == {"test_policies_api.py"}


def test_direct_import_of_module(tree):
    # test_orders_api does `from app.services import pricing`: matched although the name differs
    sel = rt.select(["app/services/pricing.py"], tree)
    assert names(sel) == {"test_pricing.py", "test_orders_api.py"}


def test_api_change_adds_cross_cutting_route_tests(tree):
    sel = rt.select(["app/api/v1/refunds.py"], tree)
    assert {
        "test_refunds.py",
        "test_permissions_matrix.py",
        "test_openapi.py",
        "test_router_auth.py",
    } <= names(sel)


def test_migration_selects_its_own_and_general_migration_tests(tree):
    sel = rt.select(["migrations/versions/0003_refund_shipping.py"], tree)
    assert names(sel) == {"test_migration_0003.py", "test_migrations.py", "test_migration_rerun.py"}


def test_helper_test_module_selects_its_importers(tree):
    sel = rt.select(["tests/test_constraints.py"], tree)
    assert names(sel) == {"test_constraints.py", "test_migration_0003.py"}


@pytest.mark.parametrize(
    "path",
    [
        "tests/conftest.py",
        "tests/factories.py",
        "app/main.py",
        "app/db.py",
        "pyproject.toml",
        "uv.lock",
        "Dockerfile",
        "docker-compose.yml",
        "migrations/env.py",
        "app/models/enums.py",
    ],
)
def test_shared_files_run_everything(tree, path):
    sel = rt.select([path], tree)
    assert sel.run_all
    assert path in sel.reasons


def test_app_module_without_any_test_fails_safe_to_everything(tree):
    sel = rt.select(["app/services/lonely.py"], tree)
    assert sel.run_all
    assert "no related test" in sel.reasons["app/services/lonely.py"]


def test_non_code_files_are_ignored(tree):
    sel = rt.select(["README.md", "research/GUIDE.md", ".claude/skills/x/SKILL.md"], tree)
    assert not sel.run_all and sel.tests == set()


def test_pytest_args():
    assert rt.pytest_args(rt.Selection(run_all=True)) == ["tests"]
    assert rt.pytest_args(rt.Selection(tests={"tests/b.py", "tests/a.py"})) == [
        "tests/a.py",
        "tests/b.py",
    ]
    assert rt.pytest_args(rt.Selection()) == []


def test_parse_porcelain_handles_renames_and_untracked():
    out = " M app/a.py\0R  tests/new.py\0tests/old.py\0?? tests/test_x.py\0 D app/gone.py\0"
    assert rt.parse_porcelain(out) == [
        "app/a.py",
        "tests/new.py",
        "tests/old.py",
        "tests/test_x.py",
        "app/gone.py",
    ]


def test_on_the_real_repo():
    sel = rt.select(["app/services/refunds.py"], REPO)
    assert not sel.run_all
    assert {"test_refunds.py", "test_refund_concurrency.py", "test_permissions_matrix.py"} <= names(
        sel
    )
    assert all((REPO / t).is_file() for t in sel.tests)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_changed_files_from_git(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    make_tree(tmp_path, {"app/a.py": "1", "app/b.py": "1"})
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "feature")
    (tmp_path / "app/b.py").write_text("2")
    git("commit", "-qam", "change b")
    (tmp_path / "app/a.py").write_text("2")
    (tmp_path / "app/new.py").write_text("1")
    assert rt.changed_files(tmp_path) == ["app/a.py", "app/new.py"]
    assert rt.changed_files(tmp_path, base="main") == ["app/a.py", "app/b.py", "app/new.py"]


# --- review regressions ---------------------------------------------------------------------


@pytest.fixture
def graph_tree(tmp_path: Path) -> Path:
    """factories imports a service; an API module imports another service."""
    return make_tree(
        tmp_path,
        {
            "app/services/pricing.py": "",
            "app/services/orders.py": "from app.services.pricing import price\n",
            "app/services/payments.py": "",
            "app/api/v1/charges.py": "from app.services import payments\n",
            "tests/factories.py": "from app.services.orders import build\n",
            "tests/test_pricing.py": "",
            "tests/test_reports.py": "from tests import factories as f\n",
            "tests/test_charges.py": "",
            "tests/test_permissions_matrix.py": "",
            "tests/test_openapi.py": "",
            "tests/test_router_auth.py": "",
        },
    )


def test_transitive_import_through_factories(graph_tree):
    # pricing <- orders <- tests/factories <- test_reports
    sel = rt.select(["app/services/pricing.py"], graph_tree)
    assert not sel.run_all
    assert {"test_pricing.py", "test_reports.py"} <= names(sel)


def test_service_reached_through_an_api_module_gets_its_http_tests(graph_tree):
    # payments <- api/v1/charges: test_charges and the cross-cutting route tests
    sel = rt.select(["app/services/payments.py"], graph_tree)
    assert {"test_charges.py", "test_permissions_matrix.py"} <= names(sel)


def test_deleted_module_still_selects_its_importers(graph_tree):
    (graph_tree / "app/services/pricing.py").unlink()
    sel = rt.select(["app/services/pricing.py"], graph_tree)
    assert "test_reports.py" in names(sel)


@pytest.mark.parametrize("path", ["app/templates/receipt.txt", "migrations/script.py.mako"])
def test_non_python_runtime_files_run_everything(tree, path):
    assert rt.select([path], tree).run_all


def test_cli_paths_are_relative_to_the_current_directory(tree):
    assert rt.normalize(["services/refunds.py"], tree, cwd=tree / "app") == [
        "app/services/refunds.py"
    ]
    assert rt.normalize(["./tests/test_pricing.py"], tree, cwd=tree) == ["tests/test_pricing.py"]
    assert rt.normalize([str(tree / "app/db.py")], tree, cwd=tree / "tests") == ["app/db.py"]


def test_cli_path_outside_the_repo_is_an_error(tree, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "x.py"
    with pytest.raises(SystemExit):
        rt.normalize([str(outside)], tree, cwd=tree)


def test_real_repo_pricing_change_reaches_factory_users():
    sel = rt.select(["app/services/pricing.py"], REPO)
    assert not sel.run_all
    assert {"test_pricing.py", "test_refunds.py", "test_reports_api.py"} <= names(sel)


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_paths_with_spaces_and_unicode_and_bad_base(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    make_tree(tmp_path, {"app/a.py": "1"})
    git("add", ".")
    git("commit", "-qm", "base")
    git("checkout", "-qb", "feature")
    make_tree(tmp_path, {"app/my file.py": "1", "app/ünï.py": "1"})
    git("add", ".")
    git("commit", "-qm", "odd names")
    assert rt.changed_files(tmp_path, base="main") == ["app/my file.py", "app/ünï.py"]
    with pytest.raises(rt.GitError):
        rt.changed_files(tmp_path, base="no-such-ref")


# --- by name: only what really changed is followed -------------------------------------------

REFUNDS_V1 = """\
def _share(t, q):
    return t // q


def unit_share(t, q):
    return _share(t, q)


def create_refund(order):
    return order
"""


@pytest.fixture
def name_tree(tmp_path: Path) -> Path:
    """Shaped like the real repo: factories import one helper from refunds; most tests use
    factories through the module alias `f`; one test reaches the refund route over HTTP."""
    return make_tree(
        tmp_path,
        {
            "app/services/refunds.py": REFUNDS_V1,
            "app/services/audit.py": "def record(x):\n    return x\n",
            "app/api/v1/refunds.py": (
                "from app.services import refunds as svc\n\n\n"
                '@router.post("/orders/{order_id}/refunds")\n'
                "def create(order_id):\n    return svc.create_refund(order_id)\n"
            ),
            "tests/conftest.py": "def as_support():\n    return 1\n",
            "tests/factories.py": (
                "from app.services.refunds import unit_share\n\n\n"
                "def make_user():\n    return 1\n\n\n"
                "def make_refund():\n    return unit_share(1, 1)\n"
            ),
            "tests/test_tokens.py": (
                "from tests import factories as f\n\n\ndef test_t():\n    f.make_user()\n"
            ),
            "tests/test_reports_api.py": (
                "from tests import factories as f\n\n\ndef test_r():\n    f.make_refund()\n"
            ),
            "tests/test_history.py": (
                "def test_h(c, o):\n"
                "    c.post(f\"/api/v1/orders/{o['id']}/refunds\")\n"
                '    c.get(f"/api/v1/orders/{o.id}")\n'
            ),
            "tests/test_orders_api.py": 'def test_o(c):\n    c.get("/api/v1/orders/1/refunds/x")\n',
            "tests/test_refunds.py": "",
            "tests/test_permissions_matrix.py": "",
            "tests/test_openapi.py": "",
            "tests/test_router_auth.py": "",
        },
    )


def select_changed(root: Path, path: str, new_text: str | None, old_text: str) -> rt.Selection:
    """Write `new_text` (None = delete the file) and select with `old_text` as the old one."""
    p = root / path
    if new_text is None:
        p.unlink()
    else:
        p.write_text(new_text)
    return rt.select([path], root, {path: old_text})


def test_unused_function_change_does_not_follow_factories(name_tree):
    new = REFUNDS_V1.replace("return order", "return order + 1")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    assert not sel.run_all
    got = names(sel)
    assert {"test_refunds.py", "test_history.py", "test_permissions_matrix.py"} <= got
    assert not got & {"test_tokens.py", "test_reports_api.py"}
    assert "changed create_refund" in sel.reasons["app/services/refunds.py"]


def test_function_used_by_factories_is_followed_through_the_alias(name_tree):
    new = REFUNDS_V1.replace("return _share(t, q)", "return _share(t, q) + 0")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    got = names(sel)
    assert "test_reports_api.py" in got  # f.make_refund -> unit_share
    assert "test_tokens.py" not in got  # f.make_user only
    assert "test_history.py" not in got  # the route handler did not change


def test_private_helper_change_reaches_its_callers(name_tree):
    new = REFUNDS_V1.replace("return t // q", "return -(-t // q)")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    assert "test_reports_api.py" in names(sel)  # _share <- unit_share <- factories


def test_comment_and_formatting_change_selects_nothing(name_tree):
    new = "# a comment\n" + REFUNDS_V1.replace("return t // q", "return  t//q  # same")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    assert not sel.run_all and sel.tests == set()
    assert "no code change" in sel.reasons["app/services/refunds.py"]


def test_module_level_statement_marks_the_whole_module(name_tree):
    new = REFUNDS_V1 + "\nregistry.update(x=1)\n"
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    got = names(sel)
    assert {"test_reports_api.py", "test_history.py"} <= got
    assert "the whole module" in sel.reasons["app/services/refunds.py"]


def test_conftest_using_a_changed_name_runs_everything(name_tree):
    (name_tree / "tests/conftest.py").write_text(
        "from app.services import audit\n\n\ndef as_support():\n    return audit.record(1)\n"
    )
    old = "def record(x):\n    return x\n"
    sel = select_changed(name_tree, "app/services/audit.py", old.replace("x\n", "x + 1\n"), old)
    assert sel.run_all
    assert "conftest" in sel.reasons["app/services/audit.py"]


def test_deleted_module_selects_its_importers(name_tree):
    sel = select_changed(name_tree, "app/services/refunds.py", None, REFUNDS_V1)
    assert {"test_reports_api.py", "test_history.py"} <= names(sel)


def test_new_module_without_tests_fails_safe(name_tree):
    path = "app/services/brand_new.py"
    sel = select_changed(name_tree, path, "def x():\n    return 1\n", "")
    assert sel.run_all


def test_unparsable_old_text_falls_back_to_module_closure(name_tree):
    sel = select_changed(name_tree, "app/services/refunds.py", REFUNDS_V1, "def (:\n")
    assert {"test_reports_api.py", "test_tokens.py"} <= names(sel)  # closure through factories


def test_route_pattern():
    pat = rt.route_pattern("/orders/{order_id}/refunds")
    assert pat.search('f"/api/v1/orders/{order.id}/refunds"')
    assert pat.search("f\"/api/v1/orders/{order['id']}/refunds\"")
    assert pat.search('"/api/v1/orders/42/refunds?dry_run=true"')
    assert pat.search('("POST", "/orders/{id}/refunds")')
    assert not pat.search('"/api/v1/orders/42/refunds/x"')
    assert not pat.search('"/api/v1/orders/42"')
    assert not rt.route_pattern("/orders").search('"/api/v1/orders/42"')
    assert rt.route_pattern("/orders").search('"/api/v1/orders?status=paid"')


def test_fixed_point_with_cycles_terminates(tmp_path):
    # a <-> b import each other; a regression of `done |= keys` looped forever here
    make_tree(
        tmp_path,
        {
            "app/services/a.py": "from app.services.b import g\n\n\ndef f():\n    return g()\n",
            "app/services/b.py": "from app.services.a import f\n\n\ndef g():\n    return f()\n",
            "tests/test_a.py": "from app.services.a import f\n",
        },
    )
    old = (tmp_path / "app/services/b.py").read_text()
    sel = select_changed(tmp_path, "app/services/b.py", old.replace("f()", "f() + 1"), old)
    assert "test_a.py" in names(sel)


def test_round_cap_falls_back_to_module_closure(name_tree, monkeypatch):
    infos = rt.code_infos(name_tree, set())
    with pytest.raises(rt.PropagationLimit):
        rt.propagate(infos, "app.services.refunds", {"unit_share"}, False, max_rounds=0)

    def stuck(*a, **k):
        raise rt.PropagationLimit("stuck")

    monkeypatch.setattr(rt, "propagate", stuck)
    new = REFUNDS_V1.replace("return order", "return order + 1")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    assert "test_tokens.py" in names(sel)  # module mode: everything that imports factories


@pytest.mark.parametrize(
    "imp,use",
    [
        ("import app.services.refunds", "app.services.refunds.create_refund(1)"),
        ("import app.services.refunds as r", "r.create_refund(1)"),
        ("import app", "app.services.refunds.create_refund(1)"),
    ],
)
def test_dotted_module_imports_are_followed_to_the_name(name_tree, imp, use):
    (name_tree / "tests/test_chain.py").write_text(f"{imp}\n\n\ndef test_c():\n    {use}\n")
    (name_tree / "app/__init__.py").write_text("")
    new = REFUNDS_V1.replace("return order", "return order + 1")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    assert "test_chain.py" in names(sel)
    (name_tree / "app/services/refunds.py").write_text(REFUNDS_V1)
    other = REFUNDS_V1.replace("return _share(t, q)", "return _share(t, q) + 0")
    sel = select_changed(name_tree, "app/services/refunds.py", other, REFUNDS_V1)
    assert "test_chain.py" not in names(sel)  # it uses create_refund only


def test_re_export_inside_try_is_followed(name_tree):
    (name_tree / "app/services/facade.py").write_text(
        "try:\n    from app.services.refunds import create_refund\n"
        "except ImportError:\n    create_refund = None\n"
    )
    (name_tree / "tests/test_facade_user.py").write_text(
        "from app.services.facade import create_refund\n\n\ndef test_f():\n    create_refund(1)\n"
    )
    new = REFUNDS_V1.replace("return order", "return order + 1")
    sel = select_changed(name_tree, "app/services/refunds.py", new, REFUNDS_V1)
    assert "test_facade_user.py" in names(sel)


def test_module_docstring_counts_only_where_code_reads_it(name_tree):
    sel = select_changed(
        name_tree,
        "app/services/refunds.py",
        '"""New."""\n' + REFUNDS_V1,
        '"""Old."""\n' + REFUNDS_V1,
    )
    assert not sel.run_all and sel.tests == set()
    assert "docstring only" in sel.reasons["app/services/refunds.py"]

    tool = '"""{}"""\n\n\ndef main():\n    return __doc__\n'
    (name_tree / "scripts").mkdir()
    (name_tree / "scripts/tool.py").write_text(tool.format("Old."))
    (name_tree / "tests/test_cli.py").write_text(
        "from scripts import tool\n\n\ndef test_m():\n    tool.main()\n"
    )
    sel = select_changed(name_tree, "scripts/tool.py", tool.format("New."), tool.format("Old."))
    assert "test_cli.py" in names(sel)


def test_policy_documents_follow_their_loader(tmp_path):
    make_tree(
        tmp_path,
        {
            "policies/refunds.md": "# Refunds\n",
            "app/services/policies.py": "def load_policy(n):\n    return n\n",
            "tests/test_policies_api.py": "",
            "tests/test_tokens.py": "",
        },
    )
    sel = rt.select(["policies/refunds.md"], tmp_path)
    assert not sel.run_all and names(sel) == {"test_policies_api.py"}
    assert "read by app/services/policies.py" in sel.reasons["policies/refunds.md"]
    (tmp_path / "app/services/policies.py").unlink()
    assert rt.select(["policies/refunds.md"], tmp_path).run_all


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_old_sources_follow_by_name(name_tree):
    def git(*args):
        subprocess.run(["git", *args], cwd=name_tree, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    git("add", ".")
    git("commit", "-qm", "base")
    path = "app/services/refunds.py"
    (name_tree / path).write_text(REFUNDS_V1.replace("return order", "return order + 1"))
    (name_tree / "app/services/ünï.py").write_text("x = 1\n")  # untracked, non-ASCII name
    changed = rt.changed_files(name_tree)
    assert changed == ["app/services/refunds.py", "app/services/ünï.py"]
    olds = rt.old_sources(name_tree, rt.diff_base(name_tree), changed)
    assert olds == {path: REFUNDS_V1, "app/services/ünï.py": ""}
    git("checkout", "-qb", "feature")
    assert rt.old_sources(name_tree, rt.diff_base(name_tree, "main"), [path]) == {path: REFUNDS_V1}
    sel = rt.select([path], name_tree, olds)
    assert "test_tokens.py" not in names(sel)


def test_real_repo_unused_by_factories_is_narrow():
    path = "app/services/refunds.py"
    text = (REPO / path).read_text(encoding="utf-8")
    old = text.replace("def create_refund(", "def create_refund_before(", 1)
    sel = rt.select([path], REPO, {path: old})
    assert not sel.run_all
    got = names(sel)
    assert {"test_refunds.py", "test_lock_timeout.py", "test_audit_api.py"} <= got
    assert not got & {"test_pricing.py", "test_tokens.py", "test_products_api.py"}
    assert len(got) < len(rt.list_test_files(REPO)) // 2


def test_real_repo_helper_used_by_factories_reaches_factory_users():
    path = "app/services/refunds.py"
    text = (REPO / path).read_text(encoding="utf-8")
    old = text.replace("def unit_share(", "def unit_share_before(", 1)
    sel = rt.select([path], REPO, {path: old})
    assert {"test_refunds.py", "test_factories.py", "test_reports_api.py"} <= names(sel)


def test_main_falls_back_to_whole_suite_when_git_fails(monkeypatch, capsys, tree):
    monkeypatch.setattr(rt, "repo_root", lambda start: tree)

    def boom(root, base=None):
        raise rt.GitError("unknown revision")

    monkeypatch.setattr(rt, "changed_files", boom)
    assert rt.main(["--base", "nope"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "tests"
    assert "whole suite" in out.err
