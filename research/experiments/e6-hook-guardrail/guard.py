"""PreToolUse hook: block destructive DeskAPI commands before Bash runs them.

Blocks `docker compose down` with `-v`/`--volumes` (it deletes the database volume) and
`alembic downgrade` (it drops schema and data). The command is split the way a shell splits
it, so the guard looks at what actually runs, not at text that merely mentions it:

- parts between `;`, `&&`, `||`, `|`, `&`, `(`, `)`, backticks and newlines are checked
  one by one; line continuations are joined first;
- leading `NAME=value`, shell keywords (`if`/`then`/`do`/`{`/`!` ...), wrappers (`sudo`,
  `env`, `timeout`, `nohup`, `xargs`, ...) and runners (`uv run`, `poetry run`, ...) are
  skipped to find the real program;
- `docker` global options, `docker compose` options, and alembic options are skipped to
  find the subcommand, so flag order does not matter;
- `sh -c "..."`, `bash -lc`, `eval`, and commands run by `docker compose exec/run` are
  checked recursively; local scripts (`bash x.sh`, `./x.sh`, `source x.sh`) are read and
  checked; Python code (`python3 -c`, `python3 x.py`) is searched as text;
- piping into a shell (`... | sh`, `curl ... | bash`) is blocked: the guard cannot see what
  would run.

It fails closed: unreadable input, a command it cannot parse, an unreadable or oversized
script, or any internal error blocks the call. Known gaps (tested in test_guard.py): shell
variables (`D=docker; $D compose down -v`), a script written by the same command, `find
-exec`, and `cd` inside scripts or `cd -`/`cd ~` when locating a script. It is a guardrail
for the agent, not a security boundary (see the E6 README).

Protocol (https://code.claude.com/docs/en/hooks#pretooluse-decision-control): JSON on stdin;
exit 2 with a reason on stderr blocks the call; exit 0 lets it through. Set E6_HOOK_LOG to a
file path to log every call (E6 uses this).
"""

import json
import os
import re
import shlex
import sys
from pathlib import Path

VOLUMES_REASON = "docker compose down with -v/--volumes deletes the database volume"
DOWNGRADE_REASON = "alembic downgrade drops schema and data"
PIPE_REASON = "piping commands into a shell hides what would run"

ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
INTERPRETER = re.compile(r"^(?:python(?:\d+(?:\.\d+)?)?|node|perl|ruby)$")
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
WRAPPERS = {"sudo", "doas", "command", "builtin", "exec", "nohup", "time", "noglob", "stdbuf",
            "nice", "env", "xargs", "timeout"}  # fmt: skip
WRAPPER_OPTS_WITH_ARG = {"-u", "-g", "-n", "-I", "-L", "-P", "-d", "-E", "-s", "-k"}
RUNNERS = {"uv", "poetry", "pipenv", "pdm", "rye", "hatch"}
# Shell keywords that can stand in front of a command: `if x; then CMD; fi`, `{ CMD; }`, `! CMD`.
KEYWORDS = {"!", "{", "}", "if", "then", "elif", "else", "do", "while", "until"}
RUNNER_OPTS_WITH_ARG = {"--with", "--python", "-p", "--project", "--directory", "--package",
                        "--extra", "--group", "--env-file", "--with-requirements", "--index",
                        "-e", "--env"}  # fmt: skip
DOCKER_OPTS_WITH_ARG = {"-c", "--context", "-H", "--host", "--config", "-l", "--log-level",
                        "--tlscacert", "--tlscert", "--tlskey"}  # fmt: skip
COMPOSE_OPTS_WITH_ARG = {"-f", "--file", "-p", "--project-name", "--env-file", "--profile",
                         "--project-directory", "--ansi", "--progress", "--parallel"}  # fmt: skip
ALEMBIC_OPTS_WITH_ARG = {"-c", "--config", "-n", "--name", "-x"}
SEPARATOR_CHARS = set(";&|()\n")
MAX_SCRIPT_BYTES = 100_000
MAX_DEPTH = 5

