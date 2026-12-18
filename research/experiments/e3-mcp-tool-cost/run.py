"""E3: how much context does an MCP server with 40 tools use, and what does tool search change?

Connects `claude -p` to fake_server.py (a local stdio MCP server with N DeskAPI-style tools)
and records three things:

  A. context  `/context` in headless mode: Claude Code's own estimate per category. No model
              call is made, so it costs nothing.
  B. call     "Reply with the single word OK.": one real model call. Its `usage` is what the
              API actually counted as input (input + cache creation + cache read tokens).
  C. task     Four requests that each need one specific MCP tool: does deferring the tools
              (tool search) change which tool is called, how many turns it takes, or the cost?

Tool-search modes: ENABLE_TOOL_SEARCH unset (the default), "false" and "auto".

Raw output goes to results/raw/<measure>/<mode>__<tools>__<prompt>__<n>.jsonl, sanitized by
sanitize.py. Runs that already finished successfully are skipped.

Needs: `claude` on PATH and logged in, Python 3.10+, macOS or Linux. Parts B and C use real
usage (subscription limits, or roughly $1-2 at API prices on Haiku); part A is free.

Usage:  python3 run.py [--measures context,call,task] [--runs 3] [--model haiku]
Then:   python3 summarize.py
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from sanitize import redact_paths, sanitize_stream

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"
SERVER = HERE / "fake_server.py"

MODES = {"unset": None, "false": "false", "auto": "auto"}
VERSION = ""  # set in main() from `claude --version`

CALL_PROMPT = "Reply with the single word OK."
TASKS = {
    "t1-get-refund": ("Look up refund R-5521 and tell me its status.", "get_refund"),
    "t2-list-reservations": ("List the 5 newest cancelled stock reservations.", "list_reservation"),
    "t3-search-customer": ("Find customers whose email contains 'anna'.", "search_customer"),
    "t4-update-order": (
        "Change the note on order DK-2088 to 'call back Monday'. Do a dry run only.",
        "update_order",
    ),
}

# measure -> (tool counts, modes, prompts, default runs)
PLAN = {
    "context": ([0, 10, 40, 80], list(MODES), {"context": "/context"}, 2),
    "call": ([0, 40, 80], list(MODES), {"ok": CALL_PROMPT}, 3),
    "task": ([40], ["unset", "false"], {k: v[0] for k, v in TASKS.items()}, 3),
}


# Variables that would change what is measured. CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS keeps tool
# search off whatever ENABLE_TOOL_SEARCH says (mcp docs, #configure-tool-search).
FORBIDDEN_ENV = ("CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS",)


def claude_version() -> str:
    """'2.1.332 (Claude Code)' -> '2.1.332'."""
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
        text = text.replace(real, "$E3_TMP")
    encoded = {str(base).replace("/", "-"), str(base.resolve()).replace("/", "-")}
    for real in sorted(encoded, key=len, reverse=True):
        text = text.replace(real, "-E3_TMP")
    text = text.replace(str(SERVER), "$E3_SERVER")
    return redact_paths(text.replace(str(Path.home()), "~"))


def run_one(base: Path, model: str, measure: str, mode: str, tools: int, pid: str, prompt: str,
            n: int) -> None:  # fmt: skip
    out = RAW / measure / f"{mode}__{tools:02d}__{pid}__{n}.jsonl"
    if finished_ok(out):
        if recorded_version(out) != VERSION:
            sys.exit(f"{out} was recorded with Claude Code {recorded_version(out)}, not {VERSION}: "
                     "delete results/raw/ to rerun from scratch")  # fmt: skip
        print(f"skip {measure}/{out.name} (done)")
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    mcp = {
        "mcpServers": {
            "deskapi": {
                "command": sys.executable,
                "args": [str(SERVER)],
                "env": {"E3_TOOLS": str(tools)},
            }
        }
    }
    cmd = [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",     # user/local settings files are not read
        "--strict-mcp-config", "--mcp-config", json.dumps(mcp),  # only the fake server
        "--allowedTools", "mcp__deskapi",   # its tools run without a permission prompt
        "--no-session-persistence",
        "--max-budget-usd", "0.50",
    ]  # fmt: skip
    env = {k: v for k, v in os.environ.items() if k != "ENABLE_TOOL_SEARCH"}
    if MODES[mode] is not None:
        env["ENABLE_TOOL_SEARCH"] = MODES[mode]
    print(f"run  {measure}/{out.name}", flush=True)
    try:
        result = subprocess.run(
            cmd,
            cwd=base,
            env=env,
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
    p.add_argument("--measures", default="context,call,task")
    p.add_argument("--runs", type=int, help="override the default runs per cell")
    p.add_argument("--model", default="haiku")
    args = p.parse_args()
    for name in FORBIDDEN_ENV:
        if name in os.environ:
            p.error(f"unset {name} first: it changes what this experiment measures")
    global VERSION
    VERSION = claude_version()
    measures = args.measures.split(",")
    for m in measures:
        if m not in PLAN:
            p.error(f"unknown measure: {m}")
    base = Path(tempfile.mkdtemp(prefix="e3-"))  # empty working directory, not a project
    try:
        for measure in measures:
            counts, modes, prompts, runs = PLAN[measure]
            for n in range(1, (args.runs or runs) + 1):
                for mode in modes:
                    for tools in counts:
                        for pid, prompt in prompts.items():
                            run_one(base, args.model, measure, mode, tools, pid, prompt, n)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
