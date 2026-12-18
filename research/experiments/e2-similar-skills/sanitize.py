"""Make raw run output safe to commit, and check that it is.

Adapted from E1's sanitize.py: same rules, with the E2 temp-dir prefix, and the init event's
skill list kept for the test skills (their names are part of the experiment) while every
other skill (built-in or from the author's plugins) is reduced to a count.

Usage:  python3 sanitize.py            # check results/raw/, exit 1 on any leak
        python3 sanitize.py --rewrite  # re-sanitize files already in results/raw/
"""

import json
import re
import sys
from pathlib import Path

RAW = Path(__file__).resolve().parent / "results" / "raw"
TEST_SKILL_PREFIX = "refund-"  # every test skill's name starts with this

INIT_KEEP = {
    "type", "subtype", "cwd", "original_cwd", "session_id", "uuid", "tools", "model",
    "permissionMode", "claude_code_version", "output_style", "additional_directories",
    "test_skills",
}  # fmt: skip
COUNT_ONLY = ("mcp_servers", "plugins", "agents", "slash_commands")
DROP_EVENTS = {"rate_limit_event"}  # account usage, irrelevant to the experiment

PATH_RULES = [
    (re.compile(r"/private\$E2_TMP"), "$E2_TMP"),
    (re.compile(r"/private/tmp/claude-\d+/"), "$SCRATCH/"),
    (re.compile(r"-?(?:private-)?var-folders-[A-Za-z0-9_-]*?-T-e2-[a-z0-9_]+"), "-E2_TMP"),
    (re.compile(r"(?:/private)?/var/folders/[^\"\s]*?/T/e2-[a-z0-9_]+"), "$E2_TMP"),
    (re.compile(r"/Users/[^/\"\s]+"), "~"),
    (re.compile(r"/home/[^/\"\s]+"), "~"),
    (re.compile(r"/tmp/cc-socks/[^\"\s]+"), "$SOCKET"),
]

LEAK_PATTERNS = [
    re.compile(p)
    for p in (
        r"/Users/", r"/home/", r"/private\b", r"/var/folders", r"var-folders",
        r"claude-\d{3,}/", r"cc-socks", r"[\w.+-]+@[\w-]+\.[a-z]{2,}",
        r"rate_limit", r"utilization", r"mcp__claude_ai_", r"cc-plugin-",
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
        if isinstance(kept.get("tools"), list):
            kept["tools"] = [t for t in event["tools"] if not t.startswith("mcp__")]
            removed = len(event["tools"]) - len(kept["tools"])
            kept["mcp_tools_count"] = kept.get("mcp_tools_count", 0) + removed
        if isinstance(event.get("skills"), list):
            names = [s if isinstance(s, str) else str(s.get("name")) for s in event["skills"]]
            kept["test_skills"] = [n for n in names if n.startswith(TEST_SKILL_PREFIX)]
            kept["other_skills_count"] = len(names) - len(kept["test_skills"])
        for k in COUNT_ONLY:
            if isinstance(event.get(k), list):
                kept[f"{k}_count"] = len(event[k])
            elif k in event:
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
    for f in sorted(raw.rglob("*")):
        if f.is_file() and (found := leaks(f.read_text())):
            bad += 1
            print(f"LEAK {f.relative_to(raw)}: {found[:5]}", file=sys.stderr)
    print(f"leak check: {bad} file(s) with leaks", file=sys.stderr if bad else sys.stdout)
    return 1 if bad else 0


def main() -> int:
    if "--rewrite" in sys.argv:
        for f in sorted(RAW.rglob("*.jsonl")):
            f.write_text(sanitize_stream(f.read_text()))
    return check()


if __name__ == "__main__":
    sys.exit(main())
