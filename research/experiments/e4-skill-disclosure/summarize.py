"""Summarise E4 raw runs into results/summary.md (no LLM involved).

Runs the leak check from sanitize.py first and refuses to write a summary if raw data leaks.

  context  parses the `/context` output: total, the Skills category, and each test skill's row
  call     per run: the input tokens of every API request (input + cache creation + cache
           read, once per message id), the step between requests, the tools called, and
           whether the answer is the expected one
"""

import json
import re
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from sanitize import check

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"

# call case -> (text the answer must contain, skill that should be called)
EXPECT = {
    "b0-small-ok": ("OK", None),
    "b0-heavy-ok": ("OK", None),
    "b0-longdesc-ok": ("OK", None),
    "b0-desc-when-ok": ("OK", None),
    "b1-heavy-invoke": ("SKILL-HV-4417", "e4-refund-policy"),
    "b2-heavy-reference": ("7961", "e4-refund-policy"),  # R-1337 -> (1337 * 53) % 9000 + 100
    # b3 measures only whether the skill is picked. Haiku often distrusts the stub body and
    # quotes it while declining to answer, so a substring check on the answer means nothing.
    "b3-alone-trigger": (None, "e4-zz-refund-codes"),
    "b3-crowded-trigger": (None, "e4-zz-refund-codes"),
}


def events(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def result_of(evs: list[dict]) -> dict:
    return next((e for e in reversed(evs) if e.get("type") == "result"), {})


def init_of(evs: list[dict]) -> dict:
    return next((e for e in evs if e.get("subtype") == "init"), {})


def requests(evs: list[dict]) -> list[int]:
    seen, out = set(), []
    for e in evs:
        msg = e.get("message", {}) if e.get("type") == "assistant" else {}
        if msg.get("model", "<synthetic>") == "<synthetic>" or msg.get("id") in seen:
            continue
        seen.add(msg.get("id"))
        u = msg.get("usage", {})
        out.append(sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens",
                                                "cache_read_input_tokens")))  # fmt: skip
    return out


def tool_calls(evs: list[dict]) -> list[str]:
    seen, out = set(), []
    for e in evs:
        if e.get("type") != "assistant":
            continue
        for b in e["message"].get("content", []):
            if b.get("type") == "tool_use" and b.get("id") not in seen:
                seen.add(b.get("id"))
                inp = b.get("input") or {}
                arg = inp.get("skill") or Path(inp.get("file_path", "")).name
                out.append(f"{b['name']}({arg})" if arg else b["name"])
    return out


def parse_context(text: str) -> dict:
    total = re.search(r"\*\*Tokens:\*\* ([\d.]+)k", text)
    skills = re.search(r"^\| Skills \| ([\d.]+)k? \|", text, re.M)
    rows = re.findall(r"^\| (e4-[\w-]+) \| Project \| (~[\d,]+|< 20) \|", text, re.M)
    builtin = re.findall(r"^\| ([\w-]+) \| Built-in \| (~[\d,]+|< 20) \|", text, re.M)
    full = [n for n, t in rows if t.startswith("~")]
    return {
        "total": float(total.group(1)) if total else None,
        "skills": float(skills.group(1)) if skills else None,
        "test_rows": len(rows),
        "full": len(full),
        "name_only": len(rows) - len(full),
        "row": {n: t for n, t in rows},
        "last_full": full[-1] if full else None,
        "builtin": len(builtin),
        "builtin_name_only": [n for n, t in builtin if not t.startswith("~")],
    }


