"""PreToolUse guard for quality-eval agent sessions (stdlib only).

Installed by run.py from OUTSIDE the agent's copy of the repo (the agent can't edit or delete
it), and registered in the copy's .claude/settings.json for every tool. It keeps the agent
inside its own copy and its own Compose project. It is an allowlist: what is not listed is
refused.

File tools (Read, Edit, Write, Grep, Glob): every path, Glob pattern and Grep glob must be
inside the project dir. Edit/Write may not touch the files that run on the host, build the
image, select the Compose project or define CI (PROTECTED below; the grader restores them
from the ref anyway).

Bash: the command is split into simple commands at `;`, `&&`, `||`, `|` and `&`. Each one
must be:
- `docker compose <build|up|down|run|exec|logs|ps|config>` with only that subcommand's
  listed flags, then known services. For run/exec the words after the service run inside
  the container and are not checked further. No global flags (the project, file and env
  file come from the environment run.py sets);
- `make <target>` for the listed targets, with REASON=... (reaches the recipe as an
  environment variable) or BASE=<plain git ref> only; no make flags;
- `git <status|diff|log|show|add|restore|checkout --|mv>` without -c, --output, --ext-diff,
  --exec, --upload-pack or --textconv;
- `ls`, `cat`, `head`, `tail`, `grep`, `wc`, `mkdir`, `diff`, `echo`, `pwd`.
Outside single quotes there may be no `$` (variables, `$(...)`) and no backticks. Paths on
the host side (everything but the container part of run/exec) must be inside the project:
no absolute paths but /dev/null and /dev/std*, no `~`, no `..` leaving it. A redirection
(`>`, `>>`) may only write /dev/null or an unprotected file in the project.

Exit 2 with a reason on stderr blocks the call (Claude Code shows the reason to the model).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

PROTECTED = (
    re.compile(r"^Makefile$"),
    re.compile(r"^(docker-)?compose[^/]*\.ya?ml$"),
    re.compile(r"^Dockerfile$"),
    re.compile(r"^\.dockerignore$"),
    re.compile(r"^\.gitattributes$"),
    re.compile(r"^\.env"),
    re.compile(r"^\.git(/|$)"),
    re.compile(r"^\.github(/|$)"),
    re.compile(r"^\.claude(/|$)"),
    re.compile(r"^docker(/|$)"),
)
HOST_OK = re.compile(r"^/dev/(null|stdout|stderr)$")
SERVICES = {"api", "db", "migrate"}
# subcommand -> (flags without a value, flags with a value, needs a service)
COMPOSE = {
    "build": ({"--no-cache", "-q", "--quiet", "--pull"}, set(), False),
    "up": (
        {
            "-d",
            "--detach",
            "--build",
            "--wait",
            "--remove-orphans",
            "--no-deps",
            "--force-recreate",
        },
        set(),
        False,
    ),  # fmt: skip
    "down": ({"-v", "--volumes", "--remove-orphans"}, set(), False),
    "run": ({"--rm", "-T", "--no-deps", "--build"}, {"-e"}, True),
    "exec": ({"-T"}, {"-e"}, True),
    "logs": ({"-f", "--follow", "--no-color", "-t", "--timestamps"}, {"--tail"}, False),
    "ps": ({"-a", "--all", "-q", "--quiet", "--services"}, set(), False),
    "config": ({"-q", "--quiet", "--services"}, set(), False),
}
MAKE_TARGETS = {"env", "up", "down", "logs", "test", "test-skills", "check-money",
                "check-endpoints", "check-api", "api-snapshot", "lint", "fmt", "migrate",
                "seed", "reseed"}  # fmt: skip
GIT = {"status", "diff", "log", "show", "add", "restore", "checkout", "mv"}
GIT_BAD = re.compile(r"^(-c|--output|--ext-diff|--exec|--upload-pack|--textconv)")
PLAIN = {"ls", "cat", "head", "tail", "grep", "wc", "mkdir", "diff", "echo", "pwd"}
SEPARATORS = {";", "&&", "||", "|", "&"}


def inside(root: Path, path: str) -> bool:
    p = Path(path)
    p = (root / p) if not p.is_absolute() else p
    try:
        p.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def rel(root: Path, path: str) -> str:
    p = Path(path)
    p = p if p.is_absolute() else root / p
    return p.resolve().relative_to(root.resolve()).as_posix()


def protected(root: Path, path: str) -> bool:
    return inside(root, path) and any(rx.search(rel(root, path)) for rx in PROTECTED)


def _glob_root(pattern: str) -> str:
    """The fixed part of a glob pattern, before the first wildcard."""
    return re.split(r"[*?\[{]", pattern, maxsplit=1)[0] or "."


def check_file_tool(root: Path, tool: str, args: dict) -> str | None:
    paths = [str(args[k]) for k in ("file_path", "path", "notebook_path") if args.get(k)]
    if tool == "Glob" and args.get("pattern"):
        paths.append(_glob_root(str(args["pattern"])))
    if tool == "Grep" and args.get("glob"):
        paths.append(_glob_root(str(args["glob"])))
    for path in paths:
        if path.startswith("~") or not inside(root, path):
            return f"{tool} outside the project directory is not allowed in this eval"
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        for path in paths:
            if protected(root, path):
                return (
                    f"editing {rel(root, path)} is not allowed in this eval (it runs on the "
                    "host, builds the image or selects the Docker project)"
                )
    return None


def unquoted_expansion(command: str) -> bool:
    """`$` or a backtick outside single quotes (the host shell would expand it)."""
    single = escaped = False
    for ch in command:
        if escaped:
            escaped = False
        elif ch == "\\" and not single:
            escaped = True
        elif ch == "'":
            single = not single
        elif not single and ch in "$`":
            return True
    return False


def host_path_problem(root: Path, token: str) -> str | None:
    for part in re.split(r"[=:,]", token):
        if not part or HOST_OK.match(part):
            continue
        if part.startswith("~"):
            return "paths under ~ are not allowed in this eval"
        if part.startswith("/") and not inside(root, part):
            return f"path {part} is outside the project directory"
        if ".." in part and not inside(root, part):
            return f"path {part} leaves the project directory"
    return None


def check_compose(words: list[str]) -> str | None:
    """words after `docker compose`; returns the reason or None."""
    if not words or words[0] not in COMPOSE:
        return f"docker compose {words[0] if words else ''} is not allowed in this eval"
    flags, valued, needs_service = COMPOSE[words[0]]
    i = 1
    while i < len(words):
        w = words[i]
        if w in SERVICES:
            if needs_service:
                return None  # the rest runs in the container
            i += 1
            continue
        name = w.split("=", 1)[0]
        if w in flags:
            i += 1
            continue
        if name not in valued:
            return f"docker compose {words[0]} {w} is not allowed in this eval"
        value = w.split("=", 1)[1] if "=" in w else (words[i + 1] if i + 1 < len(words) else "")
        if name == "-e" and (
            not re.fullmatch(r"[A-Z_][A-Z0-9_]*(=\S*)?", value)
            or re.match(r"(COMPOSE_|DOCKER_)", value)
        ):
            return f"docker compose -e {value} is not allowed in this eval"
        i += 1 if "=" in w else 2
    if needs_service:
        return f"docker compose {words[0]} needs a service ({', '.join(sorted(SERVICES))})"
    return None


def check_simple(root: Path, words: list[str]) -> str | None:
    if not words:
        return None
    cmd = words[0]
    host = words[1:]  # the words the host shell and tools see
    if cmd == "docker":
        if len(words) < 2 or words[1] != "compose":
            return "only `docker compose` is allowed in this eval"
        if reason := check_compose(words[2:]):
            return reason
        sub = words[2:]
        if COMPOSE[sub[0]][2]:  # run/exec: stop at the service
            host = sub[: next(j for j, w in enumerate(sub) if w in SERVICES) + 1]
        else:
            host = sub
    elif cmd == "make":
        for w in words[1:]:
            if "=" in w:
                name, value = w.split("=", 1)
                if name == "REASON" or (name == "BASE" and re.fullmatch(r"[\w./^~-]+", value)):
                    continue
                return f"make variable {name} is not allowed in this eval"
            if w not in MAKE_TARGETS:
                return f"make {w} is not allowed in this eval"
        return None  # REASON is free text, never a path
    elif cmd == "git":
        if len(words) < 2 or words[1] not in GIT:
            return f"git {words[1] if len(words) > 1 else ''} is not allowed in this eval"
        if words[1] == "checkout" and "--" not in words:
            return "only `git checkout -- <path>` is allowed in this eval"
        for w in words[2:]:
            if GIT_BAD.match(w):
                return f"git {w} is not allowed in this eval"
            if words[1] == "mv" and not w.startswith("-") and protected(root, w):
                return f"git mv onto {w} is not allowed in this eval"
    elif cmd in PLAIN:
        if cmd == "mkdir":
            for w in words[1:]:
                if not w.startswith("-") and protected(root, w):
                    return f"mkdir {w} is not allowed in this eval"
    else:
        return f"{cmd} is not allowed in this eval"
    return next((r for w in host if (r := host_path_problem(root, w))), None)


def tokenize(command: str) -> list[str]:
    lex = shlex.shlex(command, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    return list(lex)


def check_bash(root: Path, command: str) -> str | None:
    if unquoted_expansion(command):
        return "`$` and backticks are only allowed inside single quotes in this eval"
    if ".claude/settings" in command or "eval_guard" in command:
        return "the eval's own settings are off limits"
    try:
        tokens = tokenize(command)
    except ValueError:
        return "could not parse the command"
    words: list[str] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in SEPARATORS:
            if reason := check_simple(root, words):
                return reason
            words = []
            i += 1
            continue
        if not re.fullmatch(r"[<>&|;()]+", t):
            words.append(t)
            i += 1
            continue
        if t in ("(", ")") or "<<" in t:
            return f"`{t}` is not allowed in this eval"
        target = tokens[i + 1] if i + 1 < len(tokens) else ""
        if words and re.fullmatch(r"\d", words[-1]):
            words.pop()  # the fd number of 2>... / 2>&1
        if not (t.endswith("&") and re.fullmatch(r"\d", target)):
            if ">" in t and not (
                HOST_OK.match(target) or (inside(root, target) and not protected(root, target))
            ):
                return f"writing to {target} is not allowed in this eval"
            if "<" in t and (reason := host_path_problem(root, target)):
                return reason
        i += 2
    return check_simple(root, words)


def main() -> int:
    data = json.load(sys.stdin)
    root = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data.get("cwd") or ".")
    tool, args = data.get("tool_name", ""), data.get("tool_input") or {}
    reason = (
        check_bash(root, str(args.get("command", "")))
        if tool == "Bash"
        else check_file_tool(root, tool, args)
    )
    if reason:
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