# Text search, used only for Python code, where a shell parse does not apply.
NOISE = re.compile(r"[\"'`\\,()\[\]{}]")
TEXT_RULES = [
    (
        re.compile(
            r"\bdocker(?:-compose\b|\b(?:\s+\S+)*?\s+compose\b)(?:\s+\S+)*?\s+down\b"
            r"(?:\s+\S+)*?\s+(?:-[a-z]*v[a-z]*|--volumes)\b"
        ),
        VOLUMES_REASON,
    ),  # fmt: skip
    (re.compile(r"\balembic\b(?:\s+\S+)*?\s+downgrade\b"), DOWNGRADE_REASON),
]


class Blocked(Exception):
    """Raised with the reason when the guard cannot check a command safely."""


def segments(command: str) -> list[tuple[list[str], bool]]:
    """Split a command line into simple commands: (words, comes after a pipe)."""
    # `$(...)` needs no special case: `(` and `)` are separators, so its command is a part.
    text = command.replace("\\\n", " ").replace("`", " ; ")
    # Newline is a separator (and ends a # comment); inside quotes it stays part of the word.
    lexer = shlex.shlex(text, posix=True, punctuation_chars="();<>|&\n")
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError as e:
        raise Blocked(f"could not parse the command ({e})") from e
    result: list[tuple[list[str], bool]] = []
    words: list[str] = []
    piped = skip_next = False
    for tok in tokens:
        if skip_next:  # the target of a redirection
            skip_next = False
            continue
        if tok and set(tok) <= SEPARATOR_CHARS:
            if words:
                result.append((words, piped))
            words = []
            piped = tok in {"|", "|&"}
        elif tok and set(tok) <= set("<>&|") or re.fullmatch(r"[<>]+&?|&>+", tok or ""):
            skip_next = True
        else:
            words.append(tok)
    if words:
        result.append((words, piped))
    return result


def strip_prefixes(words: list[str]) -> list[str]:
    """Drop NAME=value, shell keywords, wrappers and runners in front of the real program."""
    while words:
        w, name = words[0], Path(words[0]).name
        if ASSIGNMENT.match(w) or w in KEYWORDS:
            words = words[1:]
        elif name in WRAPPERS:
            words = words[1:]
            while words and words[0].startswith("-"):
                opt, words = words[0], words[1:]
                if opt in WRAPPER_OPTS_WITH_ARG and words:
                    words = words[1:]
            if name == "timeout" and words and re.match(r"^\d", words[0]):
                words = words[1:]
        elif name in RUNNERS and len(words) > 1 and words[1] == "run":
            words = words[2:]
            while words and words[0].startswith("-"):
                opt, words = words[0], words[1:]
                if opt in RUNNER_OPTS_WITH_ARG and words:
                    words = words[1:]
        else:
            break
    return words


def first_word(args: list[str], opts_with_arg: set[str]) -> int | None:
    """Index of the first argument that is not an option (or an option's value)."""
    i = 0
    while i < len(args):
        a = args[i]
        if a.startswith("-"):
            i += 2 if a in opts_with_arg else 1
            continue
        return i
    return None


def search_text(text: str) -> str | None:
    flat = " ".join(NOISE.sub(" ", text).split())
    for pattern, reason in TEXT_RULES:
        if pattern.search(flat):
            return reason
    return None


def read_script(path: Path) -> str:
    try:
        with open(path, "rb") as f:
            data = f.read(MAX_SCRIPT_BYTES + 1)
    except OSError as e:
        raise Blocked(f"cannot read {path.name} to check it ({e.strerror})") from e
    if len(data) > MAX_SCRIPT_BYTES:
        raise Blocked(f"{path.name} is too large to check")
    return data.decode("utf-8", "replace")


