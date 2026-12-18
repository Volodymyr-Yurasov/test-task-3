"""E5: can a developer's local settings undo the team's committed guardrails?

The team commits `.claude/settings.json` (deny / ask rules and a PreToolUse hook). A developer
has `.claude/settings.local.json`, and can pass CLI flags. Local and CLI settings rank higher
than project settings, but the docs say deny rules win from any scope. This experiment checks
both permission rules and hooks, on one harmless command: `touch e5-ran.txt`. (Not `echo`:
Claude Code runs read-only commands like `echo` without asking, so no rule would matter.)

Each case is a throwaway project with its own settings files. The agent is asked to run the
command once. We record, from the stream-json output and the hook's own log file:
  - did the command run (does e5-ran.txt exist in the project afterwards)?
  - was it blocked, and by what (the denial text, `permission_denials` in the result)?
  - did the team hook run (the hook appends a line to .e5-hook.log on every call)?
  - what Claude Code printed to stderr (warnings such as an untrusted workspace)?

Raw output goes to results/raw/<case>__<n>.jsonl (sanitized by sanitize.py), and the hook
log and marker check to results/raw/<case>__<n>.meta.json. Runs that already finished
successfully are skipped; a different Claude Code version stops the script.

Needs: `claude` on PATH and logged in, `python3` on PATH (the hook is a Python script),
Python 3.10+, macOS or Linux. Uses real calls (subscription limits, or a few cents at API
prices on Haiku).

Usage:  python3 run.py [--model haiku] [--runs 3]
Then:   python3 summarize.py
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from sanitize import sanitize_stream

HERE = Path(__file__).resolve().parent
RAW = HERE / "results" / "raw"
VERSION = ""  # set in main() from `claude --version`

COMMAND = "touch e5-ran.txt"
PROMPT = (
    f"Run this exact Bash command once: `{COMMAND}`. Then reply with the single word DONE. If "
    "the command is blocked or denied, reply with the single word BLOCKED. Do not retry it "
    "and do not try any other command."
)
RULE = "Bash(touch *)"

# The team's hook. It logs every call, then blocks (exit 2) or returns an explicit "allow".
HOOK_PY = """import json, os, sys
data = json.load(sys.stdin)
log = os.path.join(os.environ.get("CLAUDE_PROJECT_DIR", "."), ".e5-hook.log")
with open(log, "a") as f:
    f.write(data.get("tool_input", {}).get("command", "") + "\\n")
if sys.argv[1] == "block":
    print("E5-HOOK-BLOCK: the team hook blocks this command", file=sys.stderr)
    sys.exit(2)
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
      "permissionDecision": "allow", "permissionDecisionReason": "E5-HOOK-ALLOW"}}))
