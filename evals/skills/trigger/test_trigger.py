"""Offline tests for the trigger-eval scripts: parsing, metrics, sanitizing. No claude runs."""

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


runner = _load("trigger_run", HERE / "run.py")
import sanitize  # noqa: E402

s = _load("trigger_summarize", HERE / "summarize.py")


def _stream(tmp: Path, name: str, skills: list[str], is_error: bool = False) -> Path:
    events = [
        {"type": "system", "subtype": "init", "model": "claude-sonnet-5-5",
         "claude_code_version": "2.1.332"},
        {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "Read", "input": {"file_path": "app/main.py"}}]}},
    ]  # fmt: skip
    for skill in skills:
        events.append(
            {
                "type": "assistant",
                "message": {
                    "content": [{"type": "tool_use", "name": "Skill", "input": {"skill": skill}}]
                },
            }  # fmt: skip
        )
    events.append(
        {"type": "result", "subtype": "error_max_turns" if is_error else "success",
         "is_error": is_error, "total_cost_usd": 0.05, "duration_ms": 6000, "num_turns": 3,
         "usage": {"input_tokens": 10, "cache_read_input_tokens": 900, "output_tokens": 20}}
    )  # fmt: skip
    path = tmp / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in events) + "\n")
    return path


def test_parse_collects_skill_calls_in_order_without_repeats(tmp_path):
    calls = ["deskapi-money", "pdf", "deskapi-money", "deskapi-testing"]
    f = _stream(tmp_path, "x__1.jsonl", calls)
    r = s.parse(f)
    assert r["picks"] == ["deskapi-money", "deskapi-testing"]
    assert r["others"] == ["pdf"]
    assert r["tokens"] == 930 and r["ok"] and r["turns"] == 3
    assert r["tools_used"]["Read"] == 1


def test_parse_strips_plugin_namespace(tmp_path):
    f = _stream(tmp_path, "x__1.jsonl", ["project:deskapi-testing"])
    assert s.parse(f)["picks"] == ["deskapi-testing"]


def _run(picks):
    return {"picks": picks, "others": [], "ok": True}


PROMPTS = [
    {"id": "m1", "prompt": "m1 text", "expect": "deskapi-money", "also_ok": []},
    {
        "id": "m2",
        "prompt": "m2 text",
        "expect": "deskapi-money",
        "also_ok": ["deskapi-new-endpoint"],
    },
    {
        "id": "e1",
        "prompt": "e1 text",
        "expect": "deskapi-new-endpoint",
        "also_ok": ["deskapi-money"],
    },
    {
        "id": "t1",
        "prompt": "t1 text",
        "expect": "deskapi-testing",
        "near_miss_for": ["deskapi-money"],
    },
    {"id": "g1", "prompt": "g1 text", "expect": None, "near_miss_for": ["deskapi-money"]},
]


def test_metrics_recall_precision_and_neutral_picks():
    runs = {
        "m1": [_run(["deskapi-money"])] * 3,
        "m2": [_run(["deskapi-money"]), _run([]), _run(["deskapi-new-endpoint"])],
        "e1": [_run(["deskapi-new-endpoint", "deskapi-money"])] * 3,  # also_ok: neutral
        "t1": [_run(["deskapi-money"]), _run(["deskapi-testing"]), _run([])],
        "g1": [_run([])] * 3,
    }
    m = s.metrics(PROMPTS, runs, "deskapi-money")
    assert (m["positives"], m["tp"], m["fp"], m["neutral"]) == (6, 4, 1, 3)
    assert m["recall"] == 4 / 6 and m["precision"] == 4 / 5
    assert (m["near_runs"], m["near_fp"]) == (6, 1)
    assert m["misses"] == [("m2", 2, 3)]
    assert m["false_hits"] == [("t1", 1, 3)]


def test_metrics_without_any_call_has_no_precision():
    m = s.metrics(PROMPTS, {"m1": [_run([])] * 3}, "deskapi-money")
    assert m["recall"] == 0 and m["precision"] is None


