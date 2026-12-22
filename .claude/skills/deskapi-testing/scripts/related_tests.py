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

Two ways to follow a changed module M through the code base (app/, scripts/, tests/):

* By name (default when git is used): the old version of M (from HEAD, or from the merge
  base with --base) is compared with the file on disk, one top-level definition at a time
  (comments and formatting don't count). Only the names that really changed are followed:
  a function that uses one of them is affected, then every module that imports an affected
  name, and so on. tests/factories.py imports `unit_share` from refunds, so changing
  `create_refund` no longer selects every test that builds an order, but changing
  `unit_share` still does. A changed module-level statement that is not a definition or an
  import marks all of M as changed; a changed module docstring counts as the name `__doc__`.
  A conftest.py that ends up affected -> whole suite. Limits (names it can't see): string
  references such as monkeypatch.setattr("app.x.f", ...), string annotations, getattr()
  with a computed name. The area-word rule below usually still catches those tests.
* By module (paths given on the command line, or the old version is unknown): every module
  that imports M, directly or through others (pricing <- orders <- tests/factories <- most
  tests).

A test file is selected when
  1. it is the changed file itself, or it is affected / in the import closure;
  2. its name shares the area word of M or of an affected app module:
     app/services/refunds.py -> test_refund*.py, app/api/v1/promo_codes.py -> test_promo*.py
     (plurals folded: policies -> policy). This catches tests that reach M only over HTTP;
  3. it contains the path of an affected route (`@router.post("/orders/{order_id}/refunds")`
     matches "/api/v1/orders/{order.id}/refunds" in a test);
  4. a cross-cutting rule applies: an affected app/api or app/schemas module -> permission
     matrix, OpenAPI and router-auth tests; a migration -> its own test_migration_NNNN.py
     plus the general migration tests.
A file under policies/ is data of app/services/policies.py and is followed as that module.
Whole suite: shared files (conftest, factories, app/main.py, config, pyproject...), any
__init__.py, any app/models/ file (every factory builds model rows), a non-Python file under
app/ or migrations/, an app module with no related test.
"""

from __future__ import annotations

import argparse
import ast
import re
import subprocess
import sys
from collections import defaultdict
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

# Data files outside the code dirs that a module loads at run time: a change to one is a
# change to that module (followed as a whole module).
DATA_LOADERS = {"policies/": "app/services/policies.py"}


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


def from_base(node: ast.ImportFrom, module: str, is_pkg: bool) -> str | None:
    """The absolute module of `from X import ...`; relative imports are resolved against
    `module` (the importing file's dotted name). None when it climbs above the top."""
    base = node.module or ""
    if node.level:
        parts = module.split(".")
        keep = len(parts) - node.level + (1 if is_pkg else 0)
        if keep < 0:
            return None
        base = ".".join([*parts[:keep], *([base] if base else [])])
    return base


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
            base = from_base(node, module, is_pkg)
            if base is None:
                continue
            if base:
                mods.add(base)
            mods.update(f"{base}.{a.name}" if base else a.name for a in node.names)
    return mods


# --- name-level analysis ----------------------------------------------------------------------

ROUTE_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "api_route"}
Target = tuple[str, str | None]  # (module, name in it) or (module, None) for the module itself


@dataclass
class Unit:
    """One top-level statement of a module."""

    kind: str  # "def" (function, class, simple assignment), "import", "other", "doc"
    sigs: dict[str, str]  # name it binds -> what it is (AST dump, or the import target)
    refs: frozenset[str]  # names it uses: "x", or "alias.attr" for an attribute of a name
    targets: tuple[tuple[str, Target], ...] = ()  # import units: bound name -> target
    routes: tuple[str, ...] = ()  # route paths of a FastAPI handler
    dump: str = ""


@dataclass
class ModInfo:
    units: list[Unit]
    imports: dict[str, set[Target]]  # every import in the file, nested ones included
    stars: set[str]  # modules imported with `*`


def _refs(node: ast.AST) -> frozenset[str]:
    """Names used: `x`, or the whole dotted chain `a.b.c` for attributes of a name (so
    `import app.services.refunds` + `app.services.refunds.create_refund()` can be resolved)."""
    inner = {
        id(n.value)
        for n in ast.walk(node)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Attribute)
    }
    heads: set[int] = set()
    refs: set[str] = set()
    for n in ast.walk(node):
        if not isinstance(n, ast.Attribute) or id(n) in inner:
            continue
        parts, cur = [], n
        while isinstance(cur, ast.Attribute):
            parts.append(cur.attr)
            cur = cur.value
        if isinstance(cur, ast.Name):
            refs.add(".".join([cur.id, *reversed(parts)]))
            heads.add(id(cur))
    for n in ast.walk(node):
        if isinstance(n, ast.Name) and id(n) not in heads:
            refs.add(n.id)
    return frozenset(refs)


def _routes(node: ast.AST) -> tuple[str, ...]:
    out = []
    for d in getattr(node, "decorator_list", ()):
        if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute):
            if d.func.attr not in ROUTE_VERBS:
                continue
            arg = (
                d.args[0]
                if d.args
                else next((k.value for k in d.keywords if k.arg == "path"), None)
            )
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                out.append(arg.value)
    return tuple(out)


