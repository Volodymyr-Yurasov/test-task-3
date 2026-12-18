#!/usr/bin/env python3
"""Pick the pytest files related to what changed, so you don't run the whole suite.

Usage (from anywhere inside the repo; needs only python3 and git, no dependencies):

    python3 .claude/skills/deskapi-testing/scripts/related_tests.py            # uncommitted changes
    python3 .claude/skills/deskapi-testing/scripts/related_tests.py --base main  # + branch commits
    python3 .claude/skills/deskapi-testing/scripts/related_tests.py --explain    # why each test
    python3 .claude/skills/deskapi-testing/scripts/related_tests.py --run        # + run in Docker
    python3 .claude/skills/deskapi-testing/scripts/related_tests.py app/services/refunds.py

Output: one line of pytest arguments (test files, or `tests` for the whole suite; empty when
nothing code-related changed). The rules are deterministic and fail safe: when in doubt (a
shared file, a model, an unmapped module, a git error) it selects the whole suite.

For a changed module M, the script builds the import graph of app/, scripts/ and tests/ and
takes every module that imports M, directly or through others (pricing <- orders <-
tests/factories <- most tests). A test file is selected when
  1. it is the changed file itself, or it is in that import closure;
  2. its name shares the area word of M or of an app module in the closure:
     app/services/refunds.py -> test_refund*.py, app/api/v1/promo_codes.py -> test_promo*.py
     (plurals folded: policies -> policy). This catches tests that reach M only over HTTP;
  3. a cross-cutting rule applies: an app/api or app/schemas module in the closure ->
     permission matrix, OpenAPI and router-auth tests; a migration -> its own
     test_migration_NNNN.py plus the general migration tests.
Whole suite: shared files (conftest, factories, app/main.py, config, pyproject...), any
__init__.py, any app/models/ file (every factory builds model rows), a non-Python file under
app/ or migrations/, an app module with no related test.
"""

from __future__ import annotations

import argparse
import ast
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Changing one of these can break any test: run everything.
SHARED = {
    "tests/conftest.py",
    "tests/factories.py",
    "tests/db_safety.py",
    "app/main.py",
    "app/db.py",
    "app/config.py",
    "app/auth.py",
    "app/errors.py",
    "app/context.py",
    "app/logging.py",
    "migrations/env.py",
    "alembic.ini",
    "pyproject.toml",
    "uv.lock",
    "Dockerfile",
    "docker-compose.yml",
    ".env.example",
}
SHARED_PREFIXES = ("docker/",)

API_TESTS = ("test_permissions_matrix.py", "test_openapi.py", "test_router_auth.py")
MIGRATION_TESTS = ("test_migrations.py", "test_migration_rerun.py")

CODE_DIRS = ("app/", "tests/", "migrations/", "scripts/")


@dataclass
class Selection:
    run_all: bool = False
    tests: set[str] = field(default_factory=set)
    reasons: dict[str, str] = field(default_factory=dict)  # changed path -> why


