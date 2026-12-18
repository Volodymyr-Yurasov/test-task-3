"""Summarise E1 raw runs into results/summary.md (no LLM involved).

Runs the leak check from sanitize.py first and refuses to write a summary if raw data leaks.
The codeword column is a substring match on the model's answer: a secondary signal only.
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from run import CODEWORDS, SCENARIOS
from sanitize import check

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"


def short(path: str) -> str:
    """'$E1_TMP/root/alpha/CLAUDE.md' -> 'alpha/CLAUDE.md'."""
    return re.sub(r"^.*?/root/?", "", path) or "CLAUDE.md"


def parse(stem: str) -> dict:
    run = {"loaded": [], "codewords": set(), "read_ok": None, "reads": [], "env": {},
           "model": None, "version": None}  # fmt: skip
    hooks = RAW / f"{stem}.hooks.jsonl"
    if hooks.exists():
        for line in hooks.read_text().splitlines():
            if line.strip():
                e = json.loads(line)
                trigger = e.get("trigger_file_path")
                run["loaded"].append(
                    (short(e["file_path"]), e.get("load_reason"), trigger and short(trigger))
                )
    for line in (RAW / f"{stem}.jsonl").read_text().splitlines():
        e = json.loads(line)
        if e.get("type") == "system" and e.get("subtype") == "init":
            run["model"], run["version"] = e.get("model"), e.get("claude_code_version")
            run["env"] = {k[:-6]: v for k, v in e.items() if k.endswith("_count")}
        if e.get("type") == "assistant":
            for block in e.get("message", {}).get("content", []):
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    run["reads"].append(short(block.get("input", {}).get("file_path", "?")))
        if e.get("type") == "user":
            for block in e.get("message", {}).get("content", []):
                if isinstance(block, dict) and block.get("type") == "tool_result":
                    run["read_ok"] = not block.get("is_error", False)
        if e.get("type") == "result":
            text = e.get("result") or ""
            run["codewords"] = {k for k, w in CODEWORDS.items() if w in text}
            run["cost"] = e.get("total_cost_usd")
    return run


def read_cell(r: dict) -> str:
    if not r["reads"]:
        return "—"
    status = "" if r["read_ok"] is None else " (ok)" if r["read_ok"] else " (error)"
    return ", ".join(r["reads"]) + status


def main() -> int:
    if check():
        print("refusing to summarise: raw data leaks (see above)", file=sys.stderr)
        return 1
    by_scenario = defaultdict(list)
    for f in sorted(RAW.glob("*.jsonl")):
        if f.name.endswith(".hooks.jsonl"):
            continue
        scenario, n = f.stem.rsplit("-", 1)
        by_scenario[scenario].append((int(n), parse(f.stem)))

    rows, models, versions, envs, cost = [], set(), set(), set(), 0.0
    for scenario in SCENARIOS:
        runs = sorted(by_scenario.get(scenario, []))
        cwd, prompt, *extra = SCENARIOS[scenario]
        if extra and extra[0]:
            cwd = f"{cwd} {' '.join(extra[0])}"
        if extra and extra[1]:
            cwd += " " + " ".join(f"{k}={v}" for k, v in extra[1].items())
        for n, r in runs:
            models.add(r["model"])
            versions.add(r["version"])
            envs.add(tuple(sorted(r["env"].items())))
            cost += r.get("cost") or 0
            loaded = "; ".join(
                f"{p} ({reason}{', via ' + t if t else ''})"
                for p, reason, t in sorted(r["loaded"], key=lambda x: [str(v) for v in x])
            )
            rows.append(
                f"| {scenario} | {n} | `{cwd}` | {loaded or '—'} | "
                f"{', '.join(sorted(r['codewords'])) or 'none'} | "
                f"{read_cell(r)} |"
            )
    out = [
        "# E1 results",
        "",
        f"Model: {', '.join(sorted(m for m in models if m))}. "
        f"Claude Code: {', '.join(sorted(v for v in versions if v))}. "
        f"Runs: {len(rows)}. Estimated API-equivalent cost (total_cost_usd): ${cost:.4f}.",
        "",
        "Session environment (counts from the init event): "
        + "; ".join(", ".join(f"{k}={v}" for k, v in e) or "n/a" for e in sorted(envs))
        + ".",
        "",
        "Loaded = InstructionsLoaded hook events (file, load_reason, trigger file). "
        "Loaded is sorted; hook order varies between runs and does not matter. "
        "Codewords = codewords found (substring) in the model's answer: secondary signal. "
        "Read = files the agent passed to the Read tool, and whether the tool succeeded.",
        "",
        "| Scenario | Run | cwd | Loaded instruction files | Codewords reported | Read |",
        "|---|---|---|---|---|---|",
        *rows,
        "",
    ]
    (HERE / "results" / "summary.md").write_text("\n".join(out))
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
