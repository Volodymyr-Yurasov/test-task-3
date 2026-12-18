"""Summarise E3 raw runs into results/summary.md (no LLM involved).

Runs the leak check from sanitize.py first and refuses to write a summary if raw data leaks.

  context  parses the `/context` table (Claude Code's estimate, in thousands of tokens)
  call     input tokens of the first API request: input + cache creation + cache read. This is
           what the model received, however much of it was cached.
  task     tools called, whether ToolSearch was used, turns, tokens and cost per run
"""

import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from run import TASKS
from sanitize import check

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"
MODES = ["unset", "false", "auto"]


def events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def init_of(evs: list[dict]) -> dict:
    return next((e for e in evs if e.get("subtype") == "init"), {})


def requests(evs: list[dict]) -> list[dict]:
    """Usage of each real API request, once per message id (a message spans several events)."""
    seen, out = set(), []
    for e in evs:
        msg = e.get("message", {}) if e.get("type") == "assistant" else {}
        if msg.get("model", "<synthetic>") == "<synthetic>" or msg.get("id") in seen:
            continue
        seen.add(msg.get("id"))
        u = msg.get("usage", {})
        total_in = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens"))  # fmt: skip
        out.append({"in": total_in, "out": u.get("output_tokens") or 0})
    return out


def tool_calls(evs: list[dict]) -> list[tuple[str, dict]]:
    """(name, input) of every tool call, once per tool_use id."""
    seen, out = set(), []
    for e in evs:
        if e.get("type") != "assistant":
            continue
        for b in e["message"].get("content", []):
            if b.get("type") == "tool_use" and b.get("id") not in seen:
                seen.add(b.get("id"))
                out.append((b["name"], b.get("input") or {}))
    return out


def result_of(evs: list[dict]) -> dict:
    return next((e for e in reversed(evs) if e.get("type") == "result"), {})


def parse_context(text: str) -> dict:
    """'| MCP tools (deferred) | 8.8k | 0.9% |' -> {'MCP tools (deferred)': 8.8}"""
    rows = {}
    for name, value in re.findall(r"^\| ([^|]+?) \| ([\d.]+)k? \| [\d.]+% \|$", text, re.M):
        rows[name] = float(value)
    m = re.search(r"\*\*Tokens:\*\* ([\d.]+)k", text)
    rows["Total"] = float(m.group(1)) if m else None
    rows["mcp_tool_rows"] = len(re.findall(r"^\| mcp__deskapi__", text, re.M))
    return rows


def key(path: Path) -> tuple[str, int, str, int]:
    mode, tools, prompt, n = path.stem.split("__")
    return mode, int(tools), prompt, int(n)


def rng(values: list[float]) -> str:
    if not values:
        return "—"
    lo, hi = min(values), max(values)
    mid = statistics.mean(values)
    return f"{mid:,.0f}" if lo == hi else f"{mid:,.0f} ({lo:,.0f}–{hi:,.0f})"