def singular(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def area_words(stem: str) -> set[str]:
    """refunds -> {refund}; promo_codes -> {promo_code, promo}."""
    parts = [singular(p) for p in stem.split("_") if p]
    if not parts:
        return set()
    return {"_".join(parts), parts[0]}


def name_words(stem: str) -> set[str]:
    """test_promo_codes_api -> {promo, code, api, promo_code, promo_code_api, code_api}."""
    parts = [singular(p) for p in stem.removeprefix("test_").split("_") if p]
    words = set()
    for i in range(len(parts)):
        for j in range(i + 1, len(parts) + 1):
            words.add("_".join(parts[i:j]))
    return words


def module_name(rel: str) -> str:
    return rel.removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def imported_modules(path: Path, module: str = "") -> set[str]:
    """Every module a file imports, including `from pkg import mod` as pkg.mod. Relative
    imports are resolved against `module` (the file's own dotted name)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return set()
    is_pkg = path.name == "__init__.py"
    mods: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            mods.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = module.split(".")
                keep = len(parts) - node.level + (1 if is_pkg else 0)
                if keep < 0:
                    continue
                base = ".".join([*parts[:keep], *([base] if base else [])])
            if base:
                mods.add(base)
            mods.update(f"{base}.{a.name}" if base else a.name for a in node.names)
    return mods


def list_test_files(root: Path) -> list[Path]:
    return sorted((root / "tests").glob("test_*.py"))


def import_graph(root: Path) -> dict[str, set[str]]:
    """module -> modules that import it, over app/, scripts/ and tests/."""
    importers: dict[str, set[str]] = {}
    for top in ("app", "scripts", "tests"):
        for path in sorted((root / top).rglob("*.py")):
            mod = module_name(path.relative_to(root).as_posix())
            for target in imported_modules(path, mod):
                importers.setdefault(target, set()).add(mod)
    return importers


def closure(mod: str, importers: dict[str, set[str]]) -> set[str]:
    """Every module that imports `mod`, directly or transitively (not `mod` itself)."""
    seen: set[str] = set()
    todo = [mod]
    while todo:
        for parent in importers.get(todo.pop(), ()):
            if parent not in seen:
                seen.add(parent)
                todo.append(parent)
    seen.discard(mod)
    return seen


def select(changed: list[str], root: Path) -> Selection:
    sel = Selection()
    tests = list_test_files(root)
    by_module = {module_name(t.relative_to(root).as_posix()): t for t in tests}
    importers = import_graph(root)

    def rel(p: Path) -> str:
        return p.relative_to(root).as_posix()

    def add(path: str, found: list[Path], why: str) -> None:
        for t in found:
            sel.tests.add(rel(t))
        sel.reasons[path] = f"{why}: {', '.join(rel(t) for t in found)}" if found else why

    def whole(path: str, why: str) -> None:
        sel.run_all = True
        sel.reasons[path] = f"{why}: whole suite"

    for path in changed:
        name = Path(path).name
        if path in SHARED or path.startswith(SHARED_PREFIXES):
            whole(path, "shared file")
            continue
        if not path.startswith(CODE_DIRS):
            continue  # docs, research, skills, CI config: no pytest impact
        if not path.endswith(".py"):
            if path.startswith(("app/", "migrations/")):
                whole(path, "non-Python file the app or Alembic may load")
            continue
        if name == "__init__.py" or path.startswith("app/models/"):
            whole(path, "package init or model (used by every factory)")
            continue

        if path.startswith("migrations/versions/"):
            rev = name.split("_", 1)[0]
            own = [t for t in tests if t.name == f"test_migration_{rev}.py"]
            general = [t for t in tests if t.name in MIGRATION_TESTS]
            if own + general:
                add(path, own + general, "migration")
            else:
                whole(path, "migration without migration tests")
            continue

        mod = module_name(path)
        users = closure(mod, importers)
        found = {by_module[m] for m in users if m in by_module}
        if path.startswith("tests/"):
            if name.startswith("test_") and (root / path).is_file():
                found.add(root / path)
            if found:
                add(path, sorted(found), "test file / imported by")
            elif (root / path).is_file():
                whole(path, "test helper with no importer")
            continue

        # Name match for the module itself and every app module that depends on it: a test
        # reaching a service over HTTP imports neither the service nor the route.
        app_mods = {mod} | {m for m in users if m.startswith("app.")}
        words = set().union(*(area_words(m.rsplit(".", 1)[-1]) for m in app_mods))
        found |= {t for t in tests if words & name_words(t.stem)}
        if any(m.startswith(("app.api.", "app.schemas.")) for m in app_mods):
            found |= {t for t in tests if t.name in API_TESTS}
        if found:
            add(path, sorted(found), "imported by / name match")
        else:
            whole(path, "no related test found (fail safe)")
    return sel


def pytest_args(sel: Selection) -> list[str]:
    if sel.run_all:
        return ["tests"]
    return sorted(sel.tests)


def parse_porcelain(out: str) -> list[str]:
    """`git status --porcelain -z`: 'XY path' entries; a rename adds the old path as its own
    entry. Both old and new paths count as changed."""
    entries = [e for e in out.split("\0") if e]
    paths: list[str] = []
    i = 0
    while i < len(entries):
        entry = entries[i]
        status, path = entry[:2], entry[3:]
        paths.append(path)
        if "R" in status or "C" in status:
            i += 1
            if i < len(entries):
                paths.append(entries[i])
        i += 1
    return paths


class GitError(RuntimeError):
    pass


def _git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout
    except FileNotFoundError as e:
        raise GitError("git is not installed") from e
    except subprocess.CalledProcessError as e:
        raise GitError(e.stderr.strip() or f"git {' '.join(args)} failed") from e


def repo_root(start: Path) -> Path:
    return Path(_git(start, "rev-parse", "--show-toplevel").strip())


def changed_files(root: Path, base: str | None = None) -> list[str]:
    """Uncommitted changes (staged, unstaged, untracked); with `base`, also every file changed
    on this branch since it left `base` (tried as given, then as origin/<base>). Raises
    GitError when git fails or the base cannot be found."""
    status = _git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    paths = set(parse_porcelain(status))
    if base:
        for ref in (base, f"origin/{base}"):
            try:
                out = _git(root, "diff", "--name-only", "-z", "--no-renames", f"{ref}...HEAD")
                break
            except GitError:
                continue
        else:
            raise GitError(f"base ref {base!r} not found (nor origin/{base})")
        paths.update(p for p in out.split("\0") if p)
    return sorted(paths)


def normalize(files: list[str], root: Path, cwd: Path) -> list[str]:
    """Command-line paths (relative to cwd, or absolute) -> repo-relative posix paths."""
    root = root.resolve()
    out = []
    for f in files:
        p = Path(f)
        p = (p if p.is_absolute() else cwd / p).resolve()
        try:
            out.append(p.relative_to(root).as_posix())
        except ValueError:
            raise SystemExit(f"related_tests: {f} is outside the repository {root}") from None
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="changed paths (default: ask git)")
    ap.add_argument("--base", help="also include commits since this ref, e.g. main")
    ap.add_argument("--explain", action="store_true", help="print why each test was picked")
    ap.add_argument("--run", action="store_true", help="run them: docker compose run api pytest")
    args = ap.parse_args(argv)

    try:
        root = repo_root(Path.cwd())
    except GitError as e:
        print(f"related_tests: not inside a git repository ({e})", file=sys.stderr)
        return 2
    if args.files:
        sel = select(normalize(args.files, root, Path.cwd()), root)
    else:
        try:
            sel = select(changed_files(root, args.base), root)
        except GitError as e:
            print(f"related_tests: {e}; running the whole suite", file=sys.stderr)
            sel = Selection(run_all=True)
    pargs = pytest_args(sel)

    if args.explain:
        for path, why in sorted(sel.reasons.items()):
            print(f"{path}: {why}", file=sys.stderr)
    if not pargs:
        print("no Python code changed: no tests to run", file=sys.stderr)
        return 0
    print(" ".join(pargs))
    if args.run:
        cmd = ["docker", "compose", "run", "--rm", "-T", "api"]
        cmd += ["pytest", "-q", "-p", "no:cacheprovider", *pargs]
        return subprocess.call(cmd, cwd=root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
