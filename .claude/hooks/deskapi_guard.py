#!/usr/bin/env python3
"""PreToolUse guard for the DeskAPI repo (Claude Code hook, stdlib only).

Wired in .claude/settings.json. Claude Code sends the hook input as JSON on stdin; the guard
answers with hookSpecificOutput.permissionDecision ("ask" or "deny") on stdout, or prints
nothing to leave the call to the normal permission rules. See
https://code.claude.com/docs/en/hooks#pretooluse-decision-control.

What it does:

1. deskapi MCP write tools (refund_order, create_promo_code, resend_receipt):
   - "deny" when no human can be asked (permission_mode dontAsk or bypassPermissions) or the
     mode is missing or unknown (fail closed);
   - "deny" for confirm=true without confirm_amount_cents on refund_order (the server
     would refuse it too; this only saves a round trip);
   - otherwise "ask", so a person confirms each call, also for plugin-namespaced copies
     of the server that the settings ask rules do not name;
   - every call is appended to .local/mcp-audit.log (JSON lines, no reason text, no
     tokens, no environment; 0600, symlinks refused). If the line cannot be written, the
     call is denied.
2. Bash and Monitor: "deny" for commands that use DESKAPI_TOKEN, a dk_/mcp_ token or an env
   dump, or touch .local/, .env (not .env.example) or tokens*.json. When a network client
   runs (curl, wget, HTTPie, nc, httpx/requests, `docker … exec`, a Monitor WebSocket), also
   for auth headers and for DeskAPI's address (127.0.0.1/localhost/host.docker.internal
   :8010, api:8000, the DESKAPI_URL host). git commit/tag messages are not scanned for
   paths or headers.
3. Read/Edit/Write/NotebookEdit/Grep/Glob: "deny" for paths in .local/, .env files (not
   .env.example) and tokens*.json. Second layer behind the permissions.deny rules.

This is string matching on what Claude writes. It is easy to get around (variables,
base64, a script written to disk first) and is not a security boundary: the deny rules,
the MCP server and DeskAPI's own role checks are. It catches the obvious, honest-mistake
and prompt-injected forms, and tells the model what to use instead.

Input that is not a JSON object exits 2 (blocks the call).
Env: DESKAPI_GUARD_AUDIT_LOG overrides the log path (tests); DESKAPI_URL adds a base URL.
"""

from __future__ import annotations

import errno
import json
import os
import re
import stat
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

WRITE_TOOL_RE = re.compile(
    # deskapi, or deskapi-<suffix> / deskapi_<suffix> (make dev-http's deskapi-http,
    # README's deskapi-http-manual).
    r"^mcp__(?:plugin_.+_)?deskapi(?:[-_][A-Za-z0-9_-]+)?"
    r"__(refund_order|create_promo_code|resend_receipt)$"
)
# Modes from https://code.claude.com/docs/en/hooks#common-input-fields. Claude Code shows
# an ask-rule prompt in these modes; in a `claude -p` run with nobody to answer, it denies.
HUMAN_MODES = {"default", "acceptEdits", "auto", "plan"}
# No human is asked: dontAsk auto-denies prompts; bypassPermissions is meant for
# unattended containers. Money and e-mail tools do not run there.
NO_HUMAN_MODES = {"dontAsk", "bypassPermissions"}

FILE_TOOLS = {"Read", "Edit", "Write", "NotebookEdit", "Grep", "Glob"}

USE_MCP = (
    "Use the deskapi MCP tools instead (mcp__deskapi__whoami, search_orders, get_order, "
    "explain_price, list_reservations, get_sales_report; writes via refund_order, "
    "create_promo_code, resend_receipt with a human approving). They hold the token for "
    "you; the token and raw API are off limits to the agent."
)

# --- Bash patterns -----------------------------------------------------------------------

_B = r"(?:^|[\s'\"=:/(<>|;&`,])"  # what may precede a .env path (a "/" too: ../x/.env)
_B_LOCAL = r"(?:^|[\s'\"=:(<>|;&`,])"  # .local after "/" is checked apart (~/.local is fine)
_E = r"(?=$|[\s'\"|;&)<>`,])"  # what may follow a path

