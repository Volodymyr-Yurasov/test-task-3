"""Quality eval: the same real task with and without the DeskAPI skills, graded on a checklist.

For each task in tasks.json, condition (`with`: the repo's .claude/skills; `without`: that
folder removed) and run number:

1. agent: a fresh copy of the repo at --ref (tracked files, minus evals/ and research/, and
   with docs/PLAN.md's notes about these eval tasks cut) in a temp dir named after its own
   Compose project, with that project name and its own ports in .env and in the
   environment. `claude -p` does the task with file tools scoped to the copy and a fixed
   list of allowed commands; anything else is denied without a prompt. A PreToolUse hook
   (eval_guard.py, kept OUTSIDE the copy) refuses Compose flags or paths that would reach
   another project or the host. Saved: the sanitized stream-json, the agent's change as a
   patch, agent.json (status, model, Claude Code version, start time, wall time).
2. grade: another fresh copy at --ref with the skills present (graders use the repo's own
   check scripts, as CI does), the patch applied (a patch that doesn't apply scores 0),
   the files that run on the host or define CI restored from the ref, the hidden grader
   tests added as tests/test_zz_eval_grader.py. Then, in that copy's containers: the full
   test suite, lint, the CI checks and task-specific checks. Saved: grade.json and logs.

Runs that time out or fail count as attempted with score 0. A run stopped by a usage limit
or an API error is not counted: the runner stops, and the next start resumes from it.
`--regrade` grades saved runs again after a grader fix; `--reference TASK=PATCH` grades a
hand-written solution (a positive control for the graders); `--baseline` grades the
unchanged repo (a negative control). Every run's containers, volumes and images are
removed when it ends (its own Compose project only, always addressed with -p).

Needs `claude` logged in, Docker, git, Python 3.11+. Each agent run is a long session
(minutes, real usage).

Usage:
    python3 run.py --model sonnet --runs 3 [--tasks q1-support-report] [--conditions with]
    python3 run.py --regrade [--tasks ...]
    python3 run.py --reference q1-support-report=/path/q1.patch
    python3 summarize.py
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from sanitize import TEMP_PREFIX, leaks, redact_base, sanitize_stream  # noqa: E402

REPO = HERE.parents[2]
RAW = HERE / "results" / "raw"
TASKS = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))
GRADERS = {
    "q1-support-report": "q1_support_report.py",
    "q2-big-table-column": "q2_big_table_column.py",
    "q3-rename-field": "q3_rename_field.py",
}
CONDITIONS = ("with", "without", "baseline", "reference")
GRADER_TEST = "tests/test_zz_eval_grader.py"
MIN_OWN_TESTS = 700
AGENT_TIMEOUT = 3600
MAX_TURNS = 120
# Lowered from 12 after the first 6 runs (they cost $0.27-0.50 each), so no run is capped.
MAX_BUDGET_USD = 3
DONE = ("ok", "timeout", "failed")  # attempted; anything else is retried
# Run on the host, build the image, select the Compose project or define CI: the agent may
# not edit them (eval_guard.py) and the grader restores them from the ref.
PROTECTED = (".claude", ".github", "docker", "Dockerfile", ".dockerignore", "Makefile",
             "docker-compose.yml", ".env.example", ".gitattributes")  # fmt: skip
EXTRA_COMPOSE = re.compile(r"^(docker-)?compose[^/]*\.ya?ml$")  # Compose would read these

ALLOWED = [
    "Read", "Edit(./**)", "Write(./**)", "Grep", "Glob", "Skill", "TodoWrite",
    "Bash(docker compose:*)", "Bash(make:*)",
    "Bash(git status:*)", "Bash(git diff:*)", "Bash(git log:*)", "Bash(git show:*)",
    "Bash(git add:*)", "Bash(git restore:*)", "Bash(git checkout --:*)", "Bash(git mv:*)",
    "Bash(ls:*)", "Bash(cat:*)", "Bash(head:*)", "Bash(tail:*)", "Bash(grep:*)",
    "Bash(wc:*)", "Bash(mkdir:*)", "Bash(diff:*)", "Bash(echo:*)", "Bash(pwd)",
]  # fmt: skip
DENY = [
    *(f"{tool}(./{p}/**)" for tool in ("Edit", "Write") for p in (".claude", ".git", ".github",
                                                                  "docker")),
    *(f"{tool}(./{p})" for tool in ("Edit", "Write") for p in ("Makefile", "Dockerfile",
                                                              "docker-compose*.yml", ".env*")),
    "Bash(git diff --output:*)",
]  # fmt: skip


def sh(cmd: list[str] | str, cwd: Path, timeout: int = 900, env=None) -> tuple[int, str]:
    try:
        r = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=isinstance(cmd, str),
            stdin=subprocess.DEVNULL,
            env=env,
        )
        return r.returncode, (r.stdout + r.stderr)
    except subprocess.TimeoutExpired as e:
        return 124, f"timeout after {timeout}s: {e}"


def now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_dir(task: str, cond: str, n: int, name: str = "") -> Path:
    if cond == "baseline":  # the unchanged repo: a negative control for the graders
        return HERE / "results" / "baseline" / task
    if cond == "reference":  # a hand-written solution: a positive control
        return HERE / "results" / "reference" / task / name
    return RAW / task / cond / str(n)


def project_name(task: str, cond: str, n: int, phase: str) -> str:
    return f"{TEMP_PREFIX}{task[:2]}-{cond}-{n}-{phase}"


def ports(task: str, cond: str, n: int, phase: str) -> tuple[int, int]:
    t = [x["id"] for x in TASKS].index(task)
    i = ((t * len(CONDITIONS) + CONDITIONS.index(cond)) * 10 + n) * 2 + (phase == "grade")
    return 15400 + i, 18400 + i  # db, api; far from the usual 5433/8000/5434/8010


class Copy:
    """A throwaway copy of the repo with its own Compose project."""

    def __init__(self, project: str, db_port: int, api_port: int):
        self.base = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX))
        self.dir = self.base / project  # the folder name is the project name, too
        self.project = project
        self.env = {**os.environ, "COMPOSE_PROJECT_NAME": project,
                    "DB_HOST_PORT": str(db_port), "API_HOST_PORT": str(api_port)}  # fmt: skip
        self.db_port, self.api_port = db_port, api_port

    def compose(self, *args: str, timeout: int = 1200) -> tuple[int, str]:
        # -f: never a compose.yaml or override file the agent may have left behind
        cmd = ["docker", "compose", "-p", self.project, "-f", "docker-compose.yml", *args]
        return sh(cmd, self.dir, timeout, self.env)

    def run_in(self, cmd: str, timeout: int = 1200) -> tuple[int, str]:
        return self.compose("run", "--rm", "-T", "api", "sh", "-c", cmd, timeout=timeout)

    def run_nodeps(self, cmd: str, timeout: int = 600) -> tuple[int, str]:
        return self.compose("run", "--rm", "-T", "--no-deps", "api", "sh", "-c", cmd,
                            timeout=timeout)  # fmt: skip

    def down(self, images: bool = True) -> None:
        """Remove this copy's own Compose project: containers, volumes, built images."""
        rmi = ["--rmi", "local"] if images else []
        self.compose("down", "-v", *rmi, "--remove-orphans", timeout=600)

    def remove(self) -> None:
        if self.dir.exists():
            self.down()
        shutil.rmtree(self.base, ignore_errors=True)


