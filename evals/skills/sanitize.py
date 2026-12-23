"""Make raw `claude -p` stream-json output safe to commit, and check that it is.

Adapted from research/experiments/e2-similar-skills/sanitize.py. Shared by the trigger and
quality evals:
- paths: the temporary eval project becomes $EVAL_TMP, the home folder ~, the scratch dir
  $SCRATCH;
- the init event keeps the DeskAPI skill names and reduces every other skill, plugin, agent,
  command and MCP server to a count;
- rate-limit events (account usage) are dropped.

Usage:  python3 sanitize.py DIR            # check every file under DIR, exit 1 on a leak
        python3 sanitize.py DIR --rewrite  # re-sanitize the .jsonl files first
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

TEMP_PREFIX = "skilleval-"  # every eval project lives in a mkdtemp(prefix=TEMP_PREFIX) dir
TEST_SKILL_PREFIX = "deskapi-"

INIT_KEEP = {
    "type", "subtype", "cwd", "original_cwd", "session_id", "uuid", "tools", "model",
    "permissionMode", "claude_code_version", "output_style", "additional_directories",
    "test_skills",
}  # fmt: skip
COUNT_ONLY = ("mcp_servers", "plugins", "agents", "slash_commands")
DROP_EVENTS = {"rate_limit_event"}

PATH_RULES = [
    (re.compile(r"/private\$EVAL_TMP"), "$EVAL_TMP"),
    (re.compile(r"/private/tmp/claude-\d+/"), "$SCRATCH/"),
    (
        re.compile(r"-?(?:private-)?var-folders-[A-Za-z0-9_-]*?-T-" + TEMP_PREFIX + r"[a-z0-9_]+"),
        "-EVAL_TMP",
    ),
    (
        re.compile(r"(?:/private)?/var/folders/[^\"\s]*?/T/" + TEMP_PREFIX + r"[a-z0-9_]+"),
        "$EVAL_TMP",
    ),
    (re.compile(r"(?:/private)?/tmp/" + TEMP_PREFIX + r"[a-z0-9_]+"), "$EVAL_TMP"),
    (re.compile(r"/Users/[^/\"\s]+"), "~"),
    (re.compile(r"/home/[^/\"\s]+"), "~"),
    (re.compile(r"/tmp/cc-socks/[^\"\s]+"), "$SOCKET"),
]

# Synthetic addresses in DeskAPI's own code, seed and tests are fine; any other address is a
# leak. An address must end in a real top-level domain, so decorators in quoted code
# (`\n@router.get`, `@pytest.mark.parametrize`) don't count.
# placeholder domains models write in answers ("analyst@yourcompany.com") are not data
SAFE_EMAIL_DOMAINS = (
    r"(?i:example\.(?:com|org|net)|deskapi\.(?:example|test|local)|anthropic\.com"
    r"|(?:your-?)?(?:company|domain|org)\.(?:com|org))"
)
REAL_TLDS = r"(?:com|org|net|io|dev|ai|app|me|co|ua|uk|de|eu|info|biz|edu|gov|us|ca|pl)"
LEAK_PATTERNS = [
    re.compile(p)
    for p in (
        r"/Users/", r"/home/", r"/private\b", r"/var/folders", r"var-folders",
        r"claude-\d{3,}/", r"cc-socks", r"rate_limit_info", r"usage_limit_reached",
        r"rate_limit_event", r"utilization", r"resets \d",
        r"mcp__claude_ai_", r"cc-plugin-",
        r"(?<![\\\w.+-])[\w.+-]+@(?!" + SAFE_EMAIL_DOMAINS + r"\b)"
        r"[\w-]+(?:\.[\w-]+)*\." + REAL_TLDS + r"\b",
    )
]  # fmt: skip


def redact_paths(text: str) -> str:
    for pattern, repl in PATH_RULES:
        text = pattern.sub(repl, text)
    return text


def redact_base(text: str, base: Path) -> str:
    """Replace one known temp dir (as given and resolved, and Claude's dash-encoded form)."""
    for real in sorted({str(base), str(base.resolve())}, key=len, reverse=True):
        text = text.replace(real, "$EVAL_TMP")
    encoded = {str(base).replace("/", "-"), str(base.resolve()).replace("/", "-")}
    for real in sorted(encoded, key=len, reverse=True):
        text = text.replace(real, "-EVAL_TMP")
    return redact_paths(text.replace(str(Path.home()), "~"))


def clean_event(event: dict) -> dict | None:
    if event.get("type") in DROP_EVENTS:
        return None
    if event.get("type") == "system" and event.get("subtype") == "init":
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


def check(raw: Path) -> int:
    bad = 0
    for f in sorted(raw.rglob("*")):
        if f.is_file() and (found := leaks(f.read_text(encoding="utf-8"))):
            bad += 1
            print(f"LEAK {f.relative_to(raw)}: {found[:5]}", file=sys.stderr)
    print(f"leak check: {bad} file(s) with leaks", file=sys.stderr if bad else sys.stdout)
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__, file=sys.stderr)
        return 2
    raw = Path(argv[0])
    if "--rewrite" in argv:
        for f in sorted(raw.rglob("*.jsonl")):
            f.write_text(sanitize_stream(f.read_text(encoding="utf-8")), encoding="utf-8")
    return check(raw)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
