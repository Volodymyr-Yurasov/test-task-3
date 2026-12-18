"""Summarise E2 raw runs into results/summary.md (no LLM involved).

Runs the leak check from sanitize.py first and refuses to write a summary if raw data leaks.

Primary signal: the skills the agent called with the Skill tool (in order, repeats removed).
Secondary: whether the final answer contains the codeword of the skill it called.
"""

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

from run import CODEWORDS, PROMPTS, VAGUE_1, VARIANTS
from sanitize import check

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"

SHORT = {
    "refund-status": "status",
    "refund-calculator": "calc",
    "refund-helper-1": "h1",
    "refund-helper-2": "h2",
    "refund-helper-fig": "fig",
    "refund-helper-kiwi": "kiwi",
}

# Pairs of variants with the same two vague descriptions swapped between two neutral names.
SWAP_PAIRS = [
    ("v3-vague-neutral", "v4-vague-neutral-swapped"),
    ("v5-vague-fruit", "v6-vague-fruit-swapped"),
]

# variant -> prompt -> expected pick ("none" = no test skill). Missing = no single right
# answer (ambiguous prompt, or two skills whose descriptions mean the same thing).
EXPECTED: dict[str, dict[str, str]] = {}
for _v, _skills in VARIANTS.items():
    _exp = {"ctrl": "none"}
    if "refund-status" in _skills:
        _exp |= {"a1-status": "status", "a2-status": "status"}
        _calc = "calc" if "refund-calculator" in _skills else "none"
        _exp |= {"b1-calc": _calc, "b2-calc": _calc}
    EXPECTED[_v] = _exp


def parse(path: Path) -> dict:
    run = {"picks": [], "calls": 0, "answer": "", "cost": 0.0, "model": None, "version": None,
           "env": {}, "test_skills": [], "ok": False}  # fmt: skip
    for line in path.read_text().splitlines():
        e = json.loads(line)
        if e.get("type") == "system" and e.get("subtype") == "init":
            run["model"], run["version"] = e.get("model"), e.get("claude_code_version")
            run["test_skills"] = e.get("test_skills", [])
            run["env"] = {k[:-6]: v for k, v in e.items() if k.endswith("_count")}
        if e.get("type") == "assistant":
            for block in e.get("message", {}).get("content", []):
                is_tool = isinstance(block, dict) and block.get("type") == "tool_use"
                if is_tool and block.get("name") == "Skill":
                    name = block.get("input", {}).get("skill", "?")
                    run["calls"] += 1  # every Skill call, repeats included
                    if name not in run["picks"]:
                        run["picks"].append(name)
        if e.get("type") == "result":
            run["answer"] = e.get("result") or ""
            run["cost"] = e.get("total_cost_usd") or 0.0
            run["ok"] = e.get("is_error") is False
    return run


def outcome(run: dict) -> str:
    """'none', a short skill name, 'other:<name>', or several joined with '+'."""
    if not run["picks"]:
        return "none"
    return "+".join(SHORT.get(p, f"other:{p}") for p in run["picks"])


def followed(run: dict) -> bool | None:
    """Did the answer contain the codeword of the first test skill it called?

    In the few runs that called two test skills, the first is not always the one that
    shaped the answer; README reports this as a limit.
    """
    tests = [p for p in run["picks"] if p in CODEWORDS]
    if not tests:
        return None
    return CODEWORDS[tests[0]] in run["answer"]


def fmt_counts(c: Counter) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(c.items(), key=lambda kv: (-kv[1], kv[0])))


