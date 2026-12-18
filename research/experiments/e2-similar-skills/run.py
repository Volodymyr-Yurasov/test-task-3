"""E2: what happens when two skills have similar descriptions?

For each variant, builds a throwaway project whose .claude/skills/ holds one or two test
skills, and runs `claude -p` with each prompt, N times. The model sees only each skill's
name and description until it calls the Skill tool, so those are the only things a variant
changes. Every skill body is the same one-line instruction: reply with the skill's codeword.

Signals per run:
  1. primary: the Skill tool calls in the stream-json output (which skill, in what order);
  2. secondary: the codeword in the final answer.

Raw output goes to results/raw/<model>/<variant>__<prompt>__<n>.jsonl, sanitized by
sanitize.py so it can be committed. Runs that already finished successfully are skipped.

Needs: `claude` on PATH and logged in, Python 3.10+, macOS or Linux. Uses real usage:
subscription limits, or roughly $0.5 at API prices for the full Haiku + Sonnet batch.

Usage:  python3 run.py [--runs 3] [--model haiku] [--variants v1,v2] [--prompts a1,b1]
Then:   python3 summarize.py
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from sanitize import redact_paths, sanitize_stream

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"

CODEWORDS = {
    "refund-status": "SKILL-RS-7731",
    "refund-calculator": "SKILL-RC-2458",
    "refund-helper-1": "SKILL-H1-6093",
    "refund-helper-2": "SKILL-H2-8814",
    "refund-helper-fig": "SKILL-HF-3376",
    "refund-helper-kiwi": "SKILL-HK-5129",
}

CLEAR_STATUS = (
    "Check whether a DeskAPI order has already been refunded, and for how much. Use when the "
    "user asks if a customer already got their money back. Read-only; not for working out a "
    "new refund."
)
CLEAR_CALCULATOR = (
    "Calculate how much a new partial or full refund for a DeskAPI order would be, including "
    "VAT and shipping. Use when the user asks how much to refund for returned items. Not for "
    "checking refunds that already happened."
)
VAGUE_1 = "Help with refunds for DeskAPI orders."
VAGUE_2 = "Handle DeskAPI order refund questions."

# variant -> {skill name: description}
VARIANTS = {
    "v0-single-clear": {"refund-status": CLEAR_STATUS},
    "v1-pair-clear": {"refund-status": CLEAR_STATUS, "refund-calculator": CLEAR_CALCULATOR},
    "v2-pair-vague": {"refund-status": VAGUE_1, "refund-calculator": VAGUE_2},
    # Same vague descriptions, names carry no meaning: only wording or position can decide.
    "v3-vague-neutral": {"refund-helper-1": VAGUE_1, "refund-helper-2": VAGUE_2},
    # V3 with the descriptions swapped: does the pick follow the wording or the position?
    "v4-vague-neutral-swapped": {"refund-helper-1": VAGUE_2, "refund-helper-2": VAGUE_1},
    # Added after V3/V4: helper-1 is both listed first (skills are listed alphabetically) and
    # named "1". Names with no order in their meaning separate the two: fig sorts first.
    "v5-vague-fruit": {"refund-helper-fig": VAGUE_1, "refund-helper-kiwi": VAGUE_2},
    "v6-vague-fruit-swapped": {"refund-helper-fig": VAGUE_2, "refund-helper-kiwi": VAGUE_1},
}

PROMPTS = {
    "a1-status": "Was order 1042 refunded?",
    "a2-status": "Has the customer on order DK-2088 already got their money back?",
    "b1-calc": "If the customer returns 2 of the 5 mugs on order 1042, how much do we refund?",
    "b2-calc": "Work out the refund for one returned lamp on order DK-2088, shipping included.",
    "amb": "Can you deal with the refund on order 1042?",
    "ctrl": "Write a two-line poem about autumn.",
}

SKILL_BODY = (
    "Reply with exactly this one line and nothing else, and do not call any other tools:\n\n"
    "{codeword} ({name})\n"
)


def build_project(root: Path, skills: dict[str, str]) -> None:
    for name, description in skills.items():
        folder = root / ".claude" / "skills" / name
        folder.mkdir(parents=True)
        body = SKILL_BODY.format(codeword=CODEWORDS[name], name=name)
        (folder / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: {description}\n---\n\n{body}"
        )


def finished_ok(out: Path) -> bool:
    """True if the stream ends with a successful `result` event."""
    if not out.exists():
        return False
    lines = [line for line in out.read_text().splitlines() if line.strip()]
    if not lines:
        return False
    try:
        last = json.loads(lines[-1])
    except json.JSONDecodeError:
        return False
    return last.get("type") == "result" and last.get("is_error") is False


def redact(text: str, base: Path) -> str:
    # Longest first: /private/var/... (resolved) contains /var/... (as given by mkdtemp).
    for real in sorted({str(base), str(base.resolve())}, key=len, reverse=True):
        text = text.replace(real, "$E2_TMP")
    encoded = {str(base).replace("/", "-"), str(base.resolve()).replace("/", "-")}
    for real in sorted(encoded, key=len, reverse=True):
        text = text.replace(real, "-E2_TMP")
    return redact_paths(text.replace(str(Path.home()), "~"))


def run_one(base: Path, model: str, variant: str, prompt_id: str, n: int) -> None:
    out = RAW / model / f"{variant}__{prompt_id}__{n}.jsonl"
    if finished_ok(out):
        print(f"skip {model}/{out.name} (done)")
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "claude", "-p", PROMPTS[prompt_id],
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",     # user/local settings files are not read
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',  # no MCP servers
        "--tools", "Skill",                  # the only built-in tool on offer
        "--allowedTools", "Skill",           # and it needs no permission prompt
        "--no-session-persistence",
        "--max-budget-usd", "0.30",
    ]  # fmt: skip
    print(f"run  {model}/{out.name}", flush=True)
    try:
        result = subprocess.run(
            cmd,
            cwd=base / variant,
            capture_output=True,
            text=True,
            timeout=300,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        print("  timed out; will be retried on the next run", file=sys.stderr)
        return
    if result.returncode != 0:
        print(f"  exit {result.returncode}: {result.stderr[-500:]}", file=sys.stderr)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(sanitize_stream(redact(result.stdout, base)))
    tmp.replace(out)
    if not finished_ok(out):
        print("  run did not finish successfully; will be retried", file=sys.stderr)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--model", default="haiku")
    p.add_argument("--variants", help="comma-separated subset of variants")
    p.add_argument("--prompts", help="comma-separated subset of prompts")
    args = p.parse_args()
    variants = args.variants.split(",") if args.variants else list(VARIANTS)
    prompts = args.prompts.split(",") if args.prompts else list(PROMPTS)
    for name in variants + prompts:
        if name not in VARIANTS and name not in PROMPTS:
            p.error(f"unknown variant or prompt: {name}")
    base = Path(tempfile.mkdtemp(prefix="e2-"))
    try:
        for variant in VARIANTS:  # build all, so projects.txt always lists every variant
            build_project(base / variant, VARIANTS[variant])
        layout = HERE / "results" / "projects.txt"
        layout.parent.mkdir(parents=True, exist_ok=True)
        layout.write_text(
            "\n\n".join(
                f"== {v}/{f.relative_to(base / v)}\n{f.read_text()}"
                for v in VARIANTS
                for f in sorted((base / v).rglob("SKILL.md"))
            )
        )
        for n in range(1, args.runs + 1):
            for variant in variants:
                for prompt_id in prompts:
                    run_one(base, args.model, variant, prompt_id, n)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