def main() -> int:
    if check():
        print("refusing to summarise: raw data leaks (see above)", file=sys.stderr)
        return 1
    out = ["# E3 results", ""]
    models, versions, cost, n_runs, failed = set(), set(), 0.0, 0, 0
    for f in sorted(RAW.glob("*/*.jsonl")):
        evs = events(f)
        i, r = init_of(evs), result_of(evs)
        models.add(i.get("model"))
        versions.add(i.get("claude_code_version"))
        cost += r.get("total_cost_usd") or 0
        n_runs += 1
        failed += r.get("is_error") is not False
    out += [
        f"Model: {', '.join(sorted(map(str, models)))}. Claude Code: "
        f"{', '.join(sorted(map(str, versions)))}. Runs: {n_runs} ({failed} not successful). "
        f"Estimated API-equivalent cost (total_cost_usd): ${cost:.4f}.",
        "",
    ]

    # A. /context
    ctx = defaultdict(list)
    for f in sorted((RAW / "context").glob("*.jsonl")):
        mode, tools, _, _ = key(f)
        ctx[(mode, tools)].append(parse_context(result_of(events(f)).get("result", "")))
    cols = ["Total", "MCP tools", "MCP tools (deferred)", "System tools",
            "System tools (deferred)"]  # fmt: skip
    out += ["## A. `/context` estimate (thousands of tokens)", ""]
    out += ["| ENABLE_TOOL_SEARCH | Tools | " + " | ".join(cols) + " | Same in every run |"]
    out += ["|---|---|" + "---|" * len(cols) + "---|"]
    for mode in MODES:
        for tools in sorted({t for m, t in ctx if m == mode}):
            rs = ctx[(mode, tools)]
            same = all(r == rs[0] for r in rs)
            cells = [f"{rs[0].get(c):g}" if rs[0].get(c) is not None else "—" for c in cols]
            out.append(f"| {mode} | {tools} | " + " | ".join(cells) + f" | {same} ({len(rs)}) |")
    out.append("")

    # B. one real call
    call = defaultdict(list)
    for f in sorted((RAW / "call").glob("*.jsonl")):
        mode, tools, _, _ = key(f)
        reqs = requests(events(f))
        if reqs:
            call[(mode, tools)].append(reqs[0]["in"])
    out += ['## B. Input tokens of one real request ("Reply with the single word OK.")', ""]
    out += ["Mean (min–max) over the runs. Δ = difference from the same mode with 0 tools.", ""]
    out += ["| ENABLE_TOOL_SEARCH | Tools | Input tokens | Δ vs 0 tools | Δ per tool |"]
    out += ["|---|---|---|---|---|"]
    for mode in MODES:
        base = call.get((mode, 0))
        for tools in sorted({t for m, t in call if m == mode}):
            vals = call[(mode, tools)]
            if base and tools:
                d = statistics.mean(vals) - statistics.mean(base)
                delta, per = f"{d:+,.0f}", f"{d / tools:+,.0f}"
            else:
                delta = per = "—"
            out.append(f"| {mode} | {tools} | {rng(vals)} | {delta} | {per} |")
    out.append("")

    # C. tasks
    out += ["## C. Tasks that need one specific MCP tool (40 tools)", ""]
    out += [
        "Right = the expected tool was called, and (for the update task, which asks for a dry "
        "run only) every `update_*` call had `dry_run: true`. First = the first `mcp__deskapi__*` "
        "call was the expected tool; reading the order before updating it is not wrong, so "
        "this is reported apart.",
        "",
    ]
    out += ["| ENABLE_TOOL_SEARCH | Task | Expected | Right | First | Used ToolSearch | Requests | "
            "Input tokens, all requests | Output tokens | Cost |"]  # fmt: skip
    out += ["|---|---|---|---|---|---|---|---|---|---|"]
    per_mode = defaultdict(lambda: defaultdict(list))
    rows = []
    for f in sorted((RAW / "task").glob("*.jsonl")):
        mode, _, task, n = key(f)
        evs = events(f)
        calls, reqs, r = tool_calls(evs), requests(evs), result_of(evs)
        mcp = [(c.removeprefix("mcp__deskapi__"), a) for c, a in calls
               if c.startswith("mcp__deskapi__")]  # fmt: skip
        expected = TASKS[task][1]
        writes = [a for c, a in mcp if c.startswith("update_")]
        right = any(c == expected for c, _ in mcp) and all(a.get("dry_run") is True for a in writes)
        first = bool(mcp) and mcp[0][0] == expected
        names = [c for c, _ in calls]
        rec = {"right": right, "first": first, "search": "ToolSearch" in names, "reqs": len(reqs),
               "in": sum(q["in"] for q in reqs), "out": sum(q["out"] for q in reqs),
               "cost": r.get("total_cost_usd") or 0, "calls": names}  # fmt: skip
        per_mode[mode][task].append(rec)
        rows.append((mode, task, n, rec))
    totals = {}
    for mode in ("unset", "false"):
        allr = []
        for task in TASKS:
            rs = per_mode[mode][task]
            if not rs:
                continue
            allr += rs
            out.append(
                f"| {mode} | {task} | {TASKS[task][1]} | {sum(x['right'] for x in rs)}/{len(rs)} "
                f"| {sum(x['first'] for x in rs)}/{len(rs)} "
                f"| {sum(x['search'] for x in rs)}/{len(rs)} | {rng([x['reqs'] for x in rs])} | "
                f"{rng([x['in'] for x in rs])} | {rng([x['out'] for x in rs])} | "
                f"${sum(x['cost'] for x in rs):.4f} |"
            )
        if allr:
            totals[mode] = allr
    out.append("")
    if totals:
        out += ["**Per mode, all tasks:**", ""]
        out += ["| ENABLE_TOOL_SEARCH | Right | First | Mean requests | Mean input tokens per run "
                "| Mean output tokens | Cost |", "|---|---|---|---|---|---|---|"]  # fmt: skip
        for mode, rs in totals.items():
            out.append(
                f"| {mode} | {sum(x['right'] for x in rs)}/{len(rs)} | "
                f"{sum(x['first'] for x in rs)}/{len(rs)} | "
                f"{statistics.mean(x['reqs'] for x in rs):.1f} | "
                f"{statistics.mean(x['in'] for x in rs):,.0f} | "
                f"{statistics.mean(x['out'] for x in rs):,.0f} | "
                f"${sum(x['cost'] for x in rs):.4f} |"
            )
        out.append("")

    out += ["## Every task run", "", "| Mode | Task | Run | Tools called |", "|---|---|---|---|"]
    for mode, task, n, rec in rows:
        names = ", ".join(c.removeprefix("mcp__deskapi__") for c in rec["calls"]) or "—"
        out.append(f"| {mode} | {task} | {n} | {names} |")
    out.append("")
    (HERE / "results" / "summary.md").write_text("\n".join(out))
    print("\n".join(out[: out.index("## Every task run")]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
