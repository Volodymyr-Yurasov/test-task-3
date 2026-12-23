"""Summarise quality-eval runs into results/summary.md. No LLM involved.

Per task and condition: checklist items passed (mean over runs and per item), the same
without the skill-specific items (those that need the skills' scripts or a convention only
a skill states, see each task), session
time, turns, tokens, estimated cost, and which DeskAPI skills the agent called.
A run that timed out or failed, or whose patch doesn't apply, counts with every item at 0;
"Runs" shows completed/attempted. Runs stopped by a usage limit are not attempts (they are
re-run). Refuses to write if the raw data fails the leak check.
"""

from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from sanitize import check  # noqa: E402

RAW = HERE / "results" / "raw"
TASKS = json.loads((HERE / "tasks.json").read_text(encoding="utf-8"))


def session(stream: Path) -> dict:
    s = {"skills": [], "duration_s": 0.0, "turns": 0, "tokens": 0, "cost": 0.0, "model": None,
         "version": None, "subtype": None}  # fmt: skip
    for line in stream.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("type") == "system" and e.get("subtype") == "init":
            s["model"], s["version"] = e.get("model"), e.get("claude_code_version")
        elif e.get("type") == "assistant":
            for b in e.get("message", {}).get("content", []) or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Skill":
                    name = str(b.get("input", {}).get("skill", "?")).split(":")[-1]
                    if name not in s["skills"]:
                        s["skills"].append(name)
        elif e.get("type") == "result":
            u = e.get("usage") or {}
            s["tokens"] = sum(
                u.get(k) or 0
                for k in (
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                    "output_tokens",
                )
            )
            s["output_tokens"] = u.get("output_tokens") or 0
            s["duration_s"] = (e.get("duration_ms") or 0) / 1000
            s["turns"] = e.get("num_turns") or 0
            s["cost"] = e.get("total_cost_usd") or 0.0
            s["subtype"] = e.get("subtype")
    return s


def counted(g: dict, task: dict) -> dict[str, bool]:
    zero = {k: False for k, _ in task["checklist"]}
    if g.get("agent_status", "ok") != "ok" or not g.get("patch_applies", True):
        return zero
    return {**zero, **g.get("items", {})}


def load(raw: Path = RAW) -> list[dict]:
    runs = []
    for grade in sorted(raw.glob("*/*/*/grade.json")):
        d = grade.parent
        g = json.loads(grade.read_text())
        task = next(t for t in TASKS if t["id"] == g["task"])
        s = session(d / "stream.jsonl")
        agent = json.loads((d / "agent.json").read_text())
        runs.append({**g, **s, "items": counted(g, task), "wall_s": agent.get("wall_seconds", 0),
                     "status": agent.get("status", "ok"),
                     "started_at": agent.get("started_at")})  # fmt: skip
    return runs


def mean(xs: list[float]) -> float:
    return statistics.mean(xs) if xs else 0.0


def summarize(runs: list[dict]) -> str:
    out = ["# Quality eval results", "", __doc__.split("\n\n", 1)[1].strip(), ""]
    models = sorted({str(r["model"]) for r in runs})
    versions = sorted({str(r["version"]) for r in runs})
    dates = sorted(str(r["started_at"])[:10] for r in runs if r.get("started_at"))
    span = f"{dates[0]} to {dates[-1]}" if dates else "?"
    out += [f"Model: {', '.join(models)}; Claude Code {', '.join(versions)}; runs: {len(runs)}; "
            f"dates (UTC): {span}", ""]  # fmt: skip
    out += [
        "| Task | Condition | Runs (completed/attempted) | Checklist (mean) | "
        "Without skill-specific items | Time, wall (mean) | Turns | Tokens (mean) | "
        "Output tokens | Cost (mean) | DeskAPI skills called |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for task in TASKS:
        for cond in ("with", "without"):
            rs = [r for r in runs if r["task"] == task["id"] and r["condition"] == cond]
            if not rs:
                continue
            n_items = len(task["checklist"])
            tooling = set(task.get("tooling", []))
            scores = [sum(r["items"].values()) for r in rs]
            core = [sum(v for k, v in r["items"].items() if k not in tooling) for r in rs]
            done = sum(r["status"] == "ok" for r in rs)
            skills = Counter(s for r in rs for s in r["skills"])
            out.append(
                f"| {task['id']} | {cond} | {done}/{len(rs)} | {mean(scores):.1f}/{n_items} "
                f"({', '.join(map(str, scores))}) | {mean(core):.1f}/{n_items - len(tooling)} "
                f"| {mean([r['wall_s'] for r in rs]) / 60:.1f} "
                f"min | {mean([r['turns'] for r in rs]):.0f} | "
                f"{mean([r['tokens'] for r in rs]) / 1e6:.2f} M | "
                f"{mean([r.get('output_tokens', 0) for r in rs]) / 1e3:.1f} k | "
                f"${mean([r['cost'] for r in rs]):.2f} | "
                + (
                    ", ".join(
                        f"{k.removeprefix('deskapi-')} {v}/{len(rs)}"
                        for k, v in skills.most_common()
                    )
                    or "none"
                )  # fmt: skip
                + " |"
            )
    out.append("")
    for task in TASKS:
        rs = {c: [r for r in runs if r["task"] == task["id"] and r["condition"] == c]
              for c in ("with", "without")}  # fmt: skip
        if not any(rs.values()):
            continue
        out += [f"## {task['id']}", "", f"> {task['prompt']}", ""]
        if task.get("tooling"):
            out += [
                f"Skill-specific items ({', '.join(task['tooling'])}): {task['tooling_note']}.",
                "",
            ]
        out += ["| Item | What is checked | with | without |", "|---|---|---|---|"]
        for key, what in task["checklist"]:
            cells = []
            for c in ("with", "without"):
                cells.append(f"{sum(r['items'].get(key, False) for r in rs[c])}/{len(rs[c])}")
            out.append(f"| {key} | {what} | {cells[0]} | {cells[1]} |")
        out.append("")
    return "\n".join(out)


def main() -> int:
    if check(RAW):
        print("refusing to summarise: raw data leaks (see above)", file=sys.stderr)
        return 1
    (HERE / "results" / "summary.md").write_text(summarize(load()), encoding="utf-8")
    print("wrote results/summary.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
