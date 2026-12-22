#!/usr/bin/env python3
"""Find float arithmetic and other unsafe money handling in DeskAPI code. Reads the files only:
no imports of the code, stdlib only, Python >= 3.10.

Usage (from anywhere inside the repo):

    python3 .claude/skills/deskapi-money/scripts/check_money.py              # changed files
    python3 .claude/skills/deskapi-money/scripts/check_money.py --base main  # + branch commits
    python3 .claude/skills/deskapi-money/scripts/check_money.py --all        # every file in scope
    python3 .claude/skills/deskapi-money/scripts/check_money.py app/services/pricing.py
    python3 .claude/skills/deskapi-money/scripts/check_money.py --list-rules

Exit code: 0 no errors (warnings allowed), 1 errors (or warnings with --strict), 2 usage error.

"Money" is recognised by name: an identifier, attribute, dict key or column name with a money
word (cents, amount, price, total, discount, tax, vat, shipping, refund, fee, cost, gross,
net...) and none of the words that make it something else (_at, _id, count, rate, bp, days,
seconds...). So `rng.random() < 0.25` in the seed is fine, `total_cents * 1.2` is not.

Limits: it judges by names, so a float hidden behind a function call or a non-money name
(`n = n * 0.2` where n is later added to a total) is not seen, and `x // 100` truncation is
not flagged (it is integer code; say the rounding rule in a comment).
A name assigned a float literal anywhere in the file counts as a float everywhere in it
(no scopes), so a local that shadows it may need an ignore comment.

To accept a finding, put a comment with a reason on the line or the line above:
    # money-check: ignore F104 -- display only, never stored or summed
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import string
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

ERROR, WARNING, IGNORED = "error", "warning", "ignored"

# code -> (level, what is wrong, how to fix it)
RULES: dict[str, tuple[str, str, str]] = {
    "F100": (ERROR, "the file does not parse", "Fix the syntax error."),
    "F101": (
        ERROR,
        "float literal in money arithmetic, comparison or value",
        "Use integer cents (4.90 EUR = 490). Percentages are basis points (20% = 2000).",
    ),
    "F102": (
        ERROR,
        "float() on a money value, or a money value made with float()",
        "Keep money as int cents; parse input with int(), or Decimal(str) for a percentage.",
    ),
    "F103": (
        WARNING,
        "float() in app code",
        "App code has no floats today. If this is money, use int cents; if not, add an "
        "ignore comment saying what it is.",
    ),
    "F104": (
        ERROR,
        "true division `/` on money (gives a float)",
        "Use `//` with an explicit rounding rule, pricing.allocate() to split an amount, "
        "refunds.unit_share() for units, or Decimal(...) / Decimal(...) then "
        ".quantize(Decimal(1), rounding=ROUND_HALF_UP).",
    ),
    "F105": (
        ERROR,
        "round() / math.floor / ceil / trunc on money",
        "round() rounds half-to-even and works on floats. Use integer arithmetic, e.g. "
        "half-up a/b = (2*a + b) // (2*b), or Decimal.quantize(rounding=ROUND_HALF_UP).",
    ),
    "F106": (
        ERROR,
        "Decimal made from a float (inexact: Decimal(0.1) != Decimal('0.1'))",
        "Build Decimal from an int or a str: Decimal(amount_cents), Decimal('0.1').",
    ),
    "F107": (
        ERROR,
        "money typed as float",
        "Type money as int (cents). Pydantic: `amount_cents: int = Field(ge=0)`.",
    ),
    "F108": (
        ERROR,
        "money column with a Float / Numeric / Decimal type",
        "Money columns are BigInteger `*_cents` (PLAN §2): sa.BigInteger(), never Numeric.",
    ),
    "F109": (
        WARNING,
        "money column with a 32-bit integer type",
        "Use BigInteger like every other *_cents column.",
    ),
    "F110": (
        WARNING,
        "Decimal.quantize without rounding=ROUND_HALF_UP",
        "The default context rounds half-to-even; DeskAPI rounds half-up at every defined "
        "step: .quantize(Decimal(1), rounding=ROUND_HALF_UP).",
    ),
    "F111": (
        WARNING,
        "Decimal money field in an API schema",
        "The API returns money as int cents; convert with int(...quantize(...)) in the "
        "service and type the field as int.",
    ),
    "F112": (
        ERROR,
        "money formatted as a float (`:.2f`, `%.2f`)",
        "Format cents with pricing.format_eur(cents) (integer division, no float).",
    ),
    "F113": (
        WARNING,
        "int() of a money × Decimal product truncates instead of rounding",
        "Round first: int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP)), or use "
        "pricing._half_up_bp().",
    ),
    "F190": (
        ERROR,
        "ignore comment without a reason",
        "Write why: `# money-check: ignore F104 -- display only, never stored`.",
    ),
}

MONEY_WORDS = {
    "cent", "amount", "price", "total", "subtotal", "discount", "tax", "vat", "shipping",
    "refund", "refunded", "fee", "cost", "gross", "net", "money", "eur", "balance", "paid",
}  # fmt: skip
NOT_MONEY_WORDS = {
    "at", "id", "ids", "count", "no", "number", "num", "seconds", "second", "minutes",
    "minute", "hours", "hour", "days", "day", "time", "rate", "ratio", "bp", "pct",
    "percent", "qty", "quantity", "len", "code", "status", "reason", "kind", "key", "index",
    "idx", "flag", "is", "has", "step", "url", "path", "name", "date", "type", "page",
    "item", "timeout", "latency", "share", "size", "ms",
}  # fmt: skip
FLOAT_TYPES = {"Float", "FLOAT", "Numeric", "NUMERIC", "DECIMAL", "REAL", "Double", "DOUBLE",
               "DOUBLE_PRECISION"}  # fmt: skip
INT32_TYPES = {"Integer", "INTEGER", "SmallInteger", "SMALLINT", "INT"}
PASSTHROUGH = {"sum", "abs", "int", "min", "max", "sorted"}
MATH_ROUNDERS = {"floor", "ceil", "trunc"}
SCOPE = ("app/", "scripts/", "migrations/")
IGNORE_RE = re.compile(
    r"#\s*money-check:\s*ignore\s+(F\d{3}(?:\s*,\s*F\d{3})*)\s*(?:--|:|-)?\s*(.*)$"
)


@dataclass
class Finding:
    path: str
    line: int
    col: int
    code: str
    level: str
    message: str
    fix: str


def _words(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name).lower()
    out = []
    for w in re.split(r"[_\d]+", name):
        if not w:
            continue
        if w.endswith("es") and w[:-2] in MONEY_WORDS:
            w = w[:-2]
        elif w.endswith("s") and w[:-1] in MONEY_WORDS | NOT_MONEY_WORDS:
            w = w[:-1] if w not in NOT_MONEY_WORDS else w
        out.append(w)
    return out


def is_money_name(name: str) -> bool:
    words = _words(name)
    if "cent" in words:  # *_cents is money by convention, whatever else is in the name
        return True
    return any(w in MONEY_WORDS for w in words) and not any(w in NOT_MONEY_WORDS for w in words)


def terminal_name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Call):
        return terminal_name(node.func)
    return None


def is_money(node: ast.AST | None) -> bool:
    """Is this expression a money value, judged by the names in it?"""
    if node is None:
        return False
    if isinstance(node, ast.Name | ast.Attribute):
        return is_money_name(terminal_name(node) or "")
    if isinstance(node, ast.Subscript):
        key = node.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return is_money_name(key.value)
        return is_money(node.value)
    if isinstance(node, ast.BinOp):
        return is_money(node.left) or is_money(node.right)
    if isinstance(node, ast.UnaryOp):
        return is_money(node.operand)
    if isinstance(node, ast.IfExp):
        return is_money(node.body) or is_money(node.orelse)
    if isinstance(node, ast.GeneratorExp | ast.ListComp):
        return is_money(node.elt)
    if isinstance(node, ast.Call) and terminal_name(node.func) in PASSTHROUGH:
        return any(is_money(a) for a in node.args)
    return False


def is_float_const(node: ast.AST) -> bool:
    if isinstance(node, ast.UnaryOp):
        return is_float_const(node.operand)
    return isinstance(node, ast.Constant) and isinstance(node.value, float)


def contains_float_const(node: ast.AST) -> bool:
    return any(is_float_const(n) for n in ast.walk(node) if isinstance(n, ast.Constant))


def is_call_to(node: ast.AST, *names: str) -> bool:
    return isinstance(node, ast.Call) and terminal_name(node.func) in names


def annotation_has(node: ast.AST | None, *names: str) -> bool:
    if node is None:
        return False
    for n in ast.walk(node):
        if terminal_name(n) in names and isinstance(n, ast.Name | ast.Attribute):
            return True
        is_str = isinstance(n, ast.Constant) and isinstance(n.value, str)  # forward refs
        if is_str and any(re.search(rf"\b{x}\b", n.value) for x in names):
            return True
    return False


def target_names(target: ast.AST) -> list[str]:
    if isinstance(target, ast.Tuple | ast.List):
        return [n for t in target.elts for n in target_names(t)]
    if isinstance(target, ast.Subscript):
        key = target.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return [key.value]
    name = terminal_name(target)
    return [name] if name else []


def float_spec(spec: str) -> bool:
    return bool(re.search(r"[fFeEgG%]$", spec.strip()))


class Checker(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.findings: list[Finding] = []
        self.math_imports: set[str] = set()
        self.handled: set[int] = set()  # node ids already reported by a more specific rule
        self.class_depth = 0
        self.float_names: set[str] = set()  # names assigned a float literal in this file

    def collect_float_names(self, tree: ast.AST) -> None:
        for n in ast.walk(tree):
            if isinstance(n, ast.Assign) and is_float_const(n.value):
                self.float_names |= {t.id for t in n.targets if isinstance(t, ast.Name)}
            elif (
                isinstance(n, ast.AnnAssign)
                and isinstance(n.target, ast.Name)
                and n.value is not None
                and is_float_const(n.value)
            ):
                self.float_names.add(n.target.id)

    def has_float(self, node: ast.AST) -> bool:
        """A float literal, or a name assigned one, anywhere in the expression."""
        return any(
            is_float_const(n) or (isinstance(n, ast.Name) and n.id in self.float_names)
            for n in ast.walk(node)
        )

    def add(self, code: str, node: ast.AST) -> None:
        level, what, fix = RULES[code]
        line, col = getattr(node, "lineno", 1), getattr(node, "col_offset", 0) + 1
        self.findings.append(Finding(self.path, line, col, code, level, what, fix))

    # -- assignments ----------------------------------------------------------------------------

    def _money_value(self, names: list[str], value: ast.AST | None, node: ast.AST) -> None:
        if value is None or not any(is_money_name(n) for n in names):
            return
        if contains_float_const(value):
            self.add("F101", value)
        for n in ast.walk(value):
            if is_call_to(n, "float"):
                self.add("F102", n)
                self.handled.add(id(n))
            elif (
                isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) and not self._decimal_div(n)
            ):
                self.add("F104", n)
                self.handled.add(id(n))

    def visit_Assign(self, node: ast.Assign) -> None:
        names = [n for t in node.targets for n in target_names(t)]
        self._money_value(names, node.value, node)
        self._column(node.value, names[0] if names else None)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        names = target_names(node.target)
        money = any(is_money_name(n) for n in names)
        if money and annotation_has(node.annotation, "float"):
            self.add("F107", node.annotation)
        if (
            money
            and self.class_depth
            and self.path.startswith("app/schemas/")
            and annotation_has(node.annotation, "Decimal")
        ):
            self.add("F111", node.annotation)
        self._money_value(names, node.value, node)
        self._column(node.value, names[0] if names else None)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        names = target_names(node.target)
        if any(is_money_name(n) for n in names):
            if isinstance(node.op, ast.Div):
                self.add("F104", node)
            if contains_float_const(node.value):
                self.add("F101", node.value)
        self.generic_visit(node)

    # -- functions and classes ------------------------------------------------------------------

    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if is_money_name(node.name) and annotation_has(node.returns, "float"):
            self.add("F107", node.returns)
        args = node.args
        positional = [*args.posonlyargs, *args.args]
        defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
        pairs = [
            *zip(positional, defaults, strict=True),
            *zip(args.kwonlyargs, args.kw_defaults, strict=True),
        ]
        for arg, default in pairs:
            if not is_money_name(arg.arg):
                continue
            if annotation_has(arg.annotation, "float"):
                self.add("F107", arg.annotation)
            if default is not None and contains_float_const(default):
                self.add("F101", default)
        self.generic_visit(node)

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_Lambda(self, node: ast.Lambda) -> None:
        args = node.args
        positional = [*args.posonlyargs, *args.args]
        defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
        pairs = [
            *zip(positional, defaults, strict=True),
            *zip(args.kwonlyargs, args.kw_defaults, strict=True),
        ]
        for arg, default in pairs:
            if is_money_name(arg.arg) and default is not None and contains_float_const(default):
                self.add("F101", default)
        self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self.class_depth += 1
        self.generic_visit(node)
        self.class_depth -= 1

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module == "math":
            self.math_imports |= {a.asname or a.name for a in node.names if a.name in MATH_ROUNDERS}
        self.generic_visit(node)

    # -- expressions ----------------------------------------------------------------------------

    @staticmethod
    def _decimal_div(node: ast.BinOp) -> bool:
        return is_call_to(node.left, "Decimal") or is_call_to(node.right, "Decimal")

    def visit_BinOp(self, node: ast.BinOp) -> None:
        money = is_money(node.left) or is_money(node.right)
        if isinstance(node.op, ast.Div) and money and not self._decimal_div(node):
            if id(node) not in self.handled:
                self.add("F104", node)
        elif money and (self.has_float(node.left) or self.has_float(node.right)):
            self.add("F101", node)
        if (
            isinstance(node.op, ast.Mod)
            and isinstance(node.left, ast.Constant)
            and isinstance(node.left.value, str)
            and re.search(r"%[-+ #0]*\d*(\.\d+)?[fFeEgG]", node.left.value)
            and is_money(node.right) | any(is_money(e) for e in getattr(node.right, "elts", []))
        ):
            self.add("F112", node)
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        parts = [node.left, *node.comparators]
        if any(is_money(p) for p in parts) and any(self.has_float(p) for p in parts):
            self.add("F101", node)
        self.generic_visit(node)

    def visit_Dict(self, node: ast.Dict) -> None:
        for key, value in zip(node.keys, node.values, strict=True):
            if (
                isinstance(key, ast.Constant)
                and isinstance(key.value, str)
                and is_money_name(key.value)
                and contains_float_const(value)
            ):
                self.add("F101", value)
        self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> None:
        for part in node.values:
            if isinstance(part, ast.FormattedValue) and part.format_spec is not None:
                spec = "".join(
                    str(v.value) for v in part.format_spec.values if isinstance(v, ast.Constant)
                )
                if float_spec(spec) and is_money(part.value):
                    self.add("F112", part)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        name = terminal_name(node.func)
        args = node.args
        for kw in node.keywords:
            if kw.arg and is_money_name(kw.arg) and contains_float_const(kw.value):
                self.add("F101", kw.value)
        if name == "float" and isinstance(node.func, ast.Name) and id(node) not in self.handled:
            if any(is_money(a) for a in args):
                self.add("F102", node)
            elif self.path.startswith("app/"):
                self.add("F103", node)
        elif (
            name == "int"
            and isinstance(node.func, ast.Name)
            and args
            and is_money(args[0])
            and any(is_call_to(n, "Decimal") for n in ast.walk(args[0]))
            and not any(is_call_to(n, "quantize") for n in ast.walk(args[0]))
        ):
            self.add("F113", node)
        elif self._rounder(node.func) and args and is_money(args[0]):
            self.add("F105", node)
        elif name == "Decimal" and args:
            a = args[0]
            float_div = isinstance(a, ast.BinOp) and isinstance(a.op, ast.Div)
            if is_float_const(a) or is_call_to(a, "float") or float_div:
                self.add("F106", node)
                if float_div:
                    self.handled.add(id(a))
        elif name == "quantize" and isinstance(node.func, ast.Attribute):
            rounding = next((k.value for k in node.keywords if k.arg == "rounding"), None)
            if rounding is None and len(args) >= 2:
                rounding = args[1]
            if rounding is None or terminal_name(rounding) != "ROUND_HALF_UP":
                self.add("F110", node)
        elif (
            name == "format"
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Constant)
            and isinstance(node.func.value.value, str)
        ):
            specs = [
                spec
                for _, field, spec, _ in string.Formatter().parse(node.func.value.value)
                if field is not None and spec
            ]
            values = [*args, *(k.value for k in node.keywords)]
            if any(float_spec(s) for s in specs) and any(is_money(v) for v in values):
                self.add("F112", node)
        elif name == "alter_column":
            col = args[1] if len(args) > 1 else None
            type_ = next((k.value for k in node.keywords if k.arg == "type_"), None)
            if isinstance(col, ast.Constant) and isinstance(col.value, str) and type_ is not None:
                self._column_type(col.value, type_, node)
        if name in ("Column", "mapped_column") and id(node) not in self.handled:
            self._column(node, None)
        self.generic_visit(node)

    def _rounder(self, func: ast.AST) -> bool:
        """round(), math.floor/ceil/trunc, or floor/ceil/trunc imported from math."""
        if isinstance(func, ast.Name) and func.id == "round":
            return True
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            return func.value.id == "math" and func.attr in MATH_ROUNDERS
        return isinstance(func, ast.Name) and func.id in self.math_imports

    # -- columns --------------------------------------------------------------------------------

    def _column(self, node: ast.AST | None, fallback: str | None) -> None:
        if not is_call_to(node, "Column", "mapped_column") or id(node) in self.handled:
            return
        assert isinstance(node, ast.Call)
        self.handled.add(id(node))
        args = list(node.args)
        name = fallback
        if args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
            name = args.pop(0).value
        type_ = (
            args[0] if args else next((k.value for k in node.keywords if k.arg == "type_"), None)
        )
        if name and type_ is not None:
            self._column_type(name, type_, node)

    def _column_type(self, name: str, type_: ast.AST, node: ast.AST) -> None:
        if not is_money_name(name):
            return
        tname = terminal_name(type_)
        if tname in FLOAT_TYPES:
            self.add("F108", node)
        elif tname in INT32_TYPES:
            self.add("F109", node)


def apply_ignores(findings: list[Finding], lines: list[str], path: str) -> list[Finding]:
    ignores: dict[int, tuple[set[str], str]] = {}
    extra: list[Finding] = []
    for i, text in enumerate(lines, start=1):
        m = IGNORE_RE.search(text)
        if m:
            reason = m.group(2).strip()
            ignores[i] = ({c.strip() for c in m.group(1).split(",")}, reason)
            if not reason:
                level, what, fix = RULES["F190"]
                extra.append(Finding(path, i, m.start() + 1, "F190", level, what, fix))
    for f in findings:
        for at in (f.line, f.line - 1):
            codes, reason = ignores.get(at, (set(), ""))
            if f.code in codes:
                f.level = IGNORED
                f.message = f"{f.message} (ignored: {reason or 'no reason given'})"
                break
    return findings + extra


def check_source(src: str, path: str) -> list[Finding]:
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        level, what, fix = RULES["F100"]
        return [
            Finding(
                path, e.lineno or 1, (e.offset or 0) or 1, "F100", level, f"{what}: {e.msg}", fix
            )
        ]
    checker = Checker(path)
    checker.collect_float_names(tree)
    checker.visit(tree)
    seen: set[tuple[str, int]] = set()
    unique = []
    for f in sorted(checker.findings, key=lambda f: (f.line, f.col, f.code)):
        if (f.code, f.line) not in seen:
            seen.add((f.code, f.line))
            unique.append(f)
    return apply_ignores(unique, src.splitlines(), path)


def check_file(path: Path, rel: str) -> list[Finding]:
    try:
        src = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        level, _, fix = RULES["F100"]
        return [Finding(rel, 1, 1, "F100", level, f"cannot read the file: {e}", fix)]
    return check_source(src, rel)


# --- files -------------------------------------------------------------------------------------


class GitError(RuntimeError):
    pass


def _git(root: Path, *args: str) -> str:
    try:
        return subprocess.run(
            ["git", *args], cwd=root, check=True, capture_output=True, text=True,
            encoding="utf-8",
        ).stdout  # fmt: skip
    except FileNotFoundError as e:
        raise GitError("git is not installed") from e
    except subprocess.CalledProcessError as e:
        raise GitError(e.stderr.strip() or f"git {' '.join(args)} failed") from e


def repo_root(start: Path) -> Path:
    return Path(_git(start, "rev-parse", "--show-toplevel").strip())


def in_scope(rel: str) -> bool:
    return rel.endswith(".py") and rel.startswith(SCOPE)


def collect_all(root: Path) -> list[str]:
    files = []
    for top in SCOPE:
        for p in sorted((root / top).rglob("*.py")):
            rel = p.relative_to(root).as_posix()
            if "__pycache__" not in rel:
                files.append(rel)
    return files


def changed_files(root: Path, base: str | None = None) -> list[str]:
    """Existing .py files in scope that git sees as changed (and, with base, changed on the
    branch since base, tried as given then as origin/<base>)."""
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    paths = {e[3:] for e in out.split("\0") if len(e) > 3}
    if base:
        for ref in (base, f"origin/{base}"):
            try:
                diff = _git(root, "diff", "--name-only", "-z", "--no-renames", f"{ref}...HEAD")
                break
            except GitError:
                continue
        else:
            raise GitError(f"base ref {base!r} not found (nor origin/{base})")
        paths |= {p for p in diff.split("\0") if p}
    return sorted(p for p in paths if in_scope(p) and (root / p).is_file())


# --- CLI ---------------------------------------------------------------------------------------


def print_rules() -> None:
    for code, (level, what, fix) in RULES.items():
        print(f"{code} {level:<8} {what}\n              fix: {fix}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="files to check (default: the changed ones)")
    ap.add_argument("--base", help="also check files changed on this branch since REF")
    ap.add_argument(
        "--all", action="store_true", help="check every file in app/, scripts/, migrations/"
    )
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    ap.add_argument("--list-rules", action="store_true", help="print every rule and exit")
    args = ap.parse_args(argv)

    if args.list_rules:
        print_rules()
        return 0
    try:
        root = repo_root(Path.cwd())
    except GitError:
        if not args.files and not args.all:
            print("check_money: not in a git repository; pass files or --all", file=sys.stderr)
            return 2
        root = Path.cwd()
    if args.files:
        targets = []
        for f in args.files:
            p = Path(f) if Path(f).is_absolute() else Path.cwd() / f
            if not p.is_file():
                print(f"check_money: no such file: {f}", file=sys.stderr)
                return 2
            p = p.resolve()
            try:
                rel = p.relative_to(root.resolve()).as_posix()
            except ValueError:
                rel = p.as_posix()
            targets.append((p, rel))
    else:
        try:
            rels = collect_all(root) if args.all else changed_files(root, args.base)
        except GitError as e:
            print(f"check_money: {e}; checking everything", file=sys.stderr)
            rels = collect_all(root)
        targets = [(root / r, r) for r in rels]

    findings = [f for p, rel in targets for f in check_file(p, rel)]
    errors = sum(f.level == ERROR for f in findings)
    warnings = sum(f.level == WARNING for f in findings)
    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        for f in findings:
            print(f"{f.path}:{f.line}:{f.col}: {f.code} {f.level}: {f.message}")
            if f.level != IGNORED:
                print(f"    fix: {f.fix}")
        if not targets:
            print(
                "check_money: no changed Python files in app/, scripts/, migrations/",
                file=sys.stderr,
            )
        else:
            print(
                f"check_money: {len(targets)} file(s), {errors} error(s), {warnings} warning(s)",
                file=sys.stderr,
            )
    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