def main() -> int:
    if check():
        print("refusing to summarise: raw data leaks (see above)", file=sys.stderr)
        return 1
    sizes = json.loads((HERE / "results" / "sizes.json").read_text())
    models, versions, cost, n_runs, failed = set(), set(), 0.0, 0, 0
    for f in sorted(RAW.glob("*/*.jsonl")):
        evs = events(f)
        i, r = init_of(evs), result_of(evs)
        models.add(i.get("model"))
        versions.add(i.get("claude_code_version"))
        cost += r.get("total_cost_usd") or 0
        n_runs += 1
        failed += r.get("is_error") is not False
    out = [
        "# E4 results",
        "",
        f"Model: {', '.join(sorted(map(str, models)))}. Claude Code: "
        f"{', '.join(sorted(map(str, versions)))}. Runs: {n_runs} ({failed} not successful). "
        f"Estimated API-equivalent cost (total_cost_usd): ${cost:.4f}.",
        "",
        "File and text sizes (characters), from results/sizes.json:",
        "",
        *[f"- {k}: {v:,}" for k, v in sizes.items()],
        "",
    ]

    # A
    ctx = defaultdict(list)
    for f in sorted((RAW / "context").glob("*.jsonl")):
        case, _ = f.stem.split("__")
        ctx[case].append(parse_context(result_of(events(f)).get("result", "")))
    out += ["## A. `/context` (no model call)", ""]
    out += ["Total and Skills in thousands of tokens. Test skills = rows for `e4-*` skills: with "
            "a description (~N tokens) or name only (< 20).", ""]  # fmt: skip
    out += ["| Case | Total | Skills | Test skills | With description | Name only | "
            "Test-skill rows (single-skill cases) | Built-in rows: name only | Same in every run |",
            "|---|---|---|---|---|---|---|---|---|"]  # fmt: skip
    for case, rs in ctx.items():
        r0 = rs[0]
        same = all(r == r0 for r in rs)
        single = ", ".join(f"{n} {t}" for n, t in r0["row"].items()) if r0["test_rows"] <= 2 \
            else f"last with description: {r0['last_full']}"  # fmt: skip
        counts = f"{r0['test_rows']} | {r0['full']} | {r0['name_only']}"
        bi = f"{len(r0['builtin_name_only'])} of {r0['builtin']}"
        if r0["builtin_name_only"]:
            bi += f" ({', '.join(r0['builtin_name_only'])})"
        out.append(f"| {case} | {r0['total']:g} | {r0['skills']:g} | {counts} | {single} | "
                   f"{bi} | {same} ({len(rs)}) |")  # fmt: skip
    out.append("")

    # B
    out += ["## B. Real calls: input tokens per request", ""]
    out += ["Requests = input tokens of each API request in order. Step = increase from the "
            "previous request (what the previous turn added: tool result plus the model's "
            "message).", ""]  # fmt: skip
    out += ["| Case | Run | Requests (input tokens) | Steps | Tools called | Expected answer | "
            "Expected skill called |", "|---|---|---|---|---|---|---|"]  # fmt: skip
    first_req = defaultdict(list)
    for f in sorted((RAW / "call").glob("*.jsonl")):
        case, n = f.stem.split("__")
        evs = events(f)
        reqs, calls = requests(evs), tool_calls(evs)
        answer = result_of(evs).get("result") or ""
        want_text, want_skill = EXPECT[case]
        steps = [b - a for a, b in zip(reqs, reqs[1:], strict=False)]
        skill_ok = "—" if want_skill is None else str(f"Skill({want_skill})" in calls)
        if reqs:
            first_req[case].append(reqs[0])
        out.append(
            f"| {case} | {n} | {', '.join(f'{x:,}' for x in reqs)} | "
            f"{', '.join(f'{s:+,}' for s in steps) or '—'} | {', '.join(calls) or '—'} | "
            f"{'—' if want_text is None else want_text in answer} | {skill_ok} |"
        )
    out += ["", "**First request per case** (before any skill is used):", ""]
    out += ["| Case | Mean | Min–max |", "|---|---|---|"]
    for case, vals in first_req.items():
        out.append(f"| {case} | {statistics.mean(vals):,.0f} | {min(vals):,}–{max(vals):,} |")
    out.append("")
    (HERE / "results" / "summary.md").write_text("\n".join(out))
    print("\n".join(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