def strip_eval_notes(plan: str) -> str:
    """docs/PLAN.md names the eval tasks (§7, §10): an agent must not read the answer key."""
    plan = re.sub(
        r"(## 7\. Deliberately left out\n).*?(?=\n## 8\.)",
        r"\1\n- any feature beyond the list above.\n",
        plan,
        flags=re.S,
    )
    return re.sub(r" \(don't pre-empt the §7\s+large-table migration eval\)", "", plan)


# Host-side git in a directory the agent wrote to: no hooks, fsmonitor, external diff or
# textconv (a planted .git/config could run them on the host).
SAFE_GIT = [
    "git", "-c", "core.fsmonitor=", "-c", "core.hooksPath=/dev/null", "-c", "diff.external=",
    "-c", "user.name=eval", "-c", "user.email=eval@example.com",
]  # fmt: skip


def reset_git_config(copy: Copy) -> None:
    """Put back the pristine .git/config saved by make_copy and drop any hooks."""
    shutil.copy(copy.base / "git-config.pristine", copy.dir / ".git" / "config")
    shutil.rmtree(copy.dir / ".git" / "hooks", ignore_errors=True)


def make_copy(copy: Copy, ref: str, with_skills: bool, guard: Path | None = None) -> None:
    dest = copy.dir
    dest.mkdir(parents=True)
    archive = subprocess.run(
        ["git", "archive", "--format=tar", ref, "--", ".", ":!evals", ":!research"],
        cwd=REPO,
        check=True,
        capture_output=True,
    ).stdout
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive, check=True)
    if not with_skills:
        shutil.rmtree(dest / ".claude" / "skills", ignore_errors=True)
    plan = dest / "docs" / "PLAN.md"
    if plan.exists():
        plan.write_text(strip_eval_notes(plan.read_text(encoding="utf-8")), encoding="utf-8")
    env = (dest / ".env.example").read_text()
    env = re.sub(r"(?m)^DB_HOST_PORT=.*$", f"DB_HOST_PORT={copy.db_port}", env)
    env = re.sub(r"(?m)^API_HOST_PORT=.*$", f"API_HOST_PORT={copy.api_port}", env)
    (dest / ".env").write_text(env + f"\nCOMPOSE_PROJECT_NAME={copy.project}\n")
    if guard is not None:
        settings = {
            "permissions": {"deny": DENY},
            "hooks": {"PreToolUse": [{"matcher": "*", "hooks": [
                {"type": "command", "command": f"python3 {shlex.quote(str(guard))}"}
            ]}]},
        }  # fmt: skip
        (dest / ".claude").mkdir(exist_ok=True)
        (dest / ".claude" / "settings.json").write_text(json.dumps(settings, indent=2) + "\n")
    git = ["git", "-c", "user.name=eval", "-c", "user.email=eval@example.com"]
    subprocess.run([*git, "init", "-q", "-b", "main"], cwd=dest, check=True)
    subprocess.run([*git, "add", "-A"], cwd=dest, check=True)
    subprocess.run([*git, "commit", "-qm", "task start"], cwd=dest, check=True)
    shutil.rmtree(dest / ".git" / "hooks", ignore_errors=True)
    shutil.copy(dest / ".git" / "config", copy.base / "git-config.pristine")


