"""Summarise trigger-eval raw runs into results/summary.md. No LLM involved.

Refuses to write a summary if the raw data fails the leak check.

Per skill S, over every run of every prompt (3 runs per prompt):
- recall    = runs of S's prompts (expect == S) in which S was called / runs of S's prompts
- precision = those runs / all runs in which S was called, leaving out runs of prompts that
              list S in `also_ok` (a reasonable extra pick: neither right nor wrong)
- strict precision = the same, but an `also_ok` pick counts as a false trigger
- prompts >=2/3 = S's prompts on which S was called in at least 2 of the 3 runs (the 3 runs
              of one prompt are not independent: this is the per-prompt view)
- [95% CI] = Wilson score interval of the run-level recall (treats runs as independent, so
              it is too narrow rather than too wide)
- near-miss false triggers = runs of prompts that list S in `near_miss_for` (and not in
              also_ok) in which S was called / those runs
Sections named heldout-<iteration> ran heldout.json, a second prompt set written after it2
to check the it2 changes on prompts they were not tuned on; heldout2-<iteration> ran
heldout2.json, a third set written after it3 for the same check on it3.
"Called" = S appears among the Skill tool calls of the run, at any point.

Targets (task B.1): recall >= 80 %, precision >= 90 %.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from sanitize import check  # noqa: E402

RAW = HERE / "results" / "raw"
PROMPTS = HERE / "prompts.json"
ITERATIONS = HERE / "iterations"
SKILLS = [
    "deskapi-testing",
    "deskapi-migrations",
    "deskapi-money",
    "deskapi-new-endpoint",
    "deskapi-api-contract",
]
RECALL_TARGET, PRECISION_TARGET = 0.80, 0.90


def parse(path: Path) -> dict:
    run = {"picks": [], "others": [], "ok": False, "subtype": None, "cost": 0.0,
           "tokens": 0, "duration_ms": 0, "turns": 0, "model": None, "version": None,
           "tools_used": Counter()}  # fmt: skip
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        e = json.loads(line)
        if e.get("type") == "system" and e.get("subtype") == "init":
            run["model"], run["version"] = e.get("model"), e.get("claude_code_version")
        elif e.get("type") == "assistant":
            for block in e.get("message", {}).get("content", []) or []:
                if not (isinstance(block, dict) and block.get("type") == "tool_use"):
                    continue
                run["tools_used"][block.get("name")] += 1
                if block.get("name") == "Skill":
                    name = str(block.get("input", {}).get("skill", "?")).split(":")[-1]
                    bucket = run["picks"] if name in SKILLS else run["others"]
                    if name not in bucket:
                        bucket.append(name)
        elif e.get("type") == "result":
            run["ok"] = e.get("is_error") is False
            run["subtype"] = e.get("subtype")
            run["cost"] = e.get("total_cost_usd") or 0.0
            run["duration_ms"] = e.get("duration_ms") or 0
            run["turns"] = e.get("num_turns") or 0
            u = e.get("usage") or {}
            run["tokens"] = sum(
                u.get(k) or 0
                for k in (
                    "input_tokens",
                    "cache_creation_input_tokens",
                    "cache_read_input_tokens",
                    "output_tokens",
                )
            )
    return run


def load_runs(raw: Path = RAW) -> dict[tuple[str, str], dict[str, list[dict]]]:
    """(iteration, model) -> prompt id -> [run, ...]"""
    out: dict[tuple[str, str], dict[str, list[dict]]] = defaultdict(lambda: defaultdict(list))
    for f in sorted(raw.glob("*/*/*.jsonl")):
        prompt_id, _, _n = f.stem.rpartition("__")
        out[(f.parent.parent.name, f.parent.name)][prompt_id].append(parse(f))
    return out


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """95 % Wilson score interval for k successes in n trials."""
    if n == 0:
        return None
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5 / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def metrics(prompts: list[dict], runs: dict[str, list[dict]], skill: str) -> dict:
    tp = pos = fp = near = near_fp = neutral = 0
    pos_prompts = pos_prompts_hit = 0
    misses, false_hits = [], []
    for q in prompts:
        rs = runs.get(q["id"], [])
        called = sum(skill in r["picks"] for r in rs)
        if q.get("expect") == skill:
            pos += len(rs)
            tp += called
            if rs:
                pos_prompts += 1
                pos_prompts_hit += called * 3 >= len(rs) * 2  # at least 2 of 3 runs
            if called < len(rs):
                misses.append((q["id"], len(rs) - called, len(rs)))
            continue
        if skill in (q.get("also_ok") or []):
            neutral += called
            continue
        fp += called
        if called:
            false_hits.append((q["id"], called, len(rs)))
        if skill in (q.get("near_miss_for") or []):
            near += len(rs)
            near_fp += called
    return {
        "positives": pos,
        "tp": tp,
        "fp": fp,
        "neutral": neutral,
        "recall": tp / pos if pos else None,
        "recall_ci": wilson(tp, pos),
        "precision": tp / (tp + fp) if tp + fp else None,
        "strict_precision": tp / (tp + fp + neutral) if tp + fp + neutral else None,
        "prompt_recall": (pos_prompts_hit, pos_prompts),
        "near_runs": near,
        "near_fp": near_fp,
        "misses": misses,
        "false_hits": false_hits,
    }


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{100 * x:.0f}%"


def ci(interval: tuple[float, float] | None) -> str:
    return "" if interval is None else f" [{100 * interval[0]:.0f}–{100 * interval[1]:.0f}]"


def outcome(run: dict) -> str:
    names = [p.removeprefix("deskapi-") for p in run["picks"]] + [f"({o})" for o in run["others"]]
    return "+".join(names) or "none"


def summarize(prompts: list[dict], all_runs: dict) -> str:
    out = ["# Trigger eval results", "", __doc__.split("\n\n", 1)[1].strip(), ""]
    by_prompt = {q["id"]: q for q in prompts}
    overview = []
    for (iteration, model), runs in sorted(all_runs.items()):
        flat = [r for rs in runs.values() for r in rs]
        models = sorted({str(r["model"]) for r in flat})
        versions = sorted({str(r["version"]) for r in flat})
        not_ok = Counter(r["subtype"] for r in flat if not r["ok"])
        cost = sum(r["cost"] for r in flat)
        tokens = sum(r["tokens"] for r in flat)
        minutes = sum(r["duration_ms"] for r in flat) / 60000
        desc_file = ITERATIONS / f"{re.sub(r'^heldout\d*-', '', iteration)}.json"
        ref = json.loads(desc_file.read_text())["ref"] if desc_file.exists() else "?"
        out += [
            f"## {iteration} / {model}",
            "",
            f"- Model: {', '.join(models)}; Claude Code {', '.join(versions)}; descriptions: "
            f"`iterations/{iteration}.json` (from `{ref}`)",
            f"- Runs: {len(flat)} over {len(runs)} prompts; not ending normally: "
            f"{dict(not_ok) or 0}",
            f"- Tokens (input incl. cache + output): {tokens:,}; time: {minutes:.1f} min of "
            f"session time; estimated API-equivalent cost: ${cost:.2f}",
            "",
            "| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict "
            "precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | "
            "Targets |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for skill in SKILLS:
            m = metrics(prompts, runs, skill)
            met = (m["recall"] or 0) >= RECALL_TARGET and (
                m["precision"] is None or m["precision"] >= PRECISION_TARGET
            )
            if not m["positives"] and not m["tp"] + m["fp"]:
                continue  # skill not exercised by this prompt set
            hit, total = m["prompt_recall"]
            out.append(
                f"| {skill} | {m['positives']} | {pct(m['recall'])} ({m['tp']})"
                f"{ci(m['recall_ci'])} | {hit}/{total} | {pct(m['precision'])} | "
                f"{pct(m['strict_precision'])} | {m['fp']} | {m['near_fp']}/{m['near_runs']} | "
                f"{m['neutral']} | {'met' if met else '**not met**'} |"
            )
            overview.append((iteration, model, skill, m))
        negatives = [q for q in prompts if q.get("expect") is None]
        neg_runs = [r for q in negatives for r in runs.get(q["id"], [])]
        neg_hits = sum(
            any(p not in (q.get("also_ok") or []) for p in r["picks"])
            for q in negatives
            for r in runs.get(q["id"], [])
        )
        out += [
            "",
            f"Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` "
            f"was called in {neg_hits} of {len(neg_runs)} runs.",
            "",
            "### Misses and false triggers",
            "",
        ]
        for skill in SKILLS:
            m = metrics(prompts, runs, skill)
            for pid, k, n in m["misses"]:
                got = Counter(outcome(r) for r in runs[pid])
                out.append(
                    f"- miss `{skill}` on `{pid}` ({k}/{n}): {by_prompt[pid]['prompt']!r} → "
                    + ", ".join(f"{o} ×{c}" for o, c in got.most_common())
                )
            for pid, k, n in m["false_hits"]:
                out.append(
                    f"- false `{skill}` on `{pid}` ({k}/{n}, expect "
                    f"{by_prompt[pid].get('expect')}): {by_prompt[pid]['prompt']!r}"
                )
        out += ["", "### Every prompt", "", "| Prompt | Expect | Runs |", "|---|---|---|"]
        for q in prompts:
            if q["id"] not in runs:
                continue
            got = Counter(outcome(r) for r in runs.get(q["id"], []))
            cell = ", ".join(f"{o} ×{c}" for o, c in got.most_common()) or "(not run)"
            out.append(f"| `{q['id']}` | {q.get('expect') or '—'} | {cell} |")
        out.append("")

    if len({(i, m) for i, m, _, _ in overview}) > 1:
        out += ["## Iterations compared", "", "| Iteration / model | Skill | Recall | Precision |"]
        out += ["|---|---|---|---|"]
        for iteration, model, skill, m in overview:
            out.append(
                f"| {iteration} / {model} | {skill} | {pct(m['recall'])} | {pct(m['precision'])} |"
            )
        out.append("")
    return "\n".join(out)


def main() -> int:
    if check(RAW):
        print("refusing to summarise: raw data leaks (see above)", file=sys.stderr)
        return 1
    prompts = json.loads(PROMPTS.read_text(encoding="utf-8"))
    for extra in ("heldout.json", "heldout2.json"):
        prompts += json.loads((HERE / extra).read_text(encoding="utf-8"))
    text = summarize(prompts, load_runs())
    (HERE / "results" / "summary.md").write_text(text, encoding="utf-8")
    print("wrote results/summary.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
