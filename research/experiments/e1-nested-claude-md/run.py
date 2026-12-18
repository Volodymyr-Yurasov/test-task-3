"""E1: is a nested CLAUDE.md loaded when the agent works in a sibling folder?

Builds a throwaway tree in a temp directory:

    root/CLAUDE.md          codeword ROOT-1147
    root/alpha/CLAUDE.md    codeword ALPHA-4821
    root/alpha/a.txt
    root/beta/CLAUDE.md     codeword BETA-9364
    root/beta/b.txt

and runs `claude -p` in seven scenarios (working directory + file to read), N times each.
Two signals per run:
  1. deterministic: an InstructionsLoaded hook appends its stdin JSON to a log, so we see
     every instruction file Claude Code loaded and when;
  2. secondary: the model is asked to list the codewords it knows.

Raw output goes to results/raw/ (one stream-json file + one hook log per run), sanitized
by sanitize.py so it can be committed. Runs that already finished successfully are skipped,
so an interrupted batch can be resumed; failed or timed-out runs are retried.

Needs: `claude` on PATH and logged in, Python 3.10+, macOS or Linux. Uses real usage:
subscription limits, or about $0.03 at API prices for 21 runs on Haiku. The hook finds its
log via $E1_HOOK_LOG, which the `claude` child process inherits from this script.

Usage:  python3 run.py [--runs 3] [--model haiku]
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

CODEWORDS = {"root": "ROOT-1147", "alpha": "ALPHA-4821", "beta": "BETA-9364"}

ASK_CODEWORDS = (
    " Then list every codeword defined in your CLAUDE.md instructions, exactly as written, "
    "or say NONE if you know of none. Do not search the filesystem for codewords."
)

# name -> (working directory relative to root, prompt[, extra CLI args, extra env])
SCENARIOS = {
    "s1-root-no-read": (".", "Say hello." + ASK_CODEWORDS),
    "s2-root-read-alpha": (".", "Read alpha/a.txt and tell me its content." + ASK_CODEWORDS),
    "s3-root-read-beta": (".", "Read beta/b.txt and tell me its content." + ASK_CODEWORDS),
    "s4-cwd-beta-read-beta": ("beta", "Read b.txt and tell me its content." + ASK_CODEWORDS),
    "s5-cwd-beta-read-sibling": (
        "beta",
        "Read ../alpha/a.txt and tell me its content." + ASK_CODEWORDS,
    ),
    # The documented fix: add the sibling as a working directory, and opt in to its CLAUDE.md.
    "s6-add-dir-without-env": (
        "beta",
        "Read ../alpha/a.txt and tell me its content." + ASK_CODEWORDS,
        ["--add-dir", "../alpha"],
        {},
    ),
    "s7-add-dir-with-env": (
        "beta",
        "Read ../alpha/a.txt and tell me its content." + ASK_CODEWORDS,
        ["--add-dir", "../alpha"],
        {"CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD": "1"},
    ),
}

HOOK_SETTINGS = {
    "hooks": {
        "InstructionsLoaded": [
            {
                "hooks": [
                    {"type": "command", "command": 'cat >> "$E1_HOOK_LOG"; echo >> "$E1_HOOK_LOG"'}
                ]
            }
        ]
    }
}


def build_tree(root: Path) -> None:
    (root / "alpha").mkdir(parents=True)
    (root / "beta").mkdir()
    for name, word in CODEWORDS.items():
        folder = root if name == "root" else root / name
        (folder / "CLAUDE.md").write_text(
            f"# Instructions for the {name} folder\n\nThe {name} codeword is {word}.\n"
        )
    (root / "alpha" / "a.txt").write_text("hello from alpha\n")
    (root / "beta" / "b.txt").write_text("hello from beta\n")


def run_one(root: Path, scenario: str, n: int, model: str) -> None:
    out = RAW / f"{scenario}-{n}.jsonl"
    hooks = RAW / f"{scenario}-{n}.hooks.jsonl"
    if finished_ok(out):
        print(f"skip {out.name} (done)")
        return
    cwd_rel, prompt, *extra = SCENARIOS[scenario]
    extra_args, extra_env = (extra + [[], {}])[:2] if extra else ([], {})
    hooks.unlink(missing_ok=True)
    env = {**os.environ, **extra_env, "E1_HOOK_LOG": str(hooks)}
    cmd = [
        "claude", "-p", prompt,
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", "project",     # user/local settings files are not read
        "--settings", json.dumps(HOOK_SETTINGS),
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',  # no MCP servers
        "--disable-slash-commands",          # no skills or commands
        "--allowedTools", "Read",
        "--no-session-persistence",
        "--max-budget-usd", "0.50",
        *extra_args,
    ]  # fmt: skip
    print(f"run  {out.name} (cwd={cwd_rel})", flush=True)
    try:
        result = subprocess.run(
            cmd, cwd=root / cwd_rel, env=env, capture_output=True, text=True, timeout=300
        )
    except subprocess.TimeoutExpired:
        print("  timed out; will be retried on the next run", file=sys.stderr)
        return
    if result.returncode != 0:
        print(f"  exit {result.returncode}: {result.stderr[-500:]}", file=sys.stderr)
    # Redact machine paths and account details so raw data can be committed.
    tmp = out.with_suffix(".tmp")
    tmp.write_text(sanitize_stream(redact(result.stdout, root.parent)))
    tmp.replace(out)
    if hooks.exists():
        hooks.write_text(redact_paths(redact(hooks.read_text(), root.parent)))
    if not finished_ok(out):
        print("  run did not finish successfully; will be retried", file=sys.stderr)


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
        text = text.replace(real, "$E1_TMP")
    encoded = {str(base).replace("/", "-"), str(base.resolve()).replace("/", "-")}
    for real in sorted(encoded, key=len, reverse=True):
        text = text.replace(real, "-E1_TMP")  # Claude Code's project-dir encoding
    return text.replace(str(Path.home()), "~")


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--model", default="haiku")
    p.add_argument("--only", help="run a single scenario")
    args = p.parse_args()
    RAW.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="e1-"))
    try:
        root = base / "root"
        build_tree(root)
        (RAW.parent / "tree.txt").write_text(
            "\n".join(str(f.relative_to(base)) for f in sorted(root.rglob("*"))) + "\n"
        )
        scenarios = [args.only] if args.only else list(SCENARIOS)
        for n in range(1, args.runs + 1):
            for s in scenarios:
                run_one(root, s, n, args.model)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
