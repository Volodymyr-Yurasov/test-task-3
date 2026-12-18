"""Make raw run output safe to commit, and check that it is.

Raw stream-json output and hook logs contain machine paths (temp dir, home, scratchpad, uid)
and, in the `system/init` event, details of the author's account (connected claude.ai MCP
servers, plugins, skills, rate-limit usage). We keep only what the analysis needs.

Usage:  python3 sanitize.py            # check results/raw/, exit 1 on any leak
        python3 sanitize.py --rewrite  # re-sanitize files already in results/raw/
"""

import json
import re
import sys
from pathlib import Path

RAW = Path(__file__).resolve().parent / "results" / "raw"

# system/init fields we keep; everything else is dropped. List-valued fields that describe
# the author's environment are reduced to a count (see COUNT_ONLY).
INIT_KEEP = {
    "type", "subtype", "cwd", "original_cwd", "session_id", "uuid", "tools", "model",
    "permissionMode", "claude_code_version", "output_style", "additional_directories",
}  # fmt: skip
COUNT_ONLY = ("mcp_servers", "plugins", "skills", "agents", "slash_commands")
DROP_EVENTS = {"rate_limit_event"}  # account usage, irrelevant to the experiment

PATH_RULES = [
    # A resolved temp path whose unresolved part was already replaced
    (re.compile(r"/private\$E1_TMP"), "$E1_TMP"),
    # Claude Code's per-project scratch dir: /private/tmp/claude-<uid>/<encoded cwd>/...
    (re.compile(r"/private/tmp/claude-\d+/"), "$SCRATCH/"),
    # Encoded temp path, as used in project dirs: -private-var-folders-...-T-e1-xxxx
    (re.compile(r"-?(?:private-)?var-folders-[A-Za-z0-9_-]*?-T-e1-[a-z0-9_]+"), "-E1_TMP"),
    # Plain temp path, if any survived the exact-match replacement in run.py
    (re.compile(r"(?:/private)?/var/folders/[^\"\s]*?/T/e1-[a-z0-9_]+"), "$E1_TMP"),
    (re.compile(r"/Users/[^/\"\s]+"), "~"),
    (re.compile(r"/home/[^/\"\s]+"), "~"),
    (re.compile(r"/tmp/cc-socks/[^\"\s]+"), "$SOCKET"),
]

LEAK_PATTERNS = [
    re.compile(p)
    for p in (
        r"/Users/", r"/home/", r"/private\b", r"/var/folders", r"var-folders",
        r"claude-\d{3,}/", r"cc-socks", r"[\w.+-]+@[\w-]+\.[a-z]{2,}",
        r"rate_limit", r"utilization", r"mcp__claude_ai_",
    )
]  # fmt: skip


def redact_paths(text: str) -> str:
    for pattern, repl in PATH_RULES:
        text = pattern.sub(repl, text)
    return text


def clean_event(event: dict) -> dict | None:
    if event.get("type") in DROP_EVENTS:
        return None
    if event.get("type") == "system" and event.get("subtype") == "init":
        # Keep *_count keys too, so sanitizing already-sanitized output is a no-op.
        kept = {k: v for k, v in event.items() if k in INIT_KEEP or k.endswith("_count")}
        if isinstance(kept.get("tools"), list):  # MCP tool names reveal the account's connectors
            kept["tools"] = [t for t in event["tools"] if not t.startswith("mcp__")]
            kept["mcp_tools_count"] = (
                kept.get("mcp_tools_count", 0) + len(event["tools"]) - len(kept["tools"])
            )
        for k in COUNT_ONLY:
            if isinstance(event.get(k), list):
                kept[f"{k}_count"] = len(event[k])
            elif k in event:  # unexpected shape: record it rather than drop it silently
                kept[f"{k}_count"] = None
                kept[f"{k}_type"] = type(event[k]).__name__
        return kept
    return event


def sanitize_stream(text: str) -> str:
    """Sanitize stream-json output (one JSON event per line)."""
    out = []
    for line in redact_paths(text).splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue
        cleaned = clean_event(event)
        if cleaned is not None:
            out.append(json.dumps(cleaned, ensure_ascii=False))
    return "\n".join(out) + ("\n" if out else "")


def leaks(text: str) -> list[str]:
    return sorted({m.group(0) for p in LEAK_PATTERNS for m in p.finditer(text)})


def check(raw: Path = RAW) -> int:
    bad = 0
    for f in sorted(raw.glob("*")):
        found = leaks(f.read_text())
        if found:
            bad += 1
            print(f"LEAK {f.name}: {found[:5]}", file=sys.stderr)
    print(f"leak check: {bad} file(s) with leaks", file=sys.stderr if bad else sys.stdout)
    return 1 if bad else 0


def main() -> int:
    if "--rewrite" in sys.argv:
        for f in sorted(RAW.glob("*.jsonl")):
            text = f.read_text()
            is_hooks = f.name.endswith(".hooks.jsonl")
            f.write_text(redact_paths(text) if is_hooks else sanitize_stream(text))
    return check()


if __name__ == "__main__":
    sys.exit(main())