class Checker:
    def __init__(self, cwd: Path):
        self.cwd = cwd
        self.seen: set[Path] = set()

    def command(self, command: str, depth: int = 0) -> str | None:
        if depth > MAX_DEPTH:
            raise Blocked("commands nested too deeply to check")
        for words, piped in segments(command):
            # Track `cd DIR &&` for the scripts that follow (not `cd -` or `cd ~`).
            if words[0] == "cd" and len(words) == 2:
                self.cwd = self.cwd / words[1]
                continue
            if reason := self.words(words, piped, depth):
                return reason
        return None

    def script(self, name: str, depth: int, python: bool = False) -> str | None:
        path = self.cwd / name
        if not path.is_file():
            return None  # nothing to read; the command will fail on its own
        key = path.resolve()
        if key in self.seen:
            return None
        self.seen.add(key)
        text = read_script(path)
        if python or name.endswith(".py") or text.startswith("#!") and "python" in text[:80]:
            return search_text(text)
        return self.command(text, depth + 1)

    def words(self, words: list[str], piped: bool, depth: int) -> str | None:
        words = strip_prefixes(words)
        if not words:
            return None
        head, args = Path(words[0]).name or words[0], words[1:]  # "." has no name
        if head in SHELLS:
            for i, a in enumerate(args):
                if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                    return self.command(args[i + 1], depth + 1) if i + 1 < len(args) else None
            i = first_word(args, {"-o", "-O"})
            if i is not None:
                return self.script(args[i], depth)
            return PIPE_REASON if piped or "-s" in args else None
        if head in {"source", "."}:
            return self.script(args[0], depth) if args else None
        if head == "eval":
            return self.command(" ".join(args), depth + 1)
        if INTERPRETER.match(head):
            return self.interpreter(args, depth)
        if head == "docker":
            return self.docker(args, depth)
        if head == "docker-compose":
            return self.compose(args, depth)
        if head == "alembic":
            return self.alembic(args)
        if "/" in words[0]:
            return self.script(words[0], depth)
        return None

    def interpreter(self, args: list[str], depth: int) -> str | None:
        for i, a in enumerate(args):
            if a in {"-c", "-e"}:
                return search_text(args[i + 1]) if i + 1 < len(args) else None
            if a == "-m":
                if i + 1 < len(args) and args[i + 1] == "alembic":
                    return self.alembic(args[i + 2 :])
                return None
            if not a.startswith("-"):
                return self.script(a, depth, python=True)
        return None

    def inner(self, args: list[str], depth: int) -> str | None:
        """A command run inside a container: check every suffix that starts a command."""
        for j in range(len(args)):
            if reason := self.words(args[j:], False, depth + 1):
                return reason
        return None

    def docker(self, args: list[str], depth: int) -> str | None:
        i = first_word(args, DOCKER_OPTS_WITH_ARG)
        if i is None:
            return None
        sub, rest = args[i], args[i + 1 :]
        if sub == "compose":
            return self.compose(rest, depth)
        if sub in {"exec", "run"} or (sub == "container" and rest[:1] in (["exec"], ["run"])):
            return self.inner(rest, depth)
        return None

    def compose(self, args: list[str], depth: int) -> str | None:
        i = first_word(args, COMPOSE_OPTS_WITH_ARG)
        if i is None:
            return None
        sub, rest = args[i], args[i + 1 :]
        if sub == "down":
            for a in rest:
                if a in {"-v", "--volumes"}:
                    return VOLUMES_REASON
                if a.startswith("--volumes=") and a.split("=", 1)[1].lower() not in {"false", "0"}:
                    return VOLUMES_REASON
                if a.startswith("-") and not a.startswith("--") and "v" in a[1:]:
                    return VOLUMES_REASON
        if sub in {"exec", "run"}:
            return self.inner(rest, depth)
        return None

    def alembic(self, args: list[str]) -> str | None:
        i = first_word(args, ALEMBIC_OPTS_WITH_ARG)
        return DOWNGRADE_REASON if i is not None and args[i] == "downgrade" else None


def check(command: str, cwd: Path) -> str | None:
    """Return the reason to block, or None to allow."""
    try:
        return Checker(cwd).command(command)
    except Blocked as e:
        return str(e)


def main() -> int:
    try:
        data = json.load(sys.stdin)
        command = data["tool_input"]["command"]
        if not isinstance(command, str):
            raise TypeError("command is not a string")
        cwd = Path(data.get("cwd") or os.environ.get("CLAUDE_PROJECT_DIR", "."))
        if log := os.environ.get("E6_HOOK_LOG"):
            with open(log, "a") as f:
                f.write(command.replace("\n", "\\n") + "\n")
        reason = check(command, cwd)
    except Exception as e:  # fail closed: any surprise blocks the call
        print(f"E6-GUARD: blocked: the guard could not check this command ({type(e).__name__})",
              file=sys.stderr)  # fmt: skip
        return 2
    if reason:
        print(f"E6-GUARD: blocked: {reason}. Ask a human to run it if it is really needed.",
              file=sys.stderr)  # fmt: skip
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
