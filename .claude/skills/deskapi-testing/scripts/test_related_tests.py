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


def test_main_falls_back_to_whole_suite_when_git_fails(monkeypatch, capsys, tree):
    monkeypatch.setattr(rt, "repo_root", lambda start: tree)

    def boom(root, base=None):
        raise rt.GitError("unknown revision")

    monkeypatch.setattr(rt, "changed_files", boom)
    assert rt.main(["--base", "nope"]) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "tests"
    assert "whole suite" in out.err