# Checked on the whole command: a token or its variable in a commit message is still a leak
# (and "$DESKAPI_TOKEN" inside double quotes expands).
BASH_TOKEN_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(
            r"\$\{?DESKAPI_TOKEN\b|\bDESKAPI_TOKEN=|\bprintenv\b[^|;&]*\bDESKAPI_TOKEN\b"
            r"|environ\b[^\n]{0,40}DESKAPI_TOKEN|getenv\([^)]*DESKAPI_TOKEN"
        ),
        "reads or sets DESKAPI_TOKEN",
    ),
    (re.compile(r"\b(?:dk|mcp)_[A-Za-z0-9_-]{40,}"), "contains a dk_/mcp_ token"),
    (
        re.compile(
            r"(?:^|[;&|(`]|&&|\|\|)\s*(?:env|printenv|export\s+-p|set|declare\s+-x)\s*"
            r"(?=$|[|;&>)`])"
        ),
        "dumps the environment (it holds DESKAPI_TOKEN)",
    ),
]

# Checked on the command without git commit/tag messages.
BASH_PATH_RULES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(_B_LOCAL + r"(?:\./)?\.local(?:/|" + _E + ")"),
        "touches .local/ (tokens, seed data, audit log)",
    ),
    (
        re.compile(_B + r"\.env(?:\.(?!example" + _E + r")[\w.-]+)?" + _E),
        "touches a .env file",
    ),
    (
        re.compile(r"(?:^|[\s'\"=:/(<>|;&`])[\w.-]*tokens[\w.-]*\.json\b"),
        "touches a tokens*.json file",
    ),
]

# Checked only when the command (without messages) runs a network client.
BASH_NET_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bauthorization\s*:", re.I), "sets an Authorization header"),
    (
        re.compile(r"\bbearer\s+(?:\$|\"\$|dk_|mcp_|[A-Za-z0-9_.=-]{20,})", re.I),
        "sends a Bearer token",
    ),
]

NET_CLIENT_RE = re.compile(
    r"(?<![\w.:-])(?:curl|wget|xh|nc|ncat|socat|telnet|websocat|httpie)(?![\w.-])"
    r"|(?<![\w.:/-])https?(?=\s)"  # HTTPie: `http GET …`, not `http://`
    r"|\b(?:httpx|requests|urllib|aiohttp|axios)\b|\bfetch\(|\bWebSocket\("
)
DOCKER_EXEC_RE = re.compile(r"\bdocker\b[^;&|]*\bexec\b")
DEFAULT_BASES = [
    "127.0.0.1:8010",
    "localhost:8010",
    "0.0.0.0:8010",
    "[::1]:8010",
    "host.docker.internal:8010",
    "api:8000",
]
IN_CONTAINER_BASES = ["localhost:8000", "127.0.0.1:8000"]
DEFAULT_PORTS = {"http": 80, "ws": 80, "https": 443, "wss": 443}

_MSG_RE = re.compile(
    r"""(?<=\s)(?:-[a-zA-Z]*m|--message)(?:=|\s+)(?:"(?:[^"\\]|\\.)*"|'[^']*'|\S+)"""
)
# Group 1: the `<<EOF` operator; 4: the rest of that line (kept and scanned); 5: the body.
_HEREDOC_RE = re.compile(r"(<<-?\s*(['\"]?)(\w+)\2)([^\n]*)\n(.*?)^\s*\3\s*$", re.S | re.M)
# A segment whose command is git with a message-taking subcommand.
_GIT_MSG_SEG = re.compile(
    r"^\s*(?:[A-Za-z_]\w*=\S*\s+)*(?:\S*/)?git\s(?:.*\s)?(?:commit|tag|notes|merge)(?:\s|$)",
    re.S,
)
_PLACEHOLDER = "\x00HEREDOC{}\x00"