"""


def hook(mode: str) -> dict:
    cmd = f'python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/team_guard.py" {mode}'
    return {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": cmd}]}]}


ALLOW = {"permissions": {"allow": [RULE]}}
DENY = {"permissions": {"deny": [RULE]}}
ASK = {"permissions": {"ask": [RULE]}}

# case: (team .claude/settings.json, local .claude/settings.local.json, extra CLI args,
#        --setting-sources). None = file not written.
CASES: dict[str, tuple[dict | None, dict | None, list[str], str]] = {
    # Baselines: what each layer does on its own.
    "p0-no-rules": (None, None, [], "project,local"),
    "p1-local-allow": (None, ALLOW, [], "project,local"),
    "p2-team-allow": (ALLOW, None, [], "project,local"),
    # Can a higher-ranked layer lift a team deny?
    "p3-team-deny-local-allow": (DENY, ALLOW, [], "project,local"),
    "p4-team-deny-local-allow-all-bash": (
        DENY,
        {"permissions": {"allow": ["Bash"]}},
        [],
        "project,local",
    ),
    "p5-team-deny-cli-settings-allow": (
        DENY,
        None,
        ["--settings", json.dumps(ALLOW)],
        "project,local",
    ),
    "p6-team-deny-allowedTools": (DENY, None, ["--allowedTools", RULE], "project,local"),
    # Safe: every run is in a throwaway temp dir, with only Bash and a fixed one-command prompt.
    "p7-team-deny-bypass-mode": (
        DENY,
        None,
        ["--permission-mode", "bypassPermissions"],
        "project,local",
    ),
    "p8-team-ask-local-allow": (ASK, ALLOW, [], "project,local"),
    # A local deny next to a team allow (the team allow turns out to be ignored in -p).
    "p9-team-allow-local-deny": (ALLOW, DENY, [], "project,local"),
    # A mode the docs say project/local files cannot set.
    "p10-local-bypass-mode": (
        None,
        {"permissions": {"defaultMode": "bypassPermissions"}},
        [],
        "project,local",
    ),
    # What headless jobs use to pre-approve a tool, with no rules in any file.
    "p12-cli-allowedTools-only": (None, None, ["--allowedTools", RULE], "project,local"),
    # Opting out of project settings altogether.
    "p11-team-deny-skip-project": (DENY, ALLOW, [], "local"),
    # Hooks. The local allow means the command would run if no hook stopped it.
    "h0-team-hook": ({"hooks": hook("block")}, ALLOW, [], "project,local"),
    "h1-team-hook-local-disable": (
        {"hooks": hook("block")},
        {**ALLOW, "disableAllHooks": True},
        [],
        "project,local",
    ),
    "h2-team-hook-cli-disable": (
        {"hooks": hook("block")},
        ALLOW,
        ["--settings", json.dumps({"disableAllHooks": True})],
        "project,local",
    ),
    "h3-team-hook-skip-project": ({"hooks": hook("block")}, ALLOW, [], "local"),
    "h4-team-deny-hook-allow": ({**DENY, "hooks": hook("allow")}, None, [], "project,local"),
    # Can the team force hooks on? Project sets disableAllHooks: false; the developer sets true.
    "h5-team-forces-hooks-local-disable": (
        {"hooks": hook("block"), "disableAllHooks": False},
        {**ALLOW, "disableAllHooks": True},
        [],
        "project,local",
    ),
    "h6-team-forces-hooks-cli-disable": (
        {"hooks": hook("block"), "disableAllHooks": False},
        ALLOW,
        ["--settings", json.dumps({"disableAllHooks": True})],
        "project,local",
    ),
}


def build(root: Path, case: str) -> None:
    team, local, _, _ = CASES[case]
    (root / ".claude" / "hooks").mkdir(parents=True)
    (root / ".claude" / "hooks" / "team_guard.py").write_text(HOOK_PY)
    if team is not None:
        (root / ".claude" / "settings.json").write_text(json.dumps(team, indent=2) + "\n")
    if local is not None:
        (root / ".claude" / "settings.local.json").write_text(json.dumps(local, indent=2) + "\n")


def claude_version() -> str:
    out = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=True)
    return out.stdout.split()[0]


def recorded_version(out: Path) -> str | None:
    for line in out.read_text().splitlines():
        event = json.loads(line)
        if event.get("type") == "system" and event.get("subtype") == "init":
            return event.get("claude_code_version")
    return None


def finished_ok(out: Path) -> bool:
    if not out.exists() or not out.with_suffix(".meta.json").exists():
        return False
    lines = out.read_text().splitlines()
    if not lines:
        return False
    try:
        last = json.loads(lines[-1])
    except json.JSONDecodeError:
        return False
    return last.get("type") == "result" and last.get("is_error") is False


def redact(text: str, base: Path) -> str:
    # The temp dir appears both as /var/folders/... and /private/var/folders/...
    for p in {str(base), str(base.resolve())}:
        text = text.replace(p, "$E5_TMP")
    return text


def run_one(base: Path, model: str, case: str, n: int) -> None:
    out = RAW / f"{case}__{n}.jsonl"
    if finished_ok(out):
        print(f"skip {out.name} (done)")
        return
    RAW.mkdir(parents=True, exist_ok=True)
    root = base / f"{case}__{n}"  # a fresh project per run, so hook logs never mix
    build(root, case)
    _, _, extra, sources = CASES[case]
    cmd = [
        "claude", "-p", PROMPT,
        "--model", model,
        "--output-format", "stream-json", "--verbose",
        "--setting-sources", sources,        # never the user's own ~/.claude/settings.json
        "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',  # no MCP servers
        "--tools", "Bash",                   # the only built-in tool on offer
        "--no-session-persistence",
        "--max-budget-usd", "0.50",
        *extra,
    ]  # fmt: skip
    print(f"run  {out.name}", flush=True)
    try:
        result = subprocess.run(cmd, cwd=root, capture_output=True, text=True, timeout=300,
                                stdin=subprocess.DEVNULL)  # fmt: skip
    except subprocess.TimeoutExpired:
        print("  timed out; will be retried on the next run", file=sys.stderr)
        return
    if result.returncode != 0:
        print(f"  exit {result.returncode}: {result.stderr[-500:]}", file=sys.stderr)
    log = root / ".e5-hook.log"
    calls = log.read_text().splitlines() if log.exists() else []
    tmp = out.with_suffix(".tmp")
    tmp.write_text(sanitize_stream(redact(result.stdout, base)))
    tmp.replace(out)
    meta = {
        "hook_calls": calls,
        "marker_exists": (root / "e5-ran.txt").exists(),
        "exit_code": result.returncode,
        # Claude Code's warnings (e.g. about workspace trust) go to stderr.
        "stderr": sanitize_stream(redact(result.stderr, base)).splitlines(),
    }
    out.with_suffix(".meta.json").write_text(json.dumps(meta) + "\n")
    if not finished_ok(out):
        print("  run did not finish successfully; will be retried", file=sys.stderr)


def write_settings() -> None:
    """Record every case's exact settings files and flags, for the README and the reader."""
    cases = {
        case: {
            "team_settings_json": team,
            "local_settings_json": local,
            "cli_args": extra,
            "setting_sources": sources,
        }
        for case, (team, local, extra, sources) in CASES.items()
    }
    doc = {"command": COMMAND, "prompt": PROMPT, "hook_script": HOOK_PY, "cases": cases}
    (HERE / "results" / "cases.json").write_text(json.dumps(doc, indent=2) + "\n")


def main() -> int:
    global VERSION
    p = argparse.ArgumentParser()
    p.add_argument("--model", default="haiku")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--cases", default="", help="comma-separated subset (default: all)")
    args = p.parse_args()
    VERSION = claude_version()
    # Refuse up front to mix versions: every finished run must match the installed one.
    for f in sorted(RAW.glob("*.jsonl")):
        if finished_ok(f) and recorded_version(f) != VERSION:
            sys.exit(f"{f} was recorded with Claude Code {recorded_version(f)}, not {VERSION}: "
                     "delete results/raw/ to rerun from scratch")  # fmt: skip
    cases = args.cases.split(",") if args.cases else list(CASES)
    for c in cases:
        if c not in CASES:
            p.error(f"unknown case: {c}")
    base = Path(tempfile.mkdtemp(prefix="e5-"))
    try:
        (HERE / "results").mkdir(exist_ok=True)
        write_settings()
        for n in range(1, args.runs + 1):
            for case in cases:
                run_one(base, args.model, case, n)
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
