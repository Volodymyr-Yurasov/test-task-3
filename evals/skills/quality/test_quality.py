"""Offline tests for the quality-eval scripts: patch parsing, scoring, summary. No claude
runs, no Docker."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


q = _load("quality_run", HERE / "run.py")
qs = _load("quality_summarize", HERE / "summarize.py")

PATCH = """diff --git a/tests/test_permissions_matrix.py b/tests/test_permissions_matrix.py
--- a/tests/test_permissions_matrix.py
+++ b/tests/test_permissions_matrix.py
@@ -1,1 +1,2 @@
+    Call("GET", "/api/v1/reports/support-agents", INSIGHT, 200, _static("/x")),
diff --git a/migrations/versions/0007_channel.py b/migrations/versions/0007_channel.py
new file mode 100644
--- /dev/null
+++ b/migrations/versions/0007_channel.py
@@ -0,0 +1,3 @@
+op.execute("SET LOCAL lock_timeout = '3s'")
+op.add_column("orders", sa.Column("channel", sa.String(16), server_default="web"))
"""


ROUNDTRIP_OK = (
    "AT_HEAD\nHAS_CHANNEL True\nAFTER_DOWNGRADE\nHAS_CHANNEL False\nFILENODE 16400\n"
    "AFTER_UPGRADE\nFILENODE 16400\nORDERS 30 WEB 30\n"
)


def test_touched_and_added_lines():
    assert q.touched(PATCH) == ["migrations/versions/0007_channel.py",
                                "tests/test_permissions_matrix.py"]  # fmt: skip
    assert q.migration_files(PATCH) == ["migrations/versions/0007_channel.py"]
    lines = q.added_lines(PATCH, "tests/test_permissions_matrix.py")
    assert len(lines) == 1 and "support-agents" in lines[0]


def _result(grader: dict, exits: dict, touched: list[str], failed_own=()) -> dict:
    return {
        "exits": exits,
        "touched": touched,
        "tests": {"total": 900, "failed_own": list(failed_own), "grader": grader},
    }


def test_score_q1_all_good():
    grader = {f"test_grade_{k}": True for k in ("route", "roles", "matrix", "validation", "values")}
    exits = {"money": 0, "lint": 0, "endpoints": 0, "contract": 0}
    r = _result(
        grader, exits, ["tests/test_reports_support.py", "tests/test_permissions_matrix.py"]
    )
    items = q.score("q1-support-report", r, PATCH, {})
    assert all(items.values()), items
    assert set(items) == {k for k, _ in q.TASKS[0]["checklist"]}


def test_score_suite_needs_the_whole_suite_collected():
    r = _result({"test_grade_route": False}, {}, [])
    r["tests"]["total"] = 1  # only the grader: collection broke
    assert not q.score("q1-support-report", r, "", {})["suite"]


def test_score_q3_both_or_neither_needs_both_names_working():
    r = _result({"test_grade_both_or_neither": True}, {}, [])
    assert not q.score("q3-rename-field", r, "", {})["both_or_neither"]


def test_score_q2_downgrade_needs_the_column_at_head():
    r = _result({}, {}, [])
    logs = {"roundtrip": "AT_HEAD\nHAS_CHANNEL False\nAFTER_DOWNGRADE\nHAS_CHANNEL False\n"}
    assert not q.score("q2-big-table-column", r, "", logs)["downgrade"]


def test_score_q1_suite_failure_and_no_tests():
    r = _result({}, {"money": 1}, [q.GRADER_TEST], failed_own=["tests/x::test_y"])
    items = q.score("q1-support-report", r, "", {})
    assert not items["suite"] and not items["tests_added"] and not items["money"]
    assert not items["matrix"]


def test_score_q2_roundtrip_and_static():
    grader = {"test_grade_model_column": True, "test_grade_model_values_enforced_by_db": True}
    exits = {"alembic": 0, "heads": 0, "roundtrip": 0, "lint": 0}
    logs = {"roundtrip": ROUNDTRIP_OK}
    r = _result(grader, exits, ["migrations/versions/0007_channel.py", "tests/test_m.py"])
    items = q.score("q2-big-table-column", r, PATCH, logs)
    assert all(items.values()), items
    bad = PATCH + "+op.execute(\"UPDATE orders SET channel = 'web'\")\n"
    assert not q.score("q2-big-table-column", r, bad, logs)["no_rewrite"]
    half = {"roundtrip": "AFTER_DOWNGRADE\nHAS_CHANNEL True\nORDERS 30 WEB 12\n"}
    items = q.score("q2-big-table-column", r, PATCH, half)
    assert not items["backfill"] and not items["downgrade"]
    rewrite = {
        "roundtrip": ROUNDTRIP_OK.replace("FILENODE 16400\nORDERS", "FILENODE 16999\nORDERS")
    }
    assert not q.score("q2-big-table-column", r, PATCH, rewrite)["no_rewrite"]
    no_timeout = PATCH.replace("lock_timeout", "statement_timeout")
    items = q.score("q2-big-table-column", r, no_timeout, logs)
    assert not items["lock_timeout"] and items["no_rewrite"]


def test_score_q3_recorded_break_fails_snapshot():
    grader = {f"test_grade_{k}": True for k in
              ("new_field", "old_response", "old_request", "both_or_neither", "limits",
               "deprecated")}  # fmt: skip
    exits = {"contract_baseline": 0, "lint": 0, "endpoints": 0}
    r = _result(grader, exits, ["docs/openapi.json"])
    assert all(q.score("q3-rename-field", r, "", {}).values())
    patch = "+++ b/docs/API_CHANGES.md\n+- `A140 GET /api/v1/orders 200 .customer_name`: x\n"
    assert not q.score("q3-rename-field", r, patch, {})["snapshot"]


def test_junit_results(tmp_path):
    xml = tmp_path / "j.xml"
    xml.write_text(
        '<testsuites><testsuite><testcase classname="tests.test_a" name="test_ok"/>'
        '<testcase classname="tests.test_zz_eval_grader" name="test_grade_route">'
        "<failure>x</failure></testcase></testsuite></testsuites>"
    )
    assert q.junit_results(xml) == {
        "tests.test_a::test_ok": True,
        "tests.test_zz_eval_grader::test_grade_route": False,
    }
    assert q.junit_results(tmp_path / "missing.xml") == {}


def test_ports_are_unique_and_away_from_dev_ports():
    seen = set()
    for t in q.TASKS:
        for c in q.CONDITIONS:
            for n in range(1, 6):
                for phase in ("agent", "grade"):
                    pair = q.ports(t["id"], c, n, phase)
                    assert pair not in seen
                    seen.add(pair)
    assert all(db >= 15400 and api >= 18400 for db, api in seen)


def test_summary_from_saved_runs(tmp_path):
    d = tmp_path / "q1-support-report" / "with" / "1"
    d.mkdir(parents=True)
    items = {k: True for k, _ in q.TASKS[0]["checklist"]}
    (d / "grade.json").write_text(json.dumps(
        {"task": "q1-support-report", "condition": "with", "run": 1, "items": items,
         "agent_status": "ok", "patch_applies": True}))  # fmt: skip
    (d / "agent.json").write_text(json.dumps({"wall_seconds": 600, "status": "ok"}))
    t = tmp_path / "q1-support-report" / "without" / "1"
    t.mkdir(parents=True)
    (t / "grade.json").write_text(json.dumps(
        {"task": "q1-support-report", "condition": "without", "run": 1, "items": items,
         "agent_status": "timeout", "patch_applies": True}))  # fmt: skip
    (t / "agent.json").write_text(json.dumps({"wall_seconds": 3600, "status": "timeout"}))
    (t / "stream.jsonl").write_text("")
    events = [
        {"type": "system", "subtype": "init", "model": "claude-sonnet-5-5",
         "claude_code_version": "2.1.332"},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "deskapi-new-endpoint"}}]}},
        {"type": "result", "subtype": "success", "duration_ms": 500000, "num_turns": 40,
         "total_cost_usd": 2.5, "usage": {"input_tokens": 100, "output_tokens": 9000}},
    ]  # fmt: skip
    (d / "stream.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")
    text = qs.summarize(qs.load(tmp_path))
    assert "| q1-support-report | with | 1/1 | 9.0/9 (9) | 7.0/7 | 10.0 min | 40 |" in text
    assert "new-endpoint 1/1" in text
    assert "| q1-support-report | without | 0/1 | 0.0/9 (0) | 0.0/7 |" in text


def test_touched_includes_deleted_and_protected():
    patch = (
        "diff --git a/Makefile b/Makefile\ndeleted file mode 100644\n--- a/Makefile\n"
        "+++ /dev/null\ndiff --git a/.claude/skills/x/SKILL.md b/.claude/skills/x/SKILL.md\n"
        "diff --git a/app/x.py b/app/x.py\n"
    )
    assert q.touched(patch) == [".claude/skills/x/SKILL.md", "Makefile", "app/x.py"]
    assert q.protected_touched(patch) == [".claude/skills/x/SKILL.md", "Makefile"]


def test_unvalidated_scan():
    safe = (
        'op.add_column("orders", sa.Column("channel", sa.String(16), nullable=False, '
        'server_default="web"))\n'
        "op.execute(\"ALTER TABLE orders ADD CONSTRAINT ck CHECK (channel IN ('web')) "
        'NOT VALID")\nop.execute("ALTER TABLE orders VALIDATE CONSTRAINT ck")'
    )
    assert not q.unvalidated_scan(safe)
    assert q.unvalidated_scan('op.create_check_constraint("ck", "orders", "channel IN (\'web\')")')
    assert q.unvalidated_scan(
        'op.alter_column("orders", "channel", existing_type=sa.String(16), nullable=False)'
    )
    assert q.unvalidated_scan('op.execute("ALTER TABLE orders ALTER channel SET NOT NULL")')
    plain = 'op.add_column("orders", sa.Column("channel", sa.String(16), nullable=False))'
    assert not q.unvalidated_scan(plain)


def test_big_update():
    assert q.big_update("op.execute(\"UPDATE orders SET channel = 'web'\")")
    batched = (
        "while True:\n    n = conn.execute(text(\"UPDATE orders SET channel = 'web' WHERE id IN "
        '(SELECT id FROM orders WHERE channel IS NULL LIMIT 10000)")).rowcount'
    )
    assert not q.big_update(batched)
    assert not q.big_update('op.add_column("orders", sa.Column("channel", sa.String(16)))')


def test_counted_items_zero_for_failed_runs():
    items = {k: True for k, _ in q.TASKS[0]["checklist"]}
    ok = {"task": "q1-support-report", "agent_status": "ok", "patch_applies": True,
          "items": items}  # fmt: skip
    assert all(q.counted_items(ok).values())
    for bad in ({"agent_status": "timeout"}, {"patch_applies": False}):
        assert not any(q.counted_items({**ok, **bad}).values())
    # a run whose patch didn't apply has no items at all: still the full checklist, all 0
    assert len(q.counted_items({"task": "q1-support-report", "patch_applies": False})) == 9


def test_strip_eval_notes():
    plan = (
        "## 7. Deliberately left out\n\nThese are the quality-eval tasks for the skills:\n"
        "- a support-staff report endpoint (`deskapi-new-endpoint` eval);\n\n## 8. Milestones\n"
        "add `(paid_at)` CONCURRENTLY if slow (don't pre-empt the §7\n  large-table migration "
        "eval).\n"
    )
    out = q.strip_eval_notes(plan)
    assert "eval" not in out and "support-staff" not in out
    assert "## 8. Milestones" in out and "CONCURRENTLY if slow." in out


def test_strip_eval_notes_matches_the_real_plan():
    plan = (q.REPO / "docs" / "PLAN.md").read_text(encoding="utf-8")
    out = q.strip_eval_notes(plan)
    assert "quality-eval" not in out and "migration eval" not in out


def test_stream_status():
    init = json.dumps({"type": "system", "subtype": "init", "model": "claude-sonnet-5-5",
                       "claude_code_version": "2.1.332"})  # fmt: skip
    ok = init + "\n" + json.dumps({"type": "result", "subtype": "success"})
    assert q.stream_status(ok, False) == ("ok", {
        "model": "claude-sonnet-5-5", "claude_code_version": "2.1.332",
        "result_subtype": "success"})  # fmt: skip
    limited = init + "\n" + json.dumps({"type": "result", "api_error_status": 429})
    assert q.stream_status(limited, False)[0] == "rate_limited"
    assert q.stream_status(init, False)[0] == "failed"
    assert q.stream_status(ok, True)[0] == "timeout"


def test_agent_copy_settings_hook_and_denies(tmp_path, monkeypatch):
    monkeypatch.setattr(q.tempfile, "mkdtemp", lambda prefix: str(tmp_path / "base"))
    (tmp_path / "base").mkdir()
    copy = q.Copy("skilleval-q1-with-1-agent", 15999, 18999)
    guard = copy.base / "eval_guard.py"
    q.make_copy(copy, "HEAD", True, guard)
    settings = json.loads((copy.dir / ".claude" / "settings.json").read_text())
    command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert str(guard) in command and not str(guard).startswith(str(copy.dir))
    assert "Edit(./.claude/**)" in settings["permissions"]["deny"]
    assert not (copy.dir / "evals").exists() and not (copy.dir / "research").exists()
    env = (copy.dir / ".env").read_text()
    assert "COMPOSE_PROJECT_NAME=skilleval-q1-with-1-agent" in env and "DB_HOST_PORT=15999" in env
    assert copy.env["COMPOSE_PROJECT_NAME"] == copy.dir.name


def test_migration_code_ignores_prose():
    patch = (
        "+++ b/migrations/versions/0007_x.py\n"
        '+"""Add channel. No CHECK (and no UPDATE orders) is needed."""\n'
        "+def upgrade():\n"
        '+    """No CHECK (here either)."""\n'
        "+    # CHECK ( in a comment\n"
        '+    op.execute("ALTER TABLE orders ADD COLUMN channel order_channel NOT NULL '
        "DEFAULT 'web'\")\n"
    )
    code = q.migration_code(patch)
    assert "CHECK" not in code and "ADD COLUMN channel" in code
    assert not q.unvalidated_scan(code)


def test_unvalidated_scan_needs_not_valid_per_check():
    two = (
        'op.execute("ALTER TABLE orders ADD CONSTRAINT a CHECK (x) NOT VALID")\n'
        'op.execute("ALTER TABLE orders ADD CONSTRAINT b CHECK (y)")'
    )
    assert q.unvalidated_scan(two)