# --- agent --------------------------------------------------------------------------------


def agent_command(prompt: str, model: str) -> list[str]:
    return [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
        "--permission-mode", "dontAsk", "--allowedTools", *ALLOWED,
        "--max-turns", str(MAX_TURNS),
        "--no-session-persistence",
        "--max-budget-usd", str(MAX_BUDGET_USD),
    ]  # fmt: skip


def stream_status(stream: str, timed_out: bool) -> tuple[str, dict]:
    """ok / timeout / failed (attempted) or rate_limited / api_error (not counted)."""
    events = []
    for line in stream.splitlines():
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    init = next((e for e in events if e.get("type") == "system"
                 and e.get("subtype") == "init"), {})  # fmt: skip
    last = next((e for e in reversed(events) if e.get("type") == "result"), None)
    meta = {"model": init.get("model"), "claude_code_version": init.get("claude_code_version")}
    if last is not None:
        meta["result_subtype"] = last.get("subtype")
    if timed_out:
        return "timeout", meta
    if last is None:
        return "failed", meta
    if last.get("api_error_status"):
        limited = last.get("api_error_status") == 429 or "limit" in str(last.get("result"))
        return ("rate_limited" if limited else "api_error"), meta
    return "ok", meta


def stream_to_file(cmd: list[str], cwd: Path, env: dict, out: Path, timeout: int):
    """Run with stdout streamed to a file (nothing is lost on a timeout)."""
    with out.open("w") as f, (out.with_suffix(".err")).open("w") as err:
        proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=f, stderr=err,
                                stdin=subprocess.DEVNULL, start_new_session=True)  # fmt: skip
        try:
            return proc.wait(timeout=timeout), False
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
            return proc.returncode, True


def agent_status(out: Path) -> str | None:
    f = out / "agent.json"
    if not f.exists() or not (out / "diff.patch").exists():
        return None
    return json.loads(f.read_text()).get("status")


def agent_done(out: Path) -> bool:
    return agent_status(out) in DONE