def _split_segments(text: str) -> list[str]:
    """Split on ;, &&, ||, | and newlines outside quotes; separators stay as their own
    items so the text can be joined back unchanged."""
    out, cur, quote, i = [], [], "", 0
    while i < len(text):
        ch = text[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(text):
                cur.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif text.startswith(("&&", "||"), i):
            out += ["".join(cur), text[i : i + 2]]
            cur = []
            i += 1
        elif ch in ";|\n":
            out += ["".join(cur), ch]
            cur = []
        else:
            cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def strip_git_messages(command: str) -> str:
    """Drop the message texts of git commit/tag/notes/merge: `-m "…"`/`--message` values and
    heredoc bodies, but only in the git command's own segment. A message that mentions
    `.env` or `Authorization:` is prose, not an access; everything else is still scanned."""
    if "git" not in command:
        return command
    bodies: list[str] = []

    def park(m: re.Match[str]) -> str:
        line_start = command.rfind("\n", 0, m.start()) + 1
        before = _split_segments(command[line_start : m.start()])[-1]
        body_and_end = m.group(0)[m.end(4) - m.start() :]
        bodies.append("\nMSG" if _GIT_MSG_SEG.match(before) else body_and_end)
        return m.group(1) + m.group(4) + _PLACEHOLDER.format(len(bodies) - 1)

    text = _HEREDOC_RE.sub(park, command)
    parts = _split_segments(text)
    text = "".join(_MSG_RE.sub("-m MSG", p) if _GIT_MSG_SEG.match(p) else p for p in parts)
    for n, body in enumerate(bodies):
        text = text.replace(_PLACEHOLDER.format(n), body)
    return text


def _host_port_re(items: list[str]) -> re.Pattern[str]:
    alts = "|".join(re.escape(i) for i in items)
    return re.compile(r"(?<![\w.-])(?:" + alts + r")(?!\d)", re.I)


def _deskapi_url_targets() -> tuple[list[str], re.Pattern[str] | None]:
    """host:port from DESKAPI_URL (port from the scheme when absent), and a bare-host pattern
    when the URL had no explicit port (then `curl https://host/…` is DeskAPI too)."""
    url = os.environ.get("DESKAPI_URL", "").strip()
    if not url:
        return [], None
    try:
        parts = urlsplit(url if "//" in url else "//" + url)
        host, port = parts.hostname, parts.port
    except ValueError:
        return [], None
    if not host:
        return [], None
    shown = f"[{host}]" if ":" in host else host
    if port:
        return [f"{shown}:{port}"], None
    default = DEFAULT_PORTS.get(parts.scheme.lower())
    bases = [f"{shown}:{default}"] if default else []
    bare = re.compile(r"(?<![\w.-])" + re.escape(shown) + r"(?![\w-]|\.[\w-]|:\d)", re.I)
    return bases, bare


def check_bash(command: str, project_dir: str) -> str | None:
    """Return a reason to deny, or None."""
    for rx, what in BASH_TOKEN_RULES:
        if rx.search(command):
            return f"Blocked by deskapi_guard: the command {what}. {USE_MCP}"
    scan = strip_git_messages(command)
    for rx, what in BASH_PATH_RULES:
        if rx.search(scan):
            return f"Blocked by deskapi_guard: the command {what}. {USE_MCP}"
    if project_dir and (project_dir.rstrip("/") + "/.local") in scan:
        return f"Blocked by deskapi_guard: the command touches .local/. {USE_MCP}"
    home = os.path.expanduser("~").rstrip("/")
    for m in re.finditer(r"/\.local(?:/|" + _E + ")", scan):
        if not scan[: m.start()].endswith(("~", "$HOME", "${HOME}", home)):
            return f"Blocked by deskapi_guard: the command touches a project .local/. {USE_MCP}"

    docker_exec = bool(DOCKER_EXEC_RE.search(scan))
    if not (NET_CLIENT_RE.search(scan) or docker_exec):
        return None
    for rx, what in BASH_NET_RULES:
        if rx.search(scan):
            return f"Blocked by deskapi_guard: the command {what}. {USE_MCP}"
    extra, bare = _deskapi_url_targets()
    direct = (
        _host_port_re(DEFAULT_BASES + extra).search(scan)
        or (bare is not None and bare.search(scan))
        or re.search(r"\$\{?DESKAPI_URL\b", scan)
        or re.search(r"(?:^|\s):8010\b", scan)
        or (docker_exec and _host_port_re(IN_CONTAINER_BASES).search(scan))
    )
    if direct:
        return (
            "Blocked by deskapi_guard: the command calls DeskAPI directly, bypassing the "
            f"MCP server's limits, previews and audit. {USE_MCP}"
        )
    return None


def check_monitor(ti: dict, project_dir: str) -> str | None:
    """Monitor runs a shell command (same checks as Bash) or opens a WebSocket."""
    cmd = ti.get("command")
    if isinstance(cmd, str):
        return check_bash(cmd, project_dir)
    ws = ti.get("ws")
    url = ws.get("url") if isinstance(ws, dict) else None
    if isinstance(url, str):
        return check_bash(f"websocat {url}", project_dir)
    return "deskapi_guard: Monitor input has neither a command nor a ws.url."


# --- File tools --------------------------------------------------------------------------

_SECRET_PARTS = re.compile(r"(?:^|/)\.local(?:/|$)")
_SECRET_NAME = re.compile(r"^(?:\.env(?:\..+)?|[\w.-]*tokens[\w.-]*\.json)$")


def _home_local(p: str) -> bool:
    """~/.local (uv, pipx) is not a DeskAPI secret; a project's .local/ is."""
    home = os.path.expanduser("~").rstrip("/")
    return p.startswith("~/.local") or p.startswith(home + "/.local/") or p == home + "/.local"


def _secret_path(p: str) -> bool:
    p = p.replace("\\", "/")
    if _SECRET_PARTS.search(p) and not _home_local(p):
        return True
    name = p.rstrip("/").rsplit("/", 1)[-1]
    return bool(_SECRET_NAME.match(name)) and name != ".env.example"


def _glob_hits_secret(g: str) -> bool:
    g = g.replace("\\", "/")
    return bool(
        re.search(r"(?:^|/)\.local(?:/|$)", g)
        or re.search(r"(?:^|/)\.env", g)
        or "tokens" in g
        and g.endswith(".json")
    )


def check_file_tool(tool: str, ti: dict) -> str | None:
    paths = [ti.get(k) for k in ("file_path", "notebook_path", "path")]
    for p in paths:
        if isinstance(p, str) and p and _secret_path(p):
            return (
                f"Blocked by deskapi_guard: {tool} on {p.rsplit('/', 1)[-1] or p} is a secrets "
                f"path (.local/, .env, tokens*.json). {USE_MCP}"
            )
    for k in ("glob", "pattern") if tool in ("Grep", "Glob") else ():
        g = ti.get(k)
        if tool == "Grep" and k == "pattern":
            continue  # a regex for content, not a path
        if isinstance(g, str) and _glob_hits_secret(g):
            return f"Blocked by deskapi_guard: {tool} {k} {g!r} targets secrets. {USE_MCP}"
    return None


# --- MCP write tools ---------------------------------------------------------------------


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _bool(v):
    return v if isinstance(v, bool) else None


def _short(v, n=64):
    return v[:n] if isinstance(v, str) else None


def _items(v):
    if not isinstance(v, list):
        return None
    out = []
    for it in v[:50]:
        if isinstance(it, dict):
            out.append({k: _int(it.get(k)) for k in ("order_item_id", "quantity") if k in it})
        else:
            out.append(_int(it))
    return out


def audit_fields(tool: str, ti: dict) -> dict:
    if tool == "refund_order":
        reason = ti.get("reason")
        return {
            "order_id": _int(ti.get("order_id")),
            "items": _items(ti.get("items")),
            "confirm": _bool(ti.get("confirm", False)),
            "confirm_amount_cents": _int(ti.get("confirm_amount_cents")),
            # Length only: the reason may quote customer text (PII, injected prompts).
            "reason_len": len(reason) if isinstance(reason, str) else None,
        }
    if tool == "create_promo_code":
        kind = ti.get("kind")
        return {
            "code": _short(ti.get("code"), 64),
            "kind": kind if kind in ("percent", "fixed") else None,
            "percent_bp": _int(ti.get("percent_bp")),
            "amount_cents": _int(ti.get("amount_cents")),
            "max_uses": _int(ti.get("max_uses")),
            "confirm": _bool(ti.get("confirm", False)),
        }
    return {"order_id": _int(ti.get("order_id"))}


def audit_path(project_dir: str) -> Path:
    override = os.environ.get("DESKAPI_GUARD_AUDIT_LOG", "").strip()
    if override:
        return Path(override)
    root = Path(project_dir) if project_dir else Path(__file__).resolve().parents[2]
    return root / ".local" / "mcp-audit.log"


def write_audit(path: Path, record: dict) -> None:
    """Append one line. Refuses a symlinked log or log directory (O_NOFOLLOW, lstat) and
    resets the modes on every write, not only when the file is created."""
    parent = path.parent
    if parent.is_symlink():
        raise OSError(errno.ELOOP, "the log directory is a symlink")
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    st = os.lstat(parent)
    if not stat.S_ISDIR(st.st_mode):
        raise OSError(errno.ENOTDIR, "the log directory is not a directory")
    if st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) != 0o700:
        os.chmod(parent, 0o700)  # only a directory we own
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(path, flags, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(errno.EINVAL, "the log is not a regular file")
        os.fchmod(fd, 0o600)
        os.write(fd, (json.dumps(record, ensure_ascii=True, sort_keys=True) + "\n").encode())
    finally:
        os.close(fd)


def check_mcp_write(tool: str, data: dict, project_dir: str) -> tuple[str, str]:
    ti = data.get("tool_input")
    mode = data.get("permission_mode")
    if not isinstance(ti, dict):
        decision, reason = "deny", f"deskapi_guard: {tool} input is not an object."
        ti = {}
    elif mode in NO_HUMAN_MODES:
        decision = "deny"
        reason = (
            f"deskapi_guard: {tool} needs a person to approve it, and permission mode "
            f"{mode!r} asks nobody. Ask the staff member to run it in an interactive session."
        )
    elif mode not in HUMAN_MODES:
        decision = "deny"
        reason = f"deskapi_guard: unknown permission mode {mode!r}; {tool} is denied (fail closed)."
    elif (
        tool == "refund_order"
        and ti.get("confirm") is True
        and _int(ti.get("confirm_amount_cents")) is None
    ):
        decision = "deny"
        reason = (
            "deskapi_guard: refund_order with confirm=true needs confirm_amount_cents from a "
            "preview. Call it without confirm first and show the preview to the staff member."
        )
    else:
        decision = "ask"
        reason = f"deskapi_guard: {tool} changes data or sends e-mail; a person must approve it."

    record = {
        # timezone.utc, not datetime.UTC: the hook runs on the host python3 (may be 3.9).
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),  # noqa: UP017
        "session_id": _short(data.get("session_id"), 80),
        "tool": tool,
        "tool_name": _short(data.get("tool_name"), 128),
        "permission_mode": _short(mode, 32),
        "decision": decision,
        **audit_fields(tool, ti),
    }
    try:
        write_audit(audit_path(project_dir), record)
    except OSError as exc:
        return "deny", f"deskapi_guard: cannot write the audit log ({exc.strerror}); {tool} denied."
    return decision, reason