def _import_targets(node: ast.AST, module: str, is_pkg: bool, known: set[str]) -> list:
    """[(bound name, target)]; a star import is returned as ("*", (module, "*"))."""
    out: list[tuple[str, Target]] = []
    if isinstance(node, ast.Import):
        for a in node.names:
            out.append((a.asname or a.name.split(".")[0], (a.name, None)))
    elif isinstance(node, ast.ImportFrom):
        base = from_base(node, module, is_pkg)
        if base is None:
            return out
        for a in node.names:
            if a.name == "*":
                out.append(("*", (base, "*")))
                continue
            full = f"{base}.{a.name}" if base else a.name
            out.append((a.asname or a.name, (full, None) if full in known else (base, a.name)))
    return out


def _assigned_names(node: ast.AST) -> set[str] | None:
    """Names bound by a plain top-level assignment, or None if it is not one."""
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, ast.AnnAssign):
        targets = [node.target]
    elif isinstance(node, getattr(ast, "TypeAlias", ())):
        targets = [node.name]
    else:
        return None
    names: set[str] = set()
    for t in targets:
        if isinstance(t, ast.Name):
            names.add(t.id)
        elif isinstance(t, ast.Tuple | ast.List) and all(isinstance(e, ast.Name) for e in t.elts):
            names.update(e.id for e in t.elts)
        else:
            return None  # x.y = ..., d[k] = ...: has a side effect
    return names