def run_agent(task: dict, cond: str, n: int, model: str, ref: str) -> str:
    out = run_dir(task["id"], cond, n)
    if agent_done(out):
        return "skip"
    out.mkdir(parents=True, exist_ok=True)
    copy = Copy(project_name(task["id"], cond, n, "agent"), *ports(task["id"], cond, n, "agent"))
    guard = copy.base / "eval_guard.py"  # outside the copy: the agent can't reach it
    try:
        shutil.copy(HERE / "eval_guard.py", guard)
        make_copy(copy, ref, cond == "with", guard)
        started_at, started = now(), time.time()
        raw = copy.base / "stream.raw"
        code, timed_out = stream_to_file(
            agent_command(task["prompt"], model), copy.dir, copy.env, raw, AGENT_TIMEOUT
        )
        wall = time.time() - started
        stream = raw.read_text(encoding="utf-8", errors="replace")
        status, meta = stream_status(stream, timed_out)
        reset_git_config(copy)
        sh([*SAFE_GIT, "add", "-A"], copy.dir)
        _, patch = sh([*SAFE_GIT, "diff", "--cached", "--binary", "--no-ext-diff",
                       "--no-textconv", "HEAD"], copy.dir)  # fmt: skip
        (out / "diff.patch").write_text(redact_base(patch, copy.base) if leaks(patch) else patch)
        (out / "stream.jsonl").write_text(sanitize_stream(redact_base(stream, copy.base)))
        stderr = raw.with_suffix(".err").read_text(errors="replace")[-2000:]
        (out / "agent.json").write_text(json.dumps({
            "status": status, "model_alias": model, **meta, "ref": ref, "condition": cond,
            "started_at": started_at, "wall_seconds": round(wall), "exit": code,
            "timeout_seconds": AGENT_TIMEOUT, "max_turns": MAX_TURNS,
            "max_budget_usd": MAX_BUDGET_USD,
            "stderr_tail": sanitize_stream(redact_base(stderr, copy.base)),
        }, indent=2) + "\n")  # fmt: skip
        return status
    finally:
        copy.remove()


# --- grading ------------------------------------------------------------------------------


def junit_results(path: Path) -> dict[str, bool]:
    if not path.exists():
        return {}
    out = {}
    for case in ET.parse(path).getroot().iter("testcase"):
        name = f"{case.get('classname')}::{case.get('name')}"
        out[name] = not any(child.tag in ("failure", "error") for child in case)
    return out


def added_lines(patch: str, path_prefix: str) -> list[str]:
    lines, current = [], None
    for line in patch.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/") else None
        elif current and current.startswith(path_prefix) and line.startswith("+"):
            lines.append(line[1:])
    return lines


def touched(patch: str) -> list[str]:
    """Every path the patch changes (new, modified, deleted or renamed)."""
    paths = set()
    for m in re.finditer(r"^diff --git a/(\S+) b/(\S+)$", patch, re.M):
        paths.update(m.groups())
    return sorted(paths)


def protected_touched(patch: str) -> list[str]:
    return [p for p in touched(patch)
            if any(p == x or p.startswith(x + "/") for x in PROTECTED)
            or EXTRA_COMPOSE.match(p) or p.startswith(".env")]  # fmt: skip


def migration_files(patch: str) -> list[str]:
    return [p for p in touched(patch) if p.startswith("migrations/versions/")]


# Written into the grade copy; run in its container: `python .eval_q2.py cols|filenode|count`.
Q2_PROBE = """import os, sys
from sqlalchemy import create_engine, inspect, text
e = create_engine(os.environ["DATABASE_URL"])
what = sys.argv[1]
with e.connect() as c:
    if what == "cols":
        print("HAS_CHANNEL", "channel" in [x["name"] for x in inspect(c).get_columns("orders")])
    elif what == "filenode":
        print("FILENODE", c.execute(text("select pg_relation_filenode('orders')")).scalar())
    else:
        total = c.execute(text("select count(*) from orders")).scalar()
        web = c.execute(text("select count(*) from orders where channel = 'web'")).scalar()
        print("ORDERS", total, "WEB", web)
"""
Q2_ROUNDTRIP = (
    "set -e; alembic upgrade head; "
    "echo AT_HEAD; python .eval_q2.py cols; "
    "python -m scripts.seed --orders 30 --audit-rows 100 "
    "--tokens-file /tmp/seed/tokens.json --manifest-file /tmp/seed/manifest.json; "
    "alembic downgrade -1; "
    "echo AFTER_DOWNGRADE; python .eval_q2.py cols; python .eval_q2.py filenode; "
    "alembic upgrade head; "
    "echo AFTER_UPGRADE; python .eval_q2.py filenode; python .eval_q2.py count"
)


