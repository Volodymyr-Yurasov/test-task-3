#!/usr/bin/env python3
"""Check DeskAPI's /api/v1 routes against the permission matrix and the endpoint conventions.
Reads the files only (no app import, no database, no Docker), stdlib only, Python >= 3.10.

Usage (from anywhere; the repo is found from this script's location, or pass --root):

    python3 .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py
    python3 .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py --json
    python3 .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py --list-rules

Exit code: 0 no errors (warnings allowed), 1 errors (or warnings with --strict), 2 usage error.

What it compares:
- every `@router.<method>(...)` in app/api/v1/*.py, with the roles it allows, read from
  `require_role(...)` in `dependencies=[...]`, in parameter annotations, in module aliases
  (`SupportOrManager = Depends(require_role(...))`, also imported from another router) and in
  guard functions that call such an alias; also `APIRouter(dependencies=...)` and
  `include_router(..., prefix=, dependencies=)` in app/main.py. Names are resolved per module,
  following `from app.api.v1.<mod> import Name`. `_user: CurrentUser` = any role, on purpose;
  a RequestContext parameter alone is no role decision (R104);
- `MATRIX` in tests/test_permissions_matrix.py (method, path template, allowed roles);
- the routers included in app/main.py.
It is a fast pre-check, not a replacement for tests/test_permissions_matrix.py, which calls
every route as every role.

To accept a finding, put a comment with a reason on the reported line or the line above:
    # endpoint-check: ignore R107 -- the id is a slug, not a DB key
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

ERROR, WARNING, IGNORED = "error", "warning", "ignored"
ALL_ROLES = frozenset({"manager", "support", "analyst"})
API_PREFIX = "/api/v1"
ROUTERS = "app/api/v1"
MAIN = "app/main.py"
MATRIX_FILE = "tests/test_permissions_matrix.py"
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

# code -> (level, what is wrong, how to fix it)
RULES: dict[str, tuple[str, str, str]] = {
    "R100": (ERROR, "the file does not parse", "Fix the syntax error."),
    "R101": (
        ERROR,
        "route has no row in MATRIX (tests/test_permissions_matrix.py)",
        "Add Call(METHOD, path_template, ROLES, success_status, builder) to MATRIX; the "
        "template is the path as FastAPI registers it, e.g. /api/v1/orders/{order_id}.",
    ),
    "R102": (
        ERROR,
        "the roles in MATRIX differ from the roles the route allows",
        "Decide who may call it (docs/PLAN.md §3), then make require_role(...) and the "
        "MATRIX row say the same.",
    ),
    "R103": (
        ERROR,
        "MATRIX row for a route that does not exist",
        "Fix the method or path template in the row, or remove it with the route.",
    ),
    "R104": (
        WARNING,
        "no explicit role decision: any authenticated role can call it",
        "Add dependencies=[Depends(require_role(...))], or take `_user: CurrentUser` to say "
        "on purpose that every role may.",
    ),
    "R109": (
        ERROR,
        "write route without a role decision: every authenticated role, analysts included, "
        "can change data",
        "Add dependencies=[Depends(require_role(...))] (e.g. SupportOrManager).",
    ),
    "R105": (
        WARNING,
        "no response_model",
        "Declare response_model= (a schema in app/schemas/) so OpenAPI documents the "
        "response and extra fields are never leaked; 204 needs none.",
    ),
    "R106": (
        WARNING,
        "no docstring (it becomes the OpenAPI description)",
        "One or two sentences: what it does, which roles, the main rules and error codes.",
    ),
    "R107": (
        WARNING,
        "path parameter typed as bare int/str",
        "Use a bounded alias, e.g. OrderId = Annotated[int, Path(ge=1, le=DB_INT_MAX)], so a "
        "huge or negative id is a 422, not a database error.",
    ),
    "R108": (
        WARNING,
        "write route without a RequestContext parameter",
        "Take `ctx: Annotated[RequestContext, Depends(get_request_context)]` and pass it to "
        "the service, which records audit.record(db, ctx, ...) in the same transaction.",
    ),
    "R110": (
        WARNING,
        "no OpenAPI tag",
        'Set tags=["<area>"] on the APIRouter or on the route.',
    ),
    "R111": (
        ERROR,
        "router module is not included in app/main.py",
        "Import the module in app/main.py and add api_v1.include_router(<module>.router).",
    ),
    "R112": (
        ERROR,
        "route path is not a string literal, so the route can't be checked",
        'Write the path literally: @router.get("/orders/{order_id}/notes").',
    ),
    "R113": (
        ERROR,
        "duplicate MATRIX row",
        "Keep one row per (method, path template).",
    ),
    "R190": (
        ERROR,
        "ignore comment without a reason",
        "Write why: `# endpoint-check: ignore R107 -- the id is a slug`.",
    ),
}

IGNORE_RE = re.compile(
    r"#\s*endpoint-check:\s*ignore\s+(R\d{3}(?:[\s,]+R\d{3})*)\s*(?:--|:|-)?\s*(.*)$"
)


@dataclass
class Finding:
    path: str
    line: int
    code: str
    level: str
    message: str
    fix: str
    route: str


@dataclass
class Route:
    key: str  # "POST /api/v1/orders"
    method: str
    path: str
    file: str
    line: int
    roles: frozenset[str]
    explicit: bool
    has_ctx: bool
    response_model: bool
    status_code: int | None
    docstring: bool
    tagged: bool
    bare_path_params: list[tuple[str, int]] = field(default_factory=list)


def _name(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return _name(node.func)
    return None


def _kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _str(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


DEPENDS = ("Depends", "Security")
MAIN_MODULE = "__main__"


def _seq(node: ast.AST | None) -> list[ast.AST]:
    """Elements of a dependencies=[...] or (...) argument."""
    return list(node.elts) if isinstance(node, ast.List | ast.Tuple) else []


class Aliases:
    """Per-module names that stand for a set of roles (`require_role` wrappers, guard
    functions) or for a RequestContext. `from app.api.v1.<mod> import Name` is followed to
    the defining module, so two modules may use the same name for different things."""

    def __init__(self) -> None:
        self.roles: dict[str, dict[str, frozenset[str]]] = {}
        self.ctx: dict[str, set[str]] = {}
        self.imports: dict[str, dict[str, tuple[str, str]]] = {}

    def _lookup_roles(self, mod: str, name: str, depth: int = 0) -> frozenset[str] | None:
        if name in self.roles.get(mod, {}):
            return self.roles[mod][name]
        if depth < 10 and name in self.imports.get(mod, {}):
            src, orig = self.imports[mod][name]
            return self._lookup_roles(src, orig, depth + 1)
        return ALL_ROLES if name == "CurrentUser" else None

    def _lookup_ctx(self, mod: str, name: str, depth: int = 0) -> bool:
        if name in self.ctx.get(mod, set()):
            return True
        if depth < 10 and name in self.imports.get(mod, {}):
            src, orig = self.imports[mod][name]
            return self._lookup_ctx(src, orig, depth + 1)
        return name == "RequestContext"

    def roles_of(self, node: ast.AST | None, mod: str) -> frozenset[str] | None:
        """Roles an expression restricts to (None: not a role decision)."""
        if node is None:
            return None
        if isinstance(node, ast.Name):
            return self._lookup_roles(mod, node.id)
        if isinstance(node, ast.Call):
            fn = _name(node.func)
            if fn == "require_role":
                roles = set()
                for a in node.args:
                    r = _str(a) or (a.attr if isinstance(a, ast.Attribute) else None)
                    if r:
                        roles.add(r.lower())
                return frozenset(roles)
            if fn in DEPENDS and node.args:
                return self.roles_of(node.args[0], mod)
            return None
        if isinstance(node, ast.Subscript) and _name(node.value) == "Annotated":
            elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            for e in elts[1:]:
                r = self.roles_of(e, mod)
                if r is not None:
                    return r
        return None

    def is_ctx(self, node: ast.AST | None, mod: str) -> bool:
        if node is None:
            return False
        if isinstance(node, ast.Name):
            return self._lookup_ctx(mod, node.id)
        if isinstance(node, ast.Subscript) and _name(node.value) == "Annotated":
            elts = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            return self.is_ctx(elts[0], mod)
        return False

    def learn(self, modules: dict[str, ast.Module]) -> None:
        """Aliases and guard functions of every module, repeated until nothing new is learned
        so chains (imports of aliases of aliases) resolve."""
        for mod, tree in modules.items():
            self.roles.setdefault(mod, {})
            self.ctx.setdefault(mod, set())
            imports = self.imports.setdefault(mod, {})
            for node in tree.body:
                if (
                    isinstance(node, ast.ImportFrom)
                    and node.module
                    and node.level == 0
                    and node.module.startswith(ROUTERS.replace("/", ".") + ".")
                ):
                    src = node.module.rsplit(".", 1)[1]
                    for a in node.names:
                        imports[a.asname or a.name] = (src, a.name)
        for _ in range(10):
            before = repr((self.roles, self.ctx))
            for mod, tree in modules.items():
                for node in tree.body:
                    if isinstance(node, ast.Assign | ast.AnnAssign) and node.value is not None:
                        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                        roles = self.roles_of(node.value, mod)
                        for t in targets:
                            if isinstance(t, ast.Name):
                                if roles is not None:
                                    self.roles[mod][t.id] = roles
                                if self.is_ctx(node.value, mod):
                                    self.ctx[mod].add(t.id)
                    elif isinstance(node, ast.FunctionDef) and not node.decorator_list:
                        found = [
                            r
                            for n in ast.walk(node)
                            if isinstance(n, ast.Name | ast.Call)
                            and (r := self.roles_of(n, mod)) is not None
                        ]
                        if found:
                            self.roles[mod][node.name] = frozenset.intersection(*found)
            if repr((self.roles, self.ctx)) == before:
                break


@dataclass
class Mount:
    """How app/main.py includes a router module: extra prefix and role dependencies."""

    included: bool = False
    prefix: str = ""
    restrict: list[frozenset[str]] = field(default_factory=list)


def _router_info(tree: ast.Module, mod: str, aliases: Aliases) -> dict[str, tuple[str, bool, list]]:
    """router variable -> (prefix, has tags, role restrictions from APIRouter(dependencies))."""
    out = {}
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Call)
            and _name(node.value.func) == "APIRouter"
        ):
            call = node.value
            prefix = _str(_kw(call, "prefix")) or ""
            tags = _kw(call, "tags")
            restrict = [
                r for d in _seq(_kw(call, "dependencies")) if (r := aliases.roles_of(d, mod))
            ]
            for t in node.targets:
                if isinstance(t, ast.Name):
                    out[t.id] = (prefix, isinstance(tags, ast.List) and bool(tags.elts), restrict)
    return out


def _is_route_decorator(dec: ast.AST, routers: dict) -> bool:
    return (
        isinstance(dec, ast.Call)
        and isinstance(dec.func, ast.Attribute)
        and isinstance(dec.func.value, ast.Name)
        and dec.func.value.id in routers
        and dec.func.attr in HTTP_METHODS
    )


def _routes_in(
    tree: ast.Module, rel: str, mod: str, aliases: Aliases, mount: Mount, problems: list[Finding]
) -> list[Route]:
    routers = _router_info(tree, mod, aliases)
    routes = []
    for node in tree.body:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for dec in node.decorator_list:
            if not _is_route_decorator(dec, routers):
                continue
            assert isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
            assert isinstance(dec.func.value, ast.Name)
            prefix, router_tags, router_restrict = routers[dec.func.value.id]
            sub = _str(dec.args[0]) if dec.args else _str(_kw(dec, "path"))
            if sub is None:
                problems.append(_finding("R112", rel, dec.lineno, rel, node.name))
                continue
            method = dec.func.attr.upper()
            path = API_PREFIX + mount.prefix + prefix + sub
            restrict: list[frozenset[str]] = [*mount.restrict, *router_restrict]
            for d in _seq(_kw(dec, "dependencies")):
                r = aliases.roles_of(d, mod)
                if r is not None:
                    restrict.append(r)
            args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            has_ctx = False
            for a in args:
                r = aliases.roles_of(a.annotation, mod)
                if r is not None:
                    restrict.append(r)
                has_ctx = has_ctx or aliases.is_ctx(a.annotation, mod)
            # Only a role check counts as a decision; a RequestContext says nothing about roles.
            explicit = bool(restrict)
            roles = frozenset.intersection(*restrict) if restrict else ALL_ROLES
            status = _kw(dec, "status_code")
            dec_tags = _kw(dec, "tags")
            bare = []
            by_name = {a.arg: a for a in args}
            for p in re.findall(r"{(\w+)(?::\w+)?}", path):
                a = by_name.get(p)
                ann = a.annotation if a is not None else None
                if a is not None and isinstance(ann, ast.Name) and ann.id in ("int", "str"):
                    bare.append((p, a.lineno))
            routes.append(
                Route(
                    key=f"{method} {path}",
                    method=method,
                    path=path,
                    file=rel,
                    line=node.lineno,
                    roles=roles,
                    explicit=explicit,
                    has_ctx=has_ctx,
                    response_model=_kw(dec, "response_model") is not None,
                    status_code=status.value if isinstance(status, ast.Constant) else None,
                    docstring=ast.get_docstring(node) is not None,
                    tagged=router_tags or (isinstance(dec_tags, ast.List) and bool(dec_tags.elts)),
                    bare_path_params=bare,
                )
            )
    return routes


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def router_files(root: Path) -> list[Path]:
    return sorted(p for p in (root / ROUTERS).glob("*.py") if p.name != "__init__.py")


def mounts(main_tree: ast.Module, aliases: Aliases) -> dict[str, Mount]:
    """Router module name -> how app/main.py includes it."""
    out: dict[str, Mount] = {}
    for n in ast.walk(main_tree):
        if isinstance(n, ast.Call) and _name(n.func) == "include_router" and n.args:
            a = n.args[0]
            if isinstance(a, ast.Attribute) and isinstance(a.value, ast.Name):
                restrict = [
                    r
                    for d in _seq(_kw(n, "dependencies"))
                    if (r := aliases.roles_of(d, MAIN_MODULE))
                ]
                out[a.value.id] = Mount(True, _str(_kw(n, "prefix")) or "", restrict)
    return out


def collect_routes(root: Path, problems: list[Finding] | None = None) -> list[Route]:
    problems = [] if problems is None else problems
    modules: dict[str, ast.Module] = {}
    rels: dict[str, str] = {}
    for p in router_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            modules[p.stem] = _parse(p)
            rels[p.stem] = rel
        except (SyntaxError, UnicodeDecodeError) as e:
            problems.append(_finding("R100", rel, getattr(e, "lineno", 1) or 1, rel, str(e)))
    main_tree = _parse(root / MAIN)
    aliases = Aliases()
    aliases.learn({**modules, MAIN_MODULE: main_tree})
    mounted = mounts(main_tree, aliases)
    routes = []
    for mod, tree in modules.items():
        routes += _routes_in(tree, rels[mod], mod, aliases, mounted.get(mod, Mount()), problems)
    return routes


def _set_value(node: ast.AST, sets: dict[str, frozenset[str]]) -> frozenset[str] | None:
    if isinstance(node, ast.Name):
        return sets.get(node.id)
    if isinstance(node, ast.Call) and _name(node.func) in ("frozenset", "set") and node.args:
        return _set_value(node.args[0], sets)
    if isinstance(node, ast.Set | ast.List | ast.Tuple):
        vals = [_str(e) for e in node.elts]
        return frozenset(v for v in vals if v) if all(vals) else None
    return None


def parse_matrix(
    path: Path,
) -> tuple[dict[str, tuple[frozenset[str] | None, int]], list[tuple[str, int]]]:
    """('METHOD path' -> (allowed roles, line), duplicate rows) from MATRIX = [Call(...)]."""
    tree = _parse(path)
    sets: dict[str, frozenset[str]] = {}
    rows: dict[str, tuple[frozenset[str] | None, int]] = {}
    dupes: list[tuple[str, int]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if not isinstance(target, ast.Name):
            continue
        value = _set_value(node.value, sets)
        if value is not None:
            sets[target.id] = value
        if target.id == "MATRIX" and isinstance(node.value, ast.List):
            for call in node.value.elts:
                if isinstance(call, ast.Call) and len(call.args) >= 3:
                    method, path_ = _str(call.args[0]), _str(call.args[1])
                    if method and path_:
                        key = f"{method} {path_}"
                        if key in rows:
                            dupes.append((key, call.lineno))
                        else:
                            rows[key] = (_set_value(call.args[2], sets), call.lineno)
    return rows, dupes


def _finding(code: str, path: str, line: int, route: str, extra: str = "") -> Finding:
    level, what, fix = RULES[code]
    return Finding(path, line, code, level, f"{what}{': ' + extra if extra else ''}", fix, route)


def _fmt(roles: frozenset[str] | None) -> str:
    return "{" + ", ".join(sorted(roles)) + "}" if roles is not None else "(unreadable)"


def _defines_routes(path: Path) -> bool:
    try:
        tree = _parse(path)
    except (SyntaxError, UnicodeDecodeError):
        return False
    routers = {
        t.id
        for n in tree.body
        if isinstance(n, ast.Assign) and _name(n.value) == "APIRouter"
        for t in n.targets
        if isinstance(t, ast.Name)
    }
    return any(
        _is_route_decorator(d, dict.fromkeys(routers))
        for n in tree.body
        if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)
        for d in n.decorator_list
    )


def check_repo(root: Path) -> list[Finding]:
    findings: list[Finding] = []
    routes = collect_routes(root, findings)
    matrix, dupes = parse_matrix(root / MATRIX_FILE)
    included = set(mounts(_parse(root / MAIN), Aliases()))
    by_key = {r.key: r for r in routes}

    for p in router_files(root):
        rel = p.relative_to(root).as_posix()
        if p.stem not in included and _defines_routes(p):
            findings.append(_finding("R111", rel, 1, rel))

    for r in routes:
        add = lambda code, extra="", line=r.line, r=r: findings.append(  # noqa: E731
            _finding(code, r.file, line, r.key, extra)
        )
        if r.key not in matrix:
            add("R101")
        else:
            allowed, _ = matrix[r.key]
            if allowed != r.roles:
                add("R102", f"MATRIX {_fmt(allowed)}, route {_fmt(r.roles)}")
        if not r.explicit:
            add("R109" if r.method in WRITE_METHODS else "R104")
        if not r.response_model and r.status_code != 204:
            add("R105")
        if not r.docstring:
            add("R106")
        for name, line in r.bare_path_params:
            add("R107", name, line)
        if r.method in WRITE_METHODS and not r.has_ctx:
            add("R108")
        if not r.tagged:
            add("R110")

    for key, (_, line) in matrix.items():
        if key not in by_key:
            findings.append(_finding("R103", MATRIX_FILE, line, key))
    for key, line in dupes:
        findings.append(_finding("R113", MATRIX_FILE, line, key))
    files = [p.relative_to(root).as_posix() for p in router_files(root)] + [MAIN, MATRIX_FILE]
    return apply_ignores(root, findings, files)


def apply_ignores(root: Path, findings: list[Finding], files: list[str]) -> list[Finding]:
    """Apply ignore comments found in `files` (all of them, so a reason-less ignore is
    reported even in a file without findings)."""
    ignores: dict[str, dict[int, tuple[set[str], str]]] = {}
    extra: list[Finding] = []
    for rel in sorted(set(files) | {f.path for f in findings}):
        ignores[rel] = {}
        try:
            lines = (root / rel).read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for i, text in enumerate(lines, start=1):
            m = IGNORE_RE.search(text)
            if m:
                reason = m.group(2).strip()
                ignores[rel][i] = (set(re.findall(r"R\d{3}", m.group(1))), reason)
                if not reason:
                    extra.append(_finding("R190", rel, i, rel))
    for f in findings:
        for at in (f.line, f.line - 1):
            codes, reason = ignores.get(f.path, {}).get(at, (set(), ""))
            if f.code in codes:
                f.level = IGNORED
                f.message += f" (ignored: {reason or 'no reason given'})"
                break
    return sorted(findings + extra, key=lambda f: (f.path, f.line, f.code))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", help="repository root (default: found from this script)")
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    ap.add_argument("--list-rules", action="store_true", help="print every rule and exit")
    args = ap.parse_args(argv)

    if args.list_rules:
        for code, (level, what, fix) in RULES.items():
            print(f"{code} {level:<8} {what}\n              fix: {fix}")
        return 0
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[4]
    for need in (MAIN, MATRIX_FILE, ROUTERS):
        if not (root / need).exists():
            print(f"check_endpoints: {need} not found under {root}", file=sys.stderr)
            return 2
    try:
        findings = check_repo(root)
    except (SyntaxError, UnicodeDecodeError) as e:
        print(f"check_endpoints: cannot parse {MAIN} or {MATRIX_FILE}: {e}", file=sys.stderr)
        return 2
    errors = sum(f.level == ERROR for f in findings)
    warnings = sum(f.level == WARNING for f in findings)
    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        for f in findings:
            print(f"{f.path}:{f.line}: {f.code} {f.level}: [{f.route}] {f.message}")
            if f.level != IGNORED:
                print(f"    fix: {f.fix}")
        n = len(collect_routes(root))
        print(
            f"check_endpoints: {n} route(s), {errors} error(s), {warnings} warning(s)",
            file=sys.stderr,
        )
    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