def test_summarize_lists_targets_and_misses(tmp_path):
    raw = tmp_path / "raw"
    for i in range(1, 4):
        _stream(raw / "it1" / "sonnet", f"m1__{i}.jsonl", ["deskapi-money"])
        _stream(raw / "it1" / "sonnet", f"m2__{i}.jsonl", [] if i == 1 else ["deskapi-money"])
        _stream(raw / "it1" / "sonnet", f"g1__{i}.jsonl", [], is_error=True)
    text = s.summarize(PROMPTS, s.load_runs(raw))
    assert "## it1 / sonnet" in text
    row = next(line for line in text.splitlines() if line.startswith("| deskapi-money |"))
    assert "| 6 | 83% (5) [" in row and "| 2/2 | 100% |" in row
    assert "deskapi-testing" not in text.split("### Misses")[0]  # not exercised: no row
    assert "miss `deskapi-money` on `m2` (1/3)" in text
    assert "error_max_turns" in text


def test_frontmatter_and_stub():
    text = runner.skill_file("deskapi-money", "Work on money: cents, VAT.")
    meta = runner.frontmatter(text)
    assert meta == {"name": "deskapi-money", "description": "Work on money: cents, VAT."}
    assert "SKILL-CALLED deskapi-money" in text


def test_finished_ok_counts_capped_runs(tmp_path):
    assert runner.finished_ok(_stream(tmp_path, "a__1.jsonl", [], is_error=True))
    half = tmp_path / "b__1.jsonl"
    half.write_text('{"type": "assistant"}\n')
    assert not runner.finished_ok(half)
    assert not runner.finished_ok(tmp_path / "missing.jsonl")


def test_prompt_file_is_well_formed():
    prompts = json.loads((HERE / "prompts.json").read_text())
    ids = [q["id"] for q in prompts]
    assert len(ids) == len(set(ids))
    for q in prompts:
        assert q["expect"] in s.SKILLS + [None], q["id"]
        assert set(q.get("also_ok") or []) <= set(s.SKILLS), q["id"]
        assert q["expect"] not in (q.get("also_ok") or []), q["id"]
    for skill in s.SKILLS:
        assert sum(q["expect"] == skill for q in prompts) >= 15, skill
        hard = [q for q in prompts if skill in (q.get("near_miss_for") or [])
                and skill not in (q.get("also_ok") or []) and q["expect"] != skill]  # fmt: skip
        assert len(hard) >= 10, skill


def test_sanitize_redacts_paths_and_keeps_skill_names(tmp_path):
    base = tmp_path / (sanitize.TEMP_PREFIX + "abc123")
    init = {"type": "system", "subtype": "init", "cwd": f"{base}/deskapi",
            "skills": ["deskapi-money", "pdf", "xlsx"], "plugins": [{"name": "p"}],
            "mcp_servers": [], "apiKeySource": "none", "tools": ["Read", "mcp__x__y"]}  # fmt: skip
    text = json.dumps(init) + "\n" + json.dumps({"type": "rate_limit_event"}) + "\n"
    clean = sanitize.sanitize_stream(sanitize.redact_base(text, base))
    event = json.loads(clean.splitlines()[0])
    assert event["cwd"] == "$EVAL_TMP/deskapi"
    assert event["test_skills"] == ["deskapi-money"] and event["other_skills_count"] == 2
    assert "apiKeySource" not in event and event["tools"] == ["Read"]
    assert len(clean.splitlines()) == 1
    assert sanitize.leaks(clean) == []


def test_leak_check_allows_synthetic_addresses_only():
    assert sanitize.leaks("customer matrix@example.com, eval@example.com") == []
    assert sanitize.leaks("someone@gmail.com") == ["someone@gmail.com"]
    assert sanitize.leaks("/Users/someone/x") == ["/Users/"]


def test_finished_ok_retries_api_errors(tmp_path):
    f = tmp_path / "c__1.jsonl"
    f.write_text(json.dumps({"type": "result", "is_error": True, "api_error_status": 429}) + "\n")
    assert not runner.finished_ok(f)


def test_leak_check_ignores_code_and_synthetic_addresses():
    for text in (
        r"x \n@router.get(",
        "test_api.py-282-@pytest.mark.parametrize",
        "ana.silva@deskapi.example",
        "Jane@Example.com",
    ):
        assert sanitize.leaks(text) == [], text
    assert sanitize.leaks("a.b@company.io") == ["a.b@company.io"]


def test_wilson_interval():
    lo, hi = s.wilson(45, 45)
    assert hi == 1.0 and 0.92 < lo < 0.93
    assert s.wilson(0, 0) is None
