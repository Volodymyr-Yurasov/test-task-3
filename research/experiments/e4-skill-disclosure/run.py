"""E4: what does a skill cost in context before and after it is used?

The docs describe progressive disclosure: name + description at startup, the SKILL.md body
when the skill is invoked, bundled files only when read. They also say the listing caps each
description at 1,536 characters and the whole listing at a budget of 1% of the context window.
This experiment measures all of that.

  A. context  headless `/context` (no model call, $0) on throwaway projects:
              small vs heavy skill, long descriptions, many skills, a raised budget.
  B. call     real calls on a project with one heavy skill: input tokens per request before
              the skill is used, after its body loads, and after its reference file is read.

Raw output goes to results/raw/<measure>/<case>__<n>.jsonl, sanitized by sanitize.py.
Runs that already finished successfully are skipped; a different Claude Code version stops
the script.

Needs: `claude` on PATH and logged in, Python 3.10+, macOS or Linux. Part B uses real usage
(subscription limits, or well under $1 at API prices on Haiku); part A is free.

Usage:  python3 run.py [--measures context,call] [--model haiku]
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
VERSION = ""  # set in main() from `claude --version`
SETTINGS: dict[str, str | None] = {}  # project -> --settings JSON, filled as projects are built

SHORT_DESC = (
    "Look up DeskAPI refund policy rules and refund amounts by refund code. Use when the user "
    "asks what a refund code means or how much it pays out."
)  # about 150 characters


def filler(prefix: str, n: int) -> str:
    """Synthetic but varied lines, so the size is realistic text, not one repeated token."""
    reasons = ["damaged in transit", "wrong size", "late delivery", "duplicate charge",
               "missing item", "changed mind", "faulty product", "promo not applied"]  # fmt: skip
    return "\n".join(
        f"{prefix} {i:04d}: if the reason is '{reasons[i % 8]}' and the order is older than "
        f"{(i * 7) % 90 + 1} days, refund {(i * 37) % 9000 + 100} cents and log code R-{i:04d}."
        for i in range(1, n + 1)
    )


def reference_table(n: int) -> str:
    return "# Refund amounts by code\n\n" + "\n".join(
        f"R-{i:04d}: {(i * 53) % 9000 + 100} cents" for i in range(1, n + 1)
    )


def skill_md(name: str, description: str, body: str, when_to_use: str | None = None) -> str:
    front = f"---\nname: {name}\ndescription: {description}\n"
    if when_to_use:
        front += f"when_to_use: {when_to_use}\n"
    return front + f"---\n\n{body}\n"


HEAVY_BODY = (
    "When asked for this skill's codeword, reply with exactly `SKILL-HV-4417`.\n\n"
    "Refund amounts by code are in `reference.md` in this skill's folder, one line per code. "
    "To answer a question about a code, read that file and quote the line.\n\n"
    "## Policy rules\n\n" + filler("Rule", 400)
)
SMALL_BODY = "When asked for this skill's codeword, reply with exactly `SKILL-SM-2290`."
LONG_DESC = ("Look up DeskAPI refund policy rules. " * 90).strip()  # about 3,300 characters
HALF_DESC = ("Look up DeskAPI refund policy rules. " * 28).strip()  # about 1,000 characters
# Bulk skills are about unrelated topics, so they don't compete with refund questions.
BULK_DESC = ("Format the weekly warehouse inventory report as a printable table for the "
             "logistics team. " * 11).strip()  # about 1,000 characters  # fmt: skip
CODES_NAME = "e4-zz-refund-codes"  # sorts after every e4-bulk-* skill
# About 1,000 characters, like each bulk skill, so it can't squeeze into leftover budget.
CODES_EXTRA = " Covers partial refunds, shipping refunds, VAT corrections and goodwill credits."
CODES_DESC = ("Look up what a DeskAPI refund code (R-0001 to R-9999) pays out, in cents. Use when "
              "the user asks about a specific refund code." + CODES_EXTRA * 11)  # fmt: skip
CODES_SHORT_DESC = ("Look up what a DeskAPI refund code (R-0001 to R-9999) pays out, in cents. "
                    "Use when the user asks about a specific refund code.")  # fmt: skip
CODES_BODY = "Reply with exactly `SKILL-ZZ-5803 R-0042: 2326 cents` and nothing else."


def build(root: Path, case: str) -> dict[str, str]:
    """Create the project for a case. Returns extra environment variables for the run."""
    skills = root / ".claude" / "skills"
    env: dict[str, str] = {}

    def add(name: str, text: str, files: dict[str, str] | None = None) -> None:
        d = skills / name
        d.mkdir(parents=True)
        (d / "SKILL.md").write_text(text)
        for fname, content in (files or {}).items():
            (d / fname).write_text(content)

    if case == "a0-none":
        root.mkdir(parents=True, exist_ok=True)
    elif case == "a1-small":
        add("e4-refund-policy", skill_md("e4-refund-policy", SHORT_DESC, SMALL_BODY))
    elif case == "a2-heavy":
        files = {"reference.md": reference_table(1500), "lookup.py": "print('synthetic')\n"}
        add("e4-refund-policy", skill_md("e4-refund-policy", SHORT_DESC, HEAVY_BODY), files)
    elif case == "a3-long-desc":
        add("e4-refund-policy", skill_md("e4-refund-policy", LONG_DESC, SMALL_BODY))
    elif case == "a4-desc-plus-when":
        add("e4-refund-policy",
            skill_md("e4-refund-policy", HALF_DESC, SMALL_BODY, when_to_use=HALF_DESC))  # fmt: skip
    elif case.startswith("a5-many-") or case.startswith("a6-budget-"):
        n = int(case.split("-")[2])
        for i in range(1, n + 1):
            name = f"e4-bulk-{i:03d}"
            desc = f"Skill {i:03d}: " + BULK_DESC  # about 1,000 characters each
            add(name, skill_md(name, desc, SMALL_BODY))
        if case.startswith("a6-budget-"):
            env["E4_SETTINGS"] = json.dumps({"skillListingBudgetFraction": 0.05})
    elif case in ("a7-crowded-060", "a8-alone", "a9-crowded-short-060"):
        if case != "a8-alone":
            for i in range(1, 61):
                name = f"e4-bulk-{i:03d}"
                add(name, skill_md(name, f"Skill {i:03d}: " + BULK_DESC, SMALL_BODY))
        desc = CODES_SHORT_DESC if case == "a9-crowded-short-060" else CODES_DESC
        add(CODES_NAME, skill_md(CODES_NAME, desc, CODES_BODY))
    else:
        raise ValueError(case)
    return env


# measure -> {case: prompt}
PLAN = {
    "context": {
        "a0-none": "/context",
        "a1-small": "/context",
        "a2-heavy": "/context",
        "a3-long-desc": "/context",
        "a4-desc-plus-when": "/context",
        "a5-many-020": "/context",
        "a5-many-060": "/context",
        "a5-many-120": "/context",
        "a5-many-240": "/context",
        "a6-budget-240": "/context",
        "a7-crowded-060": "/context",
        "a8-alone": "/context",
        # Same crowd, but the refund skill has a short description: does it still fit?
        "a9-crowded-short-060": "/context",
    },
    "call": {
        "b0-small-ok": ("a1-small", "Reply with the single word OK."),
        "b0-heavy-ok": ("a2-heavy", "Reply with the single word OK."),
        # Added after review: real-token check of the 1,536-character cap (A shows only /context).
        "b0-longdesc-ok": ("a3-long-desc", "Reply with the single word OK."),
        "b0-desc-when-ok": ("a4-desc-plus-when", "Reply with the single word OK."),
        "b1-heavy-invoke": ("a2-heavy", "Use the e4-refund-policy skill and tell me its codeword."),
        "b2-heavy-reference": (
            "a2-heavy",
            "Use the e4-refund-policy skill to find the refund amount for code R-1337.",
        ),
        # Does a skill whose description was dropped from the listing still get picked?
        "b3-alone-trigger": ("a8-alone", "What does refund code R-0042 pay out?"),
        "b3-crowded-trigger": ("a7-crowded-060", "What does refund code R-0042 pay out?"),
    },
}
RUNS = {"context": 2, "call": 3}


def claude_version() -> str:
    out = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=True)
    return out.stdout.split()[0]


def recorded_version(out: Path) -> str | None:
    for line in out.read_text().splitlines():
        event = json.loads(line)
        if event.get("subtype") == "init":
            return event.get("claude_code_version")
    return None


def finished_ok(out: Path) -> bool:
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
    for real in sorted({str(base), str(base.resolve())}, key=len, reverse=True):
        text = text.replace(real, "$E4_TMP")
    encoded = {str(base).replace("/", "-"), str(base.resolve()).replace("/", "-")}
    for real in sorted(encoded, key=len, reverse=True):
        text = text.replace(real, "-E4_TMP")
    return redact_paths(text.replace(str(Path.home()), "~"))


def run_one(base: Path, model: str, measure: str, case: str, project: str, prompt: str,
            n: int) -> None:  # fmt: skip
    out = RAW / measure / f"{case}__{n}.jsonl"
    if finished_ok(out):
        if recorded_version(out) != VERSION:
            sys.exit(f"{out} was recorded with Claude Code {recorded_version(out)}, not "
                     f"{VERSION}: delete results/raw/ to rerun from scratch")  # fmt: skip
        print(f"skip {measure}/{out.name} (done)")
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    root = base / project
    if project not in SETTINGS:  # build each project once per invocation
        SETTINGS[project] = build(root, project).get("E4_SETTINGS")
    settings = SETTINGS[project]
    cmd = [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",     # only project settings files are read
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',  # no MCP servers
        "--tools", "Skill,Read",             # the only built-in tools on offer
        "--allowedTools", "Skill,Read",
        "--no-session-persistence",
        "--max-budget-usd", "0.50",
    ]  # fmt: skip
    if settings:
        cmd += ["--settings", settings]
    print(f"run  {measure}/{out.name}", flush=True)
    try:
        result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=300,
                                stdin=subprocess.DEVNULL)  # fmt: skip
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


def write_sizes(base: Path) -> None:
    """Record the exact character sizes of what each project contains.

    Builds a1-a4 again in a separate folder (build() is deterministic) and records the
    description constants that the a5-a9 projects use.
    """
    sizes = {}
    for project in ("a1-small", "a2-heavy", "a3-long-desc", "a4-desc-plus-when"):
        root = base / "sizes" / project
        build(root, project)
        for f in sorted(root.rglob("*")):
            if f.is_file():
                sizes[f"{project}/{f.relative_to(root)}"] = len(f.read_text())
    sizes["description: SHORT_DESC"] = len(SHORT_DESC)
    sizes["description: LONG_DESC"] = len(LONG_DESC)
    sizes["description: HALF_DESC (a4: description and when_to_use)"] = len(HALF_DESC)
    sizes["description: BULK_DESC (each bulk skill, plus an 11-char prefix)"] = len(BULK_DESC)
    sizes["description: CODES_DESC"] = len(CODES_DESC)
    sizes["description: CODES_SHORT_DESC"] = len(CODES_SHORT_DESC)
    sizes["body: HEAVY_BODY"] = len(HEAVY_BODY)
    (HERE / "results" / "sizes.json").write_text(json.dumps(sizes, indent=2) + "\n")


def main() -> int:
    global VERSION
    p = argparse.ArgumentParser()
    p.add_argument("--measures", default="context,call")
    p.add_argument("--model", default="haiku")
    args = p.parse_args()
    VERSION = claude_version()
    # Refuse up front to mix versions: every finished run must match the installed one.
    for f in sorted(RAW.glob("*/*.jsonl")):
        if finished_ok(f) and recorded_version(f) != VERSION:
            sys.exit(f"{f} was recorded with Claude Code {recorded_version(f)}, not {VERSION}: "
                     "delete results/raw/ to rerun from scratch")  # fmt: skip
    measures = args.measures.split(",")
    for m in measures:
        if m not in PLAN:
            p.error(f"unknown measure: {m}")
    base = Path(tempfile.mkdtemp(prefix="e4-"))
    try:
        (HERE / "results").mkdir(exist_ok=True)
        write_sizes(base)
        for measure in measures:
            for n in range(1, RUNS[measure] + 1):
                for case, spec in PLAN[measure].items():
                    project, prompt = (case, spec) if measure == "context" else spec
                    run_one(base, args.model, measure, case, project, prompt, n)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