def parse_info(text: str, module: str, is_pkg: bool, known: set[str]) -> ModInfo:
    """Raises SyntaxError for a file that does not parse."""
    tree = ast.parse(text)
    imports: dict[str, set[Target]] = defaultdict(set)
    stars: set[str] = set()
    for n in ast.walk(tree):
        for name, target in _import_targets(n, module, is_pkg, known):
            if name == "*":
                stars.add(target[0])
            else:
                imports[name].add(target)
    units = []
    for i, node in enumerate(tree.body):
        dump = ast.dump(node)
        if (
            i == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            # code can read it (argparse description=__doc__): a change counts as `__doc__`
            units.append(Unit("doc", {"__doc__": dump}, frozenset(), dump=dump))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            units.append(Unit("def", {node.name: dump}, _refs(node), routes=_routes(node)))
        elif isinstance(node, ast.Import | ast.ImportFrom):
            targets = tuple(
                (name, t) for name, t in _import_targets(node, module, is_pkg, known) if name != "*"
            )
            sigs = {name: repr(t) for name, t in targets}
            units.append(Unit("import", sigs, frozenset(), targets=targets, dump=dump))
        elif (names := _assigned_names(node)) is not None:
            units.append(Unit("def", dict.fromkeys(names, dump), _refs(node)))
        else:
            units.append(Unit("other", {}, _refs(node), dump=dump))
    return ModInfo(units, dict(imports), stars)


def diff_names(old: ModInfo, new: ModInfo) -> tuple[set[str], bool]:
    """Top-level names whose definition differs, and whether any other statement differs."""

    def sigs(info: ModInfo) -> dict[str, list[str]]:
        d: dict[str, list[str]] = defaultdict(list)
        for u in info.units:
            for name, sig in u.sigs.items():
                d[name].append(sig)
        return d

    o, n = sigs(old), sigs(new)
    names = {k for k in o.keys() | n.keys() if o.get(k) != n.get(k)}
    other = [u.dump for u in old.units if u.kind == "other"] != [
        u.dump for u in new.units if u.kind == "other"
    ] or old.stars != new.stars
    return names, other


class PropagationLimit(RuntimeError):
    """The fixpoint took more rounds than it can need; the caller falls back to modules."""


def propagate(
    infos: dict[str, ModInfo],
    seed: str,
    names: set[str],
    seed_whole: bool,
    max_rounds: int | None = None,
) -> tuple[dict[str, set[str]], set[str]]:
    """Follow changed names through the code base. Returns (module -> affected top-level
    names, modules of which everything counts as changed). Every round that changes anything
    adds a name or a whole module, so it ends; `max_rounds` (default: that bound) guards
    against a bug turning it into an endless loop -> PropagationLimit."""
    aff: dict[str, set[str]] = defaultdict(set)
    whole: set[str] = set()
    if seed_whole:
        whole.add(seed)
    else:
        aff[seed] |= names
    if max_rounds is None:
        max_rounds = 2 + len(infos) + sum(len(u.sigs) for i in infos.values() for u in i.units)

    def hit(mod: str, sym: str | None, seen: set | None = None) -> bool:
        if mod in whole:
            return True
        names_here = aff.get(mod, set())
        if sym is None:
            return bool(names_here)
        if sym in names_here:
            return True
        # re-exported (`from x import sym` anywhere in mod, also inside try/if): follow it
        info = infos.get(mod)
        seen = set() if seen is None else seen
        if not info or (mod, sym) in seen:
            return False
        seen.add((mod, sym))
        return any(hit(src, s, seen) for src, s in info.imports.get(sym, ()))

    def module_hit(denoted: str, rest: str, src: str) -> bool:
        """A use `<name>.<rest>` where <name> is the module `denoted`: resolve the chain to
        the longest known module, then the attribute of it that is used."""
        parts = [*denoted.split("."), *(rest.split(".") if rest else [])]
        for k in range(len(parts), 0, -1):
            m = ".".join(parts[:k])
            if m not in infos:
                continue
            if src.startswith(m + "."):  # stops above the imported module: be safe
                return hit(src, None)
            return hit(m, parts[k] if k < len(parts) else None)
        return hit(src, None)

    def ref_hit(mod: str, info: ModInfo, ref: str) -> bool:
        head, _, rest = ref.partition(".")
        if head in aff.get(mod, ()):
            return True
        for src, sym in info.imports.get(head, ()):
            if sym is not None:
                if hit(src, sym):
                    return True
                continue
            # `import a.b.c` binds the top package a; `import a.b.c as x` and
            # `from a.b import c` bind the module a.b.c itself
            denoted = head if "." in src and head == src.split(".")[0] else src
            if module_hit(denoted, rest, src):
                return True
        return False

    changed = True
    rounds = 0
    while changed:
        rounds += 1
        if rounds > max_rounds:
            raise PropagationLimit(f"no fixed point after {max_rounds} rounds")
        changed = False
        for mod, info in infos.items():
            if mod in whole:
                continue
            if any(hit(s, None) for s in info.stars):
                whole.add(mod)
                changed = True
                continue
            done = aff[mod]
            for u in info.units:
                if u.kind == "doc" or (u.sigs and u.sigs.keys() <= done):
                    continue
                if u.kind == "import":
                    # a bound module object is followed through its attributes instead
                    new = {n for n, (src, sym) in u.targets if sym is not None and hit(src, sym)}
                    if new - done:
                        done.update(new)  # in place: `done` is aff[mod]
                        changed = True
                elif any(ref_hit(mod, info, r) for r in u.refs):
                    if u.kind == "other":
                        whole.add(mod)
                        changed = True
                        break
                    # not `done |= keys`: with dict_keys that builds a new set and the
                    # loop never reaches a fixed point
                    done.update(u.sigs)
                    changed = True
    return aff, whole


def route_pattern(path: str) -> re.Pattern[str]:
    """/orders/{order_id}/refunds -> matches /orders/{order.id}/refunds, /orders/{o['id']}/refunds
    (f-strings) or /orders/42/refunds, not /orders/42/refunds/x."""
    parts = re.split(r"(\{[^}]*\})", path)
    segment = r"(?:\{[^}\n]*\}|[^/\"'\s?#{}]+)"
    body = "".join(segment if p.startswith("{") else re.escape(p) for p in parts if p)
    return re.compile(body + r"(?![\w/{-])")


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


def code_infos(root: Path, extra: set[str]) -> dict[str, ModInfo]:
    """Parsed modules of app/, scripts/ and tests/ as they are on disk. `extra`: module
    names that count as known for import resolution (e.g. deleted modules)."""
    paths = {
        module_name(p.relative_to(root).as_posix()): p
        for top in ("app", "scripts", "tests")
        for p in sorted((root / top).rglob("*.py"))
    }
    known = set(paths) | extra
    infos = {}
    for mod, p in paths.items():
        try:
            text = p.read_text(encoding="utf-8")
            infos[mod] = parse_info(text, mod, p.name == "__init__.py", known)
        except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
            infos[mod] = ModInfo([], {}, set())
    return infos


def select(changed: list[str], root: Path, old_sources: dict[str, str] | None = None) -> Selection:
    """`old_sources`: repo path -> the file's previous text ("" if it is new). A changed
    .py file found there is followed by name; any other one by module."""
    sel = Selection()
    tests = list_test_files(root)
    by_module = {module_name(t.relative_to(root).as_posix()): t for t in tests}
    importers = import_graph(root)
    old_sources = old_sources or {}
    infos = code_infos(root, {module_name(p) for p in changed if p.endswith(".py")})
    texts: dict[Path, str] = {}

    def rel(p: Path) -> str:
        return p.relative_to(root).as_posix()

    def text_of(t: Path) -> str:
        if t not in texts:
            try:
                texts[t] = t.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                texts[t] = ""
        return texts[t]

    def route_tests(routes: set[str]) -> set[Path]:
        pats = [route_pattern(r) for r in routes]
        return {t for t in tests if any(p.search(text_of(t)) for p in pats)}

    def by_name(path: str, mod: str) -> tuple[set[str], set[str], str] | None:
        """(affected modules other than mod, affected route paths, note), or None when the
        change can't be followed by name (unknown old text, a file that doesn't parse)."""
        if path not in old_sources:
            return None
        new_path = root / path
        known = set(infos) | {mod}
        is_pkg = new_path.name == "__init__.py"
        try:
            old = parse_info(old_sources[path], mod, is_pkg, known)
            new_text = new_path.read_text(encoding="utf-8") if new_path.is_file() else ""
            new = parse_info(new_text, mod, is_pkg, known)
        except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
            return None
        names, other = diff_names(old, new)
        if not names and not other:
            return set(), set(), "no code change (comments or formatting only)"
        try:
            aff, entire = propagate(infos, mod, names, other or not new_path.is_file())
        except PropagationLimit:
            return None
        users = {m for m in infos if m != mod and (m in entire or aff.get(m))}
        if names == {"__doc__"} and not other and not users and aff.get(mod) == {"__doc__"}:
            return set(), set(), "no code change (module docstring only, not read by code)"
        routes = set()
        for m in {mod} | users:
            if not m.startswith("app.api.") or m not in infos:
                continue
            for u in infos[m].units:
                if m in entire or u.sigs.keys() & aff.get(m, set()):
                    routes.update(u.routes)
        what = "the whole module" if other else ", ".join(sorted(names))
        return users, routes, f"changed {what}"

    def by_module_closure(mod: str) -> tuple[set[str], set[str]]:
        users = closure(mod, importers)
        routes = set()
        for m in {mod} | users:
            if m.startswith("app.api.") and m in infos:
                for u in infos[m].units:
                    routes.update(u.routes)
        return users, routes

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
        loader = next((m for pre, m in DATA_LOADERS.items() if path.startswith(pre)), None)
        if loader is not None:
            if not (root / loader).is_file():
                whole(path, f"data file, its loader {loader} is missing")
                continue
            # the file is the loader's data: follow the loader as a whole module
            mod, followed = module_name(loader), None
        else:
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
            followed = by_name(path, mod)
        if loader is not None:
            users, routes = by_module_closure(mod)
            note = f"read by {loader}"
        elif followed is None:
            users, routes = by_module_closure(mod)
            note = ""
        else:
            users, routes, note = followed
            if not users and not routes and note.startswith("no code change"):
                sel.reasons[path] = note
                continue
            if "tests.conftest" in users:
                whole(path, f"{note}; tests/conftest.py uses it")
                continue
        prefix = f"{note}; " if note else ""
        found = {by_module[m] for m in users if m in by_module} | route_tests(routes)
        if path.startswith("tests/"):
            if name.startswith("test_") and (root / path).is_file():
                found.add(root / path)
            if found:
                add(path, sorted(found), f"{prefix}test file / imported by")
            elif (root / path).is_file():
                whole(path, f"{prefix}test helper with no importer")
            continue

        # Name match for the module itself and every app module that depends on it: a test
        # reaching a service over HTTP imports neither the service nor the route.
        app_mods = {mod} | {m for m in users if m.startswith("app.")}
        words = set().union(*(area_words(m.rsplit(".", 1)[-1]) for m in app_mods))
        found |= {t for t in tests if words & name_words(t.stem)}
        if any(m.startswith(("app.api.", "app.schemas.")) for m in app_mods):
            found |= {t for t in tests if t.name in API_TESTS}
        if found:
            add(path, sorted(found), f"{prefix}imported by / name match / route")
        else:
            whole(path, f"{prefix}no related test found (fail safe)")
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
        # git writes paths and file contents as UTF-8 whatever the locale (cp1252 on Windows)
        return subprocess.run(
            ["git", *args],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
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


def diff_base(root: Path, base: str | None = None) -> str:
    """The commit the changes are measured from: HEAD, or the merge base with `base`."""
    if not base:
        return _git(root, "rev-parse", "--verify", "-q", "HEAD^{commit}").strip()
    for ref in (base, f"origin/{base}"):
        try:
            return _git(root, "merge-base", ref, "HEAD").strip()
        except GitError:
            continue
    raise GitError(f"base ref {base!r} not found (nor origin/{base})")


def old_sources(root: Path, ref: str, paths: list[str]) -> dict[str, str]:
    """The text of each changed .py file at `ref`; "" for a file that did not exist there."""
    py = [p for p in paths if p.endswith(".py")]
    if not py:
        return {}
    listed = _git(root, "ls-tree", "-r", "-z", "--name-only", ref, "--", *py)
    present = {p for p in listed.split("\0") if p}
    return {p: _git(root, "show", f"{ref}:{p}") if p in present else "" for p in py}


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
        # no "before" to compare with: follow each file as a whole module
        sel = select(normalize(args.files, root, Path.cwd()), root)
    else:
        try:
            paths = changed_files(root, args.base)
        except GitError as e:
            print(f"related_tests: {e}; running the whole suite", file=sys.stderr)
            paths, sel = [], Selection(run_all=True)
        else:
            try:
                olds = old_sources(root, diff_base(root, args.base), paths)
            except GitError as e:
                print(f"related_tests: {e}; following whole modules", file=sys.stderr)
                olds = None
            sel = select(paths, root, olds)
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