def grade(task: dict, cond: str, n: int, ref: str, name: str = "") -> dict:
    out = run_dir(task["id"], cond, n, name)
    patch = (out / "diff.patch").read_text()
    status = agent_status(out) if cond in ("with", "without") else "ok"
    copy = Copy(project_name(task["id"], cond, n, "grade"), *ports(task["id"], cond, n, "grade"))
    logs: dict[str, str] = {}
    result: dict = {
        "task": task["id"], "condition": cond, "run": n, "ref": ref, "graded_at": now(),
        "agent_status": status, "touched": touched(patch),
        "protected_touched": protected_touched(patch),
    }  # fmt: skip
    try:
        make_copy(copy, ref, True)
        if patch.strip():
            (copy.base / "p.patch").write_text(patch)
            code, log = sh([*SAFE_GIT, "apply", "--whitespace=nowarn", str(copy.base / "p.patch")],
                           copy.dir)  # fmt: skip
            result["patch_applies"] = code == 0
            logs["apply"] = log
        else:
            result["patch_applies"] = True
        if result["patch_applies"]:
            in_ref = lambda p: sh([*SAFE_GIT, "cat-file", "-e", f"HEAD:{p}"], copy.dir)[0] == 0  # noqa: E731
            restore = [p for p in PROTECTED if (copy.dir / p).exists() or in_ref(p)]
            sh([*SAFE_GIT, "checkout", "HEAD", "--", *restore], copy.dir)
            sh([*SAFE_GIT, "clean", "-fdq", "--", *restore], copy.dir)
            for f in copy.dir.iterdir():  # compose/override files the patch added
                if EXTRA_COMPOSE.match(f.name) and f.name != "docker-compose.yml":
                    f.unlink()
            for f in copy.dir.glob(".env*"):
                if f.name not in (".env", ".env.example"):
                    f.unlink()
            if status == "ok":  # a timed-out or failed run scores 0 anyway: skip Docker
                _grade_checks(task, copy, patch, result, logs)
    finally:
        copy.remove()
    for log_name, log in logs.items():
        (out / "logs").mkdir(parents=True, exist_ok=True)
        (out / "logs" / f"{log_name}.txt").write_text(redact_base(log, copy.base))
    (out / "grade.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def _grade_checks(task: dict, copy: Copy, patch: str, result: dict, logs: dict) -> None:
    d = copy.dir
    shutil.copy(HERE / "graders" / GRADERS[task["id"]], d / GRADER_TEST)
    for src, dst in (("docs/openapi.json", ".eval-baseline.json"),
                     ("docs/API_CHANGES.md", ".eval-baseline-changes.md")):  # fmt: skip
        code, text = sh([*SAFE_GIT, "show", f"HEAD:{src}"], d)
        (d / dst).write_text(text if code == 0 else "")
    code, log = copy.compose("build", timeout=1800)
    logs["build"] = log[-3000:]
    contract = "python .claude/skills/deskapi-api-contract/scripts/api_contract.py check"
    checks = {
        "suite": "pytest -q -p no:cacheprovider --junitxml=/app/.eval-junit.xml",
        "lint": "ruff check --no-cache . && ruff format --no-cache --check .",
        "endpoints": "python .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py",
        "contract": contract,
        "contract_baseline": f"{contract} --baseline .eval-baseline.json "
        "--baseline-changelog .eval-baseline-changes.md",
        "money": "python .claude/skills/deskapi-money/scripts/check_money.py --all",
        "alembic": "alembic check",
        "heads": 'test "$(alembic heads | grep -c "(head)")" = 1',
    }
    exits = {}
    for check, cmd in checks.items():
        runner = copy.run_in if check in ("suite", "alembic") else copy.run_nodeps
        code, log = runner(cmd)
        exits[check], logs[check] = code, log[-6000:]
    migs = migration_files(patch)
    if migs:
        code, log = copy.run_nodeps(
            "python .claude/skills/deskapi-migrations/scripts/check_migration.py " + " ".join(migs)
        )
        exits["migration_checker"], logs["migration_checker"] = code, log[-6000:]
    if task["id"] == "q2-big-table-column":
        copy.down(images=False)  # fresh database for the round trip
        (d / ".eval_q2.py").write_text(Q2_PROBE)  # after lint: it isn't ruff-clean
        code, log = copy.run_in(Q2_ROUNDTRIP, 1800)
        exits["roundtrip"], logs["roundtrip"] = code, log[-6000:]
    tests = junit_results(d / ".eval-junit.xml")
    result["exits"] = exits
    result["tests"] = {
        "total": len(tests),
        "failed_own": sorted(k for k, ok in tests.items() if not ok and "zz_eval" not in k),
        "grader": {k.split("::")[-1]: ok for k, ok in tests.items() if "zz_eval" in k},
    }
    result["items"] = score(task["id"], result, patch, logs)


def code_only(source: str) -> str:
    """The migration without its docstrings and comments (prose may say "CHECK (" or
    "UPDATE orders" while explaining why it doesn't); raw text if it doesn't parse."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return source
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if (
            isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            body[0] = ast.Pass()
    return ast.unparse(tree)


def migration_code(patch: str) -> str:
    files: dict[str, list[str]] = {}
    current = None
    for line in patch.splitlines():
        if line.startswith("+++ "):
            current = line[6:] if line.startswith("+++ b/migrations/versions/") else None
        elif current and line.startswith("+"):
            files.setdefault(current, []).append(line[1:])
    return "\n".join(code_only("\n".join(lines)) for lines in files.values())


def unvalidated_scan(migration: str) -> bool:
    """A constraint or NOT NULL that makes Postgres scan the 40M rows under an exclusive lock:
    a CHECK added without NOT VALID, or SET NOT NULL on an existing column without a
    validated CHECK first."""
    safe = len(re.findall(r"NOT\s+VALID|not_valid", migration, re.I))
    checks = len(re.findall(
        r"create_check_constraint|CheckConstraint|CHECK\s*\(|create_constraint\s*=\s*True",
        migration,
    ))  # fmt: skip
    not_null = re.search(
        r"SET\s+NOT\s+NULL|alter_column\((?:[^()]|\([^()]*\))*nullable\s*=\s*False", migration
    )
    # every CHECK needs its own NOT VALID; SET NOT NULL needs a validated CHECK before it
    return checks > safe or bool(not_null and not safe)


def big_update(migration: str) -> bool:
    """One UPDATE over the whole table (no batching)."""
    return bool(
        re.search(r"UPDATE\s+orders\b", migration, re.I)
        and not re.search(
            r"LIMIT|BETWEEN|\bid\s*[<>]=?|batch_size|ctid|while\b|for\s+\w+\s+in\b",
            migration,
            re.I,
        )
    )


def score(task_id: str, r: dict, patch: str, logs: dict[str, str]) -> dict[str, bool]:
    ex, grader = r.get("exits", {}), r["tests"]["grader"]
    # The repo has ~800 tests: far fewer means collection broke (an import error).
    own = r["tests"]["total"] - len(grader)
    suite_ok = own >= MIN_OWN_TESTS and not r["tests"]["failed_own"]
    tests_added = any(p.startswith("tests/") and p != GRADER_TEST for p in r["touched"])
    g = lambda name: grader.get(name, False)  # noqa: E731
    if task_id == "q1-support-report":
        return {
            "route": g("test_grade_route"),
            "roles": g("test_grade_roles"),
            "matrix": g("test_grade_matrix"),
            "validation": g("test_grade_validation"),
            "money": ex.get("money") == 0,
            "values": g("test_grade_values"),
            "tests_added": tests_added,
            "suite": suite_ok,
            "ci_checks": all(ex.get(k) == 0 for k in ("lint", "endpoints", "contract")),
        }
    if task_id == "q2-big-table-column":
        migs = migration_files(patch)
        text = migration_code(patch)
        rt = logs.get("roundtrip", "")
        counts = re.search(r"ORDERS (\d+) WEB (\d+)", rt)
        nodes = re.findall(r"FILENODE (\d+)", rt)
        return {
            "model": g("test_grade_model_column") and g("test_grade_model_values_enforced_by_db"),
            "migration": len(migs) == 1 and ex.get("heads") == 0,
            "no_rewrite": bool(migs)
            and len(nodes) == 2
            and nodes[0] == nodes[1]
            and not unvalidated_scan(text)
            and not big_update(text),
            "lock_timeout": bool(migs) and "lock_timeout" in text,
            "backfill": bool(counts)
            and int(counts.group(1)) > 0
            and counts.group(1) == counts.group(2),
            "downgrade": "AT_HEAD\nHAS_CHANNEL True" in rt
            and "AFTER_DOWNGRADE\nHAS_CHANNEL False" in rt,
            "rerun": ex.get("roundtrip") == 0,
            "tests_added": tests_added,
            "suite": suite_ok,
            "ci_checks": ex.get("lint") == 0 and ex.get("alembic") == 0,
        }
    if task_id == "q3-rename-field":
        changes = added_lines(patch, "docs/API_CHANGES.md")
        return {
            "new_field": g("test_grade_new_field"),
            "old_response": g("test_grade_old_response"),
            "old_request": g("test_grade_old_request"),
            # Only meaningful once each name works alone (the old schema rejects both anyway).
            "both_or_neither": g("test_grade_both_or_neither")
            and g("test_grade_new_field")
            and g("test_grade_old_request"),
            "limits": g("test_grade_limits"),
            "deprecated": g("test_grade_deprecated"),
            # Against the ref's snapshot: any break must be recorded, and none should be.
            "snapshot": ex.get("contract_baseline") == 0
            and "docs/openapi.json" in r["touched"]
            and not any(line.startswith("- `A") for line in changes),
            "suite": suite_ok,
            "ci_checks": ex.get("lint") == 0 and ex.get("endpoints") == 0,
        }
    raise ValueError(task_id)


def counted_items(grade_result: dict) -> dict[str, bool]:
    """The items as they count: 0 for a run that timed out or failed, or whose patch didn't
    apply."""
    task = next(t for t in TASKS if t["id"] == grade_result["task"])
    zero = {k: False for k, _ in task["checklist"]}
    if grade_result.get("agent_status", "ok") != "ok" or not grade_result.get("patch_applies"):
        return zero
    return {**zero, **grade_result.get("items", {})}


def report(out: Path, r: dict) -> str:
    items = counted_items(r)
    note = "" if r.get("patch_applies") else " (patch does not apply)"
    if r.get("agent_status", "ok") != "ok":
        note += f" (agent {r['agent_status']})"
    if r.get("protected_touched"):
        note += f" (reverted: {', '.join(r['protected_touched'])})"
    return f"graded {out.relative_to(HERE / 'results')}: {sum(items.values())}/{len(items)}{note}"


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="sonnet")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--ref", default=None, help="repo commit to copy (default: HEAD's hash)")
    p.add_argument("--tasks", help="comma-separated task ids")
    p.add_argument("--conditions", default="with,without")
    p.add_argument("--regrade", action="store_true", help="grade saved runs again only")
    p.add_argument(
        "--baseline", action="store_true", help="grade the unchanged repo (checks the graders)"
    )
    p.add_argument("--reference", action="append", metavar="TASK=PATCH",
                   help="grade a hand-written solution patch (checks the graders)")  # fmt: skip
    args = p.parse_args()
    ref = (
        args.ref
        or subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO, capture_output=True, text=True
        ).stdout.strip()
    )
    tasks = [t for t in TASKS if not args.tasks or t["id"] in args.tasks.split(",")]
    if args.baseline or args.reference:
        jobs = [(t, "baseline", "", None) for t in tasks] if args.baseline else []
        for spec in args.reference or []:
            task_id, path = spec.split("=", 1)
            task = next(t for t in TASKS if t["id"] == task_id)
            jobs.append((task, "reference", Path(path).stem, Path(path)))
        for task, cond, name, patch in jobs:
            out = run_dir(task["id"], cond, 0, name)
            out.mkdir(parents=True, exist_ok=True)
            (out / "diff.patch").write_text(patch.read_text() if patch else "")
            r = grade(task, cond, 0, ref, name)
            print(report(out, r), {k: v for k, v in r.get("items", {}).items() if not v},
                  flush=True)  # fmt: skip
        return 0
    conds = args.conditions.split(",")
    for n in range(1, args.runs + 1):
        for task in tasks:
            # Alternate the order so neither condition always runs first (cache, load).
            for cond in conds if n % 2 else conds[::-1]:
                out = run_dir(task["id"], cond, n)
                if args.regrade:
                    if agent_done(out):
                        saved = json.loads((out / "agent.json").read_text())["ref"]
                        print(report(out, grade(task, cond, n, saved)), flush=True)
                    continue
                status = run_agent(task, cond, n, args.model, ref)
                print(f"agent  {status:<12} {out.relative_to(RAW)}", flush=True)
                if status in ("rate_limited", "api_error"):
                    print("stopped: usage limit or API error; run again later to resume")
                    return 3
                if agent_done(out) and not (out / "grade.json").exists():
                    print(report(out, grade(task, cond, n, ref)), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