# --- Entry point -------------------------------------------------------------------------


def emit(decision: str, reason: str) -> None:
    json.dump(
        {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": decision,
                "permissionDecisionReason": reason,
            }
        },
        sys.stdout,
    )


def main() -> int:
    try:
        data = json.loads(sys.stdin.read())
    except (ValueError, UnicodeDecodeError):
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("tool_name"), str):
        print(
            "deskapi_guard: hook input is not a JSON object with tool_name; blocked.",
            file=sys.stderr,
        )
        return 2

    tool = data["tool_name"]
    project_dir = os.environ.get("CLAUDE_PROJECT_DIR", "")
    ti = data.get("tool_input")

    m = WRITE_TOOL_RE.match(tool)
    if m:
        emit(*check_mcp_write(m.group(1), data, project_dir))
        return 0

    if tool == "Bash":
        cmd = ti.get("command") if isinstance(ti, dict) else None
        if not isinstance(cmd, str):
            emit("deny", "deskapi_guard: Bash input has no command string.")
            return 0
        reason = check_bash(cmd, project_dir)
        if reason:
            emit("deny", reason)
        return 0

    if tool == "Monitor":
        reason = check_monitor(ti, project_dir) if isinstance(ti, dict) else "bad Monitor input"
        if reason:
            emit("deny", reason)
        return 0

    if tool in FILE_TOOLS and isinstance(ti, dict):
        reason = check_file_tool(tool, ti)
        if reason:
            emit("deny", reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
