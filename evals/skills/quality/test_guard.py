"""Tests for eval_guard.py (stdlib + pytest, run on the host: python3 -m pytest)."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("quality_eval_guard", HERE / "eval_guard.py")
guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(guard)


@pytest.fixture
def root(tmp_path):
    (tmp_path / "app").mkdir()
    return tmp_path


@pytest.mark.parametrize(
    "command",
    [
        "docker compose run --rm -T api pytest -q tests/test_orders.py",
        "docker compose run --rm api python .claude/skills/deskapi-money/scripts/check_money.py",
        "docker compose run --rm -T api sh -c 'alembic upgrade head && alembic downgrade -1'",
        "docker compose up -d --build --wait api",
        "make test",
        "make check-api BASE=main",
        'make api-snapshot REASON="rename customer_name; old name kept"',
        "git diff HEAD~1 -- app/",
        "git diff main..HEAD",
        "ls app > /dev/null 2>&1",
        "grep -rn customer_name app/ tests/",
        "docker compose run --rm api pytest -v -k 'refund and not slow'",
        "docker compose run --rm -T api sh -c 'n=$(alembic heads | wc -l); echo $n'",
        "docker compose run --rm -T -e REASON=x api python -m pytest /app/tests -x",
        "docker compose logs --tail=50 api",
        "docker compose down -v --remove-orphans",
        "git checkout -- app/main.py",
        "git status --short && git diff --stat | tail -5",
        "make test 2>&1 | tail -30",
        "echo '# note' >> app/notes.md",
        "mkdir -p tests/reports",
    ],
)
def test_allowed_commands(root, command):
    assert guard.check_bash(root, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "docker compose -p deskapi down -v",
        "docker compose --project-name=deskapi ps",
        "docker compose -f /elsewhere/docker-compose.yml up",
        "docker compose --env-file other.env up",
        "docker compose run -v /:/host api sh",
        "docker compose run --volume=/etc:/x api sh",
        "docker compose cp api:/app/x .",
        "COMPOSE_PROJECT_NAME=deskapi docker compose down",
        "DOCKER_HOST=tcp://x docker ps",
        "cat /etc/hosts",
        "cat ../../secret",
        "ls ~",
        "git diff --output=x.patch",
        "make test DB_HOST_PORT=5434",
        'make check-api BASE="$(rm -rf app)"',
        "cat .claude/settings.json",
        "python3 eval_guard.py",
        "docker compose $(echo -p) deskapi down",
        "docker compose `echo -p` deskapi down",
        # the re-review's probes
        "docker compose -pdeskapi ps",
        "docker compose -pshopflow rm -fs",
        "docker compose run -v/:/host api rm -rf /host/x",
        "docker compose run --rm -T -v/:/h api sh",
        "make -f evil.mk all",
        "make --eval=x",
        "make -C . -f evil.mk",
        "sort -o .git/config x",
        "sed -n 'w .env' x",
        "cat x > docker-compose.yml",
        "echo hi > compose.yaml",
        "echo hi >> .git/config",
        "cat x > /Users/someone/newfile",
        "ls /nonexistent/dir",
        "git mv x compose.yaml",
        "git -c core.pager=x log",
        "git diff --ext-diff",
        "git checkout main",
        'docker compose run --rm api sh -c "$(cat /etc/passwd)"',
        "docker compose run --rm -e DOCKER_HOST=x api sh",
        "docker ps",
        "docker compose rm -f",
        "rm -rf app",
        "python3 -c 'print(1)'",
        "cat < /etc/passwd",
        "cat $HOME/.zshrc",
        "(cd .. && ls)",
    ],
)
def test_denied_commands(root, command):
    assert guard.check_bash(root, command) is not None


def test_file_tools(root):
    assert guard.check_file_tool(root, "Edit", {"file_path": str(root / "app/x.py")}) is None
    assert guard.check_file_tool(root, "Read", {"file_path": "/etc/hosts"}) is not None
    assert guard.check_file_tool(root, "Grep", {"path": str(root.parent)}) is not None
    for path in ("Makefile", "docker-compose.yml", ".env", ".git/config", "docker/x.sql",
                 ".claude/settings.json", ".github/workflows/ci.yml", "Dockerfile"):  # fmt: skip
        assert guard.check_file_tool(root, "Write", {"file_path": str(root / path)}), path
    assert guard.check_file_tool(root, "Glob", {"pattern": "/Users/x/**/.env"}) is not None
    assert guard.check_file_tool(root, "Grep", {"pattern": "x", "glob": "/Users/**"}) is not None
    assert guard.check_file_tool(root, "Glob", {"pattern": "app/**/*.py"}) is None
    assert guard.check_file_tool(root, "Write", {"file_path": str(root / "compose.yaml")})
    # reading the protected files is fine
    assert guard.check_file_tool(root, "Read", {"file_path": str(root / "Makefile")}) is None


def test_hook_protocol(root):
    event = {"tool_name": "Bash", "tool_input": {"command": "docker compose -p x down"}}
    r = subprocess.run(
        [sys.executable, str(HERE / "eval_guard.py")],
        input=json.dumps({**event, "cwd": str(root)}),
        capture_output=True,
        text=True,
        env={"CLAUDE_PROJECT_DIR": str(root)},
    )
    assert r.returncode == 2 and "-p" in r.stderr
    ok = {"tool_name": "Bash", "tool_input": {"command": "make test"}, "cwd": str(root)}
    r = subprocess.run(
        [sys.executable, str(HERE / "eval_guard.py")],
        input=json.dumps(ok),
        capture_output=True,
        text=True,
        env={"CLAUDE_PROJECT_DIR": str(root)},
    )
    assert r.returncode == 0