def main() -> int:
    if check():
        print("refusing to summarise: raw data leaks (see above)", file=sys.stderr)
        return 1
    runs = defaultdict(list)  # (model dir, variant, prompt) -> [(n, run)]
    for f in sorted(RAW.glob("*/*.jsonl")):
        variant, prompt, n = f.stem.split("__")
        runs[(f.parent.name, variant, prompt)].append((int(n), parse(f)))
    model_dirs = sorted({k[0] for k in runs})

    out = ["# E2 results", ""]
    models, versions = defaultdict(set), defaultdict(set)
    envs = defaultdict(lambda: defaultdict(set))  # model dir -> key -> values seen
    total_cost = defaultdict(float)
    for (m, _, _), rs in runs.items():
        for _, r in rs:
            models[m].add(r["model"])
            versions[m].add(r["version"])
            for k, v in r["env"].items():
                envs[m][k].add(v)
            total_cost[m] += r["cost"]
    for m in model_dirs:
        n_runs = sum(len(rs) for k, rs in runs.items() if k[0] == m)
        failed = sum(1 for k, rs in runs.items() if k[0] == m for _, r in rs if not r["ok"])
        env = ", ".join(
            f"{k}={'/'.join(str(v) for v in sorted(vs, key=str))}"
            for k, vs in sorted(envs[m].items())
        )
        out.append(
            f"- `--model {m}` → {', '.join(sorted(map(str, models[m])))}, Claude Code "
            f"{', '.join(sorted(map(str, versions[m])))}. Runs: {n_runs} ({failed} not "
            f"successful). Estimated API-equivalent cost (total_cost_usd): "
            f"${total_cost[m]:.4f}. Session environment (init event): {env}."
        )
    out += [
        "",
        "Pick = skills called with the Skill tool, in order (status = refund-status, calc = "
        "refund-calculator, h1/h2 = refund-helper-1/2, none = no skill). Expected = the right "
        "pick where there is one. Followed = the answer contained the called skill's codeword.",
        "",
    ]

    for m in model_dirs:
        out += [f"## {m}: picks per variant and prompt", ""]
        out += ["| Variant | Prompt | Expected | Picks (count) | Right | Followed |"]
        out += ["|---|---|---|---|---|---|"]
        acc = defaultdict(lambda: [0, 0])  # refund prompts only (ctrl counted apart)
        ctrl = defaultdict(lambda: [0, 0])
        for v in VARIANTS:
            for p in PROMPTS:
                rs = [r for _, r in sorted(runs.get((m, v, p), []))]
                if not rs:
                    continue
                exp = EXPECTED[v].get(p)
                picks = Counter(outcome(r) for r in rs)
                right = sum(outcome(r) == exp for r in rs) if exp else None
                if exp:
                    bucket = ctrl if p == "ctrl" else acc
                    bucket[v][0] += right
                    bucket[v][1] += len(rs)
                fol = [followed(r) for r in rs if followed(r) is not None]
                out.append(
                    f"| {v} | {p} | {exp or '—'} | {fmt_counts(picks)} | "
                    f"{'—' if right is None else f'{right}/{len(rs)}'} | "
                    f"{f'{sum(fol)}/{len(fol)}' if fol else '—'} |"
                )
        out += [
            "",
            f"**{m}: right picks per variant.** Refund = the a/b prompts that have an expected "
            "pick (not the ambiguous one); control = the poem prompt, counted apart.",
            "",
            "| Variant | Right, refund prompts | Right, control |",
            "|---|---|---|",
        ]
        for v in VARIANTS:
            a, b = acc[v]
            c, d = ctrl[v]
            if b or d:
                out.append(f"| {v} | {f'{a}/{b}' if b else '—'} | {f'{c}/{d}' if d else '—'} |")
        repeated = sum(
            1 for k, rs in runs.items() if k[0] == m for _, r in rs if r["calls"] > len(r["picks"])
        )
        out += ["", f"Runs that called the same skill more than once: {repeated}.", ""]

        # Swap pairs: same two descriptions, swapped between two neutral names. If the pick
        # follows the name (or list position), it stays put; if it follows the wording, it moves.
        for a, b in SWAP_PAIRS:
            by_name, by_word = Counter(), Counter()
            for v in (a, b):
                for p in PROMPTS:
                    if p == "ctrl":
                        continue
                    for _, r in runs.get((m, v, p), []):
                        first = next((x for x in r["picks"] if x in VARIANTS[v]), None)
                        if first is None:
                            by_name["no test skill"] += 1
                            by_word["no test skill"] += 1
                            continue
                        by_name[SHORT[first]] += 1
                        by_word["Help with…" if VARIANTS[v][first] == VAGUE_1 else "Handle…"] += 1
            if by_name:
                out += [
                    f"**{m}: {a} + {b}, non-control prompts (a, b, ambiguous), first test skill "
                    f"picked.** By name: "
                    f"{fmt_counts(by_name)}. By description wording: {fmt_counts(by_word)}.",
                    "",
                ]

    out += ["## Every run", "", "| Model | Variant | Prompt | Run | Pick | Answer (start) |"]
    out += ["|---|---|---|---|---|---|"]
    for (m, v, p), rs in sorted(runs.items()):
        for n, r in sorted(rs):
            answer = " ".join(r["answer"].split())[:80].replace("|", "\\|")
            out.append(f"| {m} | {v} | {p} | {n} | {outcome(r)} | {answer} |")
    out.append("")
    (HERE / "results" / "summary.md").write_text("\n".join(out))
    print("\n".join(out[: out.index("## Every run")]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
