#!/usr/bin/env python3
"""Check DeskAPI Alembic migrations for steps that lock or rewrite big tables, break a re-run
or can't be undone. Reads the files only: no database, no app imports, stdlib only.

Usage (from anywhere inside the repo):

    python3 .claude/skills/deskapi-migrations/scripts/check_migration.py            # changed
    python3 .claude/skills/deskapi-migrations/scripts/check_migration.py --base main
    python3 .claude/skills/deskapi-migrations/scripts/check_migration.py --all
    python3 .claude/skills/deskapi-migrations/scripts/check_migration.py path/to/0007_x.py
    python3 .claude/skills/deskapi-migrations/scripts/check_migration.py --list-rules

Without paths it checks the migrations git sees as changed (uncommitted, plus the branch's
commits with --base). Exit code: 0 no errors (warnings allowed), 1 errors (or warnings with
--strict), 2 usage error.

What it looks at: Alembic `op.*` calls and SQL passed to any `.execute()` (string literals,
f-strings, `sa.text(...)` and module-level constants), in `upgrade()` / `downgrade()` and
the module's helper functions they call. "Big" means every table except SMALL_TABLES; an
unknown table name (e.g. an f-string placeholder) counts as big. A table created in the same
migration is new and empty, so locks on it don't matter.

To accept a finding, put a comment with a reason on the line of the call or the line above:
    # migration-check: ignore M141 -- reservations is truncated by the deploy script first
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

VERSIONS = "migrations/versions"
# Tables that stay small (staff, tokens, catalogue, promo codes). Everything else grows with
# orders: orders, order_items, payments, refunds, refund_items, reservations, email_outbox and
# audit_log (the biggest). Override with --small.
SMALL_TABLES = frozenset({"users", "api_tokens", "products", "promo_codes"})
VOLATILE = (
    "clock_timestamp",
    "random(",
    "gen_random_uuid",
    "uuid_generate_v",
    "nextval",
    "timeofday",
    "statement_timestamp",
)

ERROR, WARNING, IGNORED = "error", "warning", "ignored"

# code -> (level, what is wrong, how to fix it)
RULES: dict[str, tuple[str, str, str]] = {
    "M100": (ERROR, "the file does not parse", "Fix the syntax error."),
    "M101": (
        ERROR,
        "revision or down_revision is missing",
        'Set revision = "000N" and down_revision = the current head (`alembic heads`).',
    ),
    "M102": (
        ERROR,
        "the revision chain is broken",
        "down_revision must be the current head; two migrations with the same down_revision "
        "give Alembic two heads.",
    ),
    "M110": (
        ERROR,
        "no downgrade, or a downgrade that silently does nothing",
        "Write the reverse steps, or raise an error that says why it can't be undone.",
    ),
    "M120": (
        ERROR,
        "index built without CONCURRENTLY on a big table (blocks writes for the whole build)",
        "Use postgresql_concurrently=True (CREATE INDEX CONCURRENTLY) inside "
        "`with op.get_context().autocommit_block():`. See reference/large-tables.md#indexes.",
    ),
    "M121": (
        ERROR,
        "CONCURRENTLY inside a transaction (PostgreSQL refuses it)",
        "Put the step inside `with op.get_context().autocommit_block():`.",
    ),
    "M122": (
        WARNING,
        "a CONCURRENTLY build that a re-run can't repair",
        "A failed build leaves an INVALID index that IF NOT EXISTS then skips: add "
        "if_not_exists=True, drop an INVALID index first and check pg_index.indisvalid after "
        "the build (as 0006 does).",
    ),
    "M123": (
        WARNING,
        "DROP INDEX without CONCURRENTLY takes an ACCESS EXCLUSIVE lock",
        "Use postgresql_concurrently=True / DROP INDEX CONCURRENTLY in an autocommit_block.",
    ),
    "M130": (
        ERROR,
        "NOT NULL column added without a default (fails on a table with rows)",
        'Give it a constant server_default (sa.text("0")), or add it nullable, backfill, then '
        "enforce NOT NULL. See reference/large-tables.md#new-column.",
    ),
    "M131": (
        ERROR,
        "column added with a volatile default, identity or serial (rewrites the table)",
        "Add it without a default (or with a constant one), backfill in batches, then set the "
        "default for new rows.",
    ),
    "M140": (
        ERROR,
        "column type change on a big table (rewrites it under an ACCESS EXCLUSIVE lock)",
        "Add a new column, backfill in batches, switch the code, drop the old column later. "
        "See reference/large-tables.md#type-change.",
    ),
    "M141": (
        ERROR,
        "SET NOT NULL on a big table (full scan under an ACCESS EXCLUSIVE lock)",
        "ADD CONSTRAINT ... CHECK (col IS NOT NULL) NOT VALID, VALIDATE it, then SET NOT NULL "
        "(PostgreSQL 12+ then skips the scan) and drop the CHECK. "
        "See reference/large-tables.md#not-null.",
    ),
    "M142": (
        WARNING,
        "rename of a column or table: code that is still running uses the old name",
        "Expand/contract: add the new one, write both, switch reads, drop the old one later.",
    ),
    "M150": (
        ERROR,
        "CHECK constraint validated at once on a big table (scan under an ACCESS EXCLUSIVE lock)",
        "ADD CONSTRAINT ... CHECK (...) NOT VALID, then VALIDATE CONSTRAINT in an autocommit "
        "step (as 0004 does). See reference/large-tables.md#constraints.",
    ),
    "M151": (
        ERROR,
        "FOREIGN KEY validated at once on a big table (scan while both tables are locked)",
        "ADD CONSTRAINT ... FOREIGN KEY ... NOT VALID, then VALIDATE CONSTRAINT.",
    ),
    "M152": (
        ERROR,
        "UNIQUE / PRIMARY KEY constraint built under lock on a big table",
        "CREATE UNIQUE INDEX CONCURRENTLY, then ALTER TABLE ... ADD CONSTRAINT ... UNIQUE "
        "USING INDEX.",
    ),
    "M160": (
        WARNING,
        "column or table dropped in upgrade",
        "Expand/contract: the running code must stop using it first (one release earlier). "
        "Say so in the docstring.",
    ),
    "M170": (
        ERROR,
        "UPDATE / DELETE of a big table in one statement (one long transaction, rows locked)",
        "Backfill in batches by id range, each batch committed on its own in an "
        "autocommit_block (as 0004 does). See reference/data-migrations.md.",
    ),
    "M171": (
        WARNING,
        "batched backfill that still runs in one transaction",
        "Run the batch loop inside `with op.get_context().autocommit_block():` so each batch "
        "commits.",
    ),
    "M172": (
        WARNING,
        "SQL that can't be read statically, so it was not checked",
        "Write the statement as a literal, an f-string or a module constant (sa.text(...)), or "
        "review it by hand against reference/large-tables.md and add an ignore comment.",
    ),
    "M181": (
        ERROR,
        "VACUUM FULL / CLUSTER / LOCK TABLE / TRUNCATE / REINDEX without CONCURRENTLY",
        "These hold an exclusive lock for the whole run; keep them out of migrations "
        "(REINDEX ... CONCURRENTLY is fine).",
    ),
    "M190": (
        WARNING,
        "migration imports application code",
        "Models change, a migration must not: use op, sa.table()/sa.column() or SQL instead.",
    ),
    "M191": (
        WARNING,
        "DDL on a big table without lock_timeout",
        "A waiting ALTER queues every query on the table behind it. Start the upgrade with "
        "op.execute(\"SET LOCAL lock_timeout = '5s'\") and repeat it after every "
        "autocommit_block that DDL follows (the block commits, SET LOCAL ends with it; inside "
        "the block use plain SET). See reference/large-tables.md#lock-timeout.",
    ),
    "M192": (
        WARNING,
        "non-idempotent step in a migration that commits part-way",
        "autocommit_block commits the steps before it; a retry after a later failure repeats "
        "this one. Make it idempotent (IF NOT EXISTS, if_not_exists=True, a pg_constraint "
        "check in a DO block).",
    ),
    "M199": (
        WARNING,
        "ignore comment without a reason",
        "Write why: `# migration-check: ignore M141 -- reservations is empty in every env`.",
    ),
}

IGNORE_RE = re.compile(
    r"#\s*migration-check:\s*ignore\s+(M\d{3}(?:\s*,\s*M\d{3})*)\s*(?:--|:|-)?\s*(.*)$"
)
NAME = r"([\w\"{}.$\[\]']+)"
SQL_CREATE_INDEX = re.compile(
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\s+(CONCURRENTLY\s+)?(IF\s+NOT\s+EXISTS\s+)?"
    r"(?:[\w\"{}.]+\s+)?ON\s+(?:ONLY\s+)?" + NAME,
    re.I,
)
SQL_DROP_INDEX = re.compile(r"\bDROP\s+INDEX\s+(CONCURRENTLY\b)?", re.I)
SQL_ALTER_TABLE = re.compile(
    r"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?" + NAME + r"\s+([^;]*)", re.I
)
SQL_UPDATE = re.compile(
    r"(?<!FOR )(?<!KEY )(?<!ON )(?<!DO )(?<!OR )(?<!BEFORE )(?<!AFTER )\bUPDATE\s+(?:ONLY\s+)?"
    + NAME,
    re.I,
)
SQL_DELETE = re.compile(r"\bDELETE\s+FROM\s+(?:ONLY\s+)?" + NAME, re.I)
SQL_CREATE_TABLE = re.compile(
    r"\bCREATE\s+(?:UNLOGGED\s+)?TABLE\s+(IF\s+NOT\s+EXISTS\s+)?" + NAME, re.I
)
SQL_DROP_TABLE = re.compile(r"\bDROP\s+TABLE\b", re.I)
SQL_HEAVY = re.compile(
    r"\b(VACUUM\s+FULL|VACUUM\s*\(\s*FULL|CLUSTER\s+\w|LOCK\s+TABLE|TRUNCATE)\b"
    r"|\bREINDEX\s+(?:\([^)]*\)\s*)?(?:TABLE|INDEX|SCHEMA|DATABASE|SYSTEM)\s+(?!CONCURRENTLY\b)",
    re.I,
)
SQL_ADD_COLUMN = re.compile(
    r"\bADD\s+(?!CONSTRAINT\b|CHECK\b|UNIQUE\b|PRIMARY\b|FOREIGN\b|EXCLUDE\b)", re.I
)


@dataclass
class Finding:
    path: str
    line: int
    level: str
    code: str
    message: str
    hint: str = ""

    def text(self) -> str:
        out = f"{self.path}:{self.line}: {self.level} {self.code} {self.message}"
        return out + (f"\n    fix: {self.hint}" if self.hint and self.level != IGNORED else "")


@dataclass
class Context:
    """Where a call sits: which phase, inside an autocommit_block, inside a loop, which
    `with op.batch_alter_table(T) as X` aliases are open, and the string constants in scope."""

    phase: str  # "upgrade" | "downgrade"
    autocommit: bool
    loop: bool
    batch: dict[str, str] = field(default_factory=dict)
    consts: dict[str, str] = field(default_factory=dict)


@dataclass
class State:
    path: str
    text: str
    small: frozenset[str]
    env_lock_timeout: bool
    findings: list[Finding] = field(default_factory=list)
    new_tables: set[str] = field(default_factory=set)
    locking_ddl: list[int] = field(default_factory=list)  # lines of DDL on big tables
    non_idempotent: list[tuple[int, str]] = field(default_factory=list)
    uses_autocommit: bool = False
    checks_indisvalid: bool = False  # executed SQL reads pg_index.indisvalid
    # NOT NULL safe pattern, in execution order: (table, constraint) -> column of a
    # CHECK (column IS NOT NULL) NOT VALID; (table, column) once that CHECK is validated
    nn_pending: dict[tuple[str, str], str] = field(default_factory=dict)
    not_null_ok: set[tuple[str, str]] = field(default_factory=set)

    def add(self, line: int, code: str, detail: str = "") -> None:
        level, what, hint = RULES[code]
        msg = f"{what}: {detail}" if detail else what
        self.findings.append(Finding(self.path, line, level, code, msg, hint))

    def big(self, table: str | None) -> bool:
        t = norm_table(table)
        if t in self.new_tables:
            return False
        if not t or "{" in t:
            return True  # unknown: fail safe
        return t not in self.small


def norm_table(name: str | None) -> str:
    if not name:
        return ""
    name = name.strip().strip('"').strip("'")
    if "{" not in name:
        name = name.split(".")[-1].strip('"')
    return name.lower()


# --- resolving strings ------------------------------------------------------------------------


def sql_of(node: ast.AST | None, consts: dict[str, str]) -> str | None:
    """The SQL text of an expression, as far as it can be known statically. Unknown parts of
    an f-string become `{expr}` placeholders."""
    if node is None:
        return None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        parts = []
        for v in node.values:
            if isinstance(v, ast.Constant):
                parts.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                inner = v.value
                known = consts.get(inner.id) if isinstance(inner, ast.Name) else None
                parts.append(known if known is not None else "{" + ast.unparse(inner) + "}")
        return "".join(parts)
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = sql_of(node.left, consts), sql_of(node.right, consts)
        return left + right if left is not None and right is not None else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):  # "... %s" % x
        left = sql_of(node.left, consts)
        if left is None:
            return None
        elts = node.right.elts if isinstance(node.right, ast.Tuple) else [node.right]
        values = [sql_of(e, consts) for e in elts]
        if all(v is not None for v in values):
            try:
                return left % tuple(values)
            except (TypeError, ValueError, KeyError):
                pass
        return re.sub(r"%(?:\([^)]*\))?[sdr]", UNKNOWN, left)
    if isinstance(node, ast.Call):
        name, f = call_name(node), node.func
        if name in ("text", "literal_column", "dedent") and node.args:
            return sql_of(node.args[0], consts)
        if isinstance(f, ast.Attribute) and name in SQL_PASSTHROUGH:
            return sql_of(f.value, consts)
        if isinstance(f, ast.Attribute) and name == "format":
            base = sql_of(f.value, consts)
            if base is None:
                return None
            values = [sql_of(a, consts) for a in node.args]
            named = {k.arg: sql_of(k.value, consts) for k in node.keywords}
            if None not in named and all(v is not None for v in [*values, *named.values()]):
                try:
                    return base.format(*values, **named)
                except (IndexError, KeyError, ValueError):
                    pass
            return re.sub(r"\{[^{}]*\}", UNKNOWN, base)
    return None


# `.execute(x)` arguments that carry no table-locking SQL
SAFE_EXECUTABLES = {"CreateSequence", "DropSequence", "CreateSchema", "DropSchema", "select"}
SQL_PASSTHROUGH = {"bindparams", "execution_options", "columns", "strip"}
UNKNOWN = "{?}"  # placeholder for a part of the SQL that can't be resolved: counts as big


def core_dml(node: ast.AST, tables: dict[str, str]) -> tuple[str, str, bool] | None:
    """`sa.update(t)...` / `t.delete()...` passed to execute: (UPDATE|DELETE, table, has where)."""
    calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
    kind = next((call_name(c).upper() for c in calls if call_name(c) in ("update", "delete")), "")
    if not kind:
        return None
    table = UNKNOWN
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and call_name(n) == "table" and n.args:
            table = sql_of(n.args[0], {}) or UNKNOWN
            break
        if isinstance(n, ast.Name) and n.id in tables:
            table = tables[n.id]
            break
    return kind, table, any(call_name(c) == "where" for c in calls)


def scope_consts(func: ast.AST, consts: dict[str, str]) -> dict[str, str]:
    """Module constants plus the string variables of `func`. The analysis does not follow the
    order of statements, so a variable bound more than once to different values (or to
    something unknown, a loop variable, `+=`) counts as unknown."""
    out = dict(consts)
    seen: dict[str, set[str | None]] = defaultdict(set)
    params = getattr(func, "args", None)  # its own parameters shadow module constants
    for a in ast.walk(params) if isinstance(params, ast.arguments) else ():
        if isinstance(a, ast.arg):
            seen[a.arg].add(None)
    for n in ast.walk(func):
        if isinstance(n, ast.Assign):
            targets, value = n.targets, n.value
        elif isinstance(n, ast.AnnAssign) and n.value:
            targets, value = [n.target], n.value
        elif isinstance(n, ast.AugAssign | ast.For | ast.AsyncFor | ast.comprehension):
            targets, value = [n.target], None
        elif isinstance(n, ast.withitem) and n.optional_vars is not None:
            targets, value = [n.optional_vars], None
        else:
            continue
        for t in targets:
            for name in (e for e in ast.walk(t) if isinstance(e, ast.Name)):
                single = isinstance(t, ast.Name) and value is not None
                seen[name.id].add(sql_of(value, out) if single else None)
    for name, values in seen.items():
        if len(values) == 1 and None not in values:
            out[name] = values.pop()
        else:
            out.pop(name, None)
    return out


def table_vars(tree: ast.AST) -> dict[str, str]:
    """`orders = sa.table("orders", ...)` -> {"orders": "orders"} (anywhere in the file)."""
    out = {}
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Assign)
            and len(n.targets) == 1
            and isinstance(n.targets[0], ast.Name)
            and isinstance(n.value, ast.Call)
            and call_name(n.value) == "table"
            and n.value.args
        ):
            out[n.targets[0].id] = sql_of(n.value.args[0], {}) or UNKNOWN
    return out


def call_name(call: ast.Call) -> str:
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def is_op_call(call: ast.Call) -> bool:
    f = call.func
    return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "op"


def kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def kw_true(call: ast.Call, name: str) -> bool:
    v = kw(call, name)
    return isinstance(v, ast.Constant) and v.value is True


def arg(call: ast.Call, i: int, name: str, consts: dict[str, str]) -> str | None:
    node = call.args[i] if len(call.args) > i else kw(call, name)
    return sql_of(node, consts)


def strip_sql_comments(sql: str) -> str:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return re.sub(r"\s+", " ", sql)


# --- the checks -------------------------------------------------------------------------------


def check_sql(st: State, sql: str, ctx: Context, line: int, label: str) -> None:
    sql = strip_sql_comments(sql)
    up = ctx.phase == "upgrade"
    where = f" ({label})" if label else ""
    idempotent_guard = "pg_constraint" in sql or re.search(r"IF\s+NOT\s+EXISTS", sql, re.I)

    if SQL_HEAVY.search(sql):
        st.add(line, "M181", f"{SQL_HEAVY.search(sql).group(0).strip()}{where}")

    for m in SQL_CREATE_INDEX.finditer(sql):
        conc, ine, table = bool(m.group(1)), bool(m.group(2)), m.group(3)
        if conc and not ctx.autocommit:
            st.add(line, "M121", f"CREATE INDEX CONCURRENTLY on {norm_table(table)}{where}")
        if not up:
            continue
        if not conc and st.big(table):
            st.add(line, "M120", f"CREATE INDEX on {norm_table(table)}{where}")
        if conc and ctx.autocommit and not (ine and st.checks_indisvalid):
            st.add(line, "M122", f"index on {norm_table(table)}{where}")
        if not ine:
            st.non_idempotent.append((line, f"CREATE INDEX on {norm_table(table)}"))

    for m in SQL_DROP_INDEX.finditer(sql):
        if m.group(1) and not ctx.autocommit:
            st.add(line, "M121", f"DROP INDEX CONCURRENTLY{where}")
        elif not m.group(1) and up:
            st.add(line, "M123", f"DROP INDEX{where}")
            st.locking_ddl.append(line)  # the index's table is unknown: fail safe

    for m in SQL_ALTER_TABLE.finditer(sql):
        table, actions = m.group(1), split_actions(m.group(2))
        t, big = norm_table(table), st.big(table)
        # a FOREIGN KEY also locks the table it references (SHARE ROW EXCLUSIVE)
        refs = re.findall(r"\bREFERENCES\s+" + NAME, m.group(2), re.I)
        locks = big and not all(re.fullmatch(SQL_VALIDATE, a, re.I) for a in actions)
        if up and (locks or any(st.big(r) for r in refs)):
            st.locking_ddl.append(line)
        for action in actions:
            check_alter_action(st, t, big, action, ctx, line, where, idempotent_guard)

    if up:
        for rx in (SQL_UPDATE, SQL_DELETE):
            for m in rx.finditer(sql):
                table = m.group(1)
                if not st.big(table):
                    continue
                stmt = "UPDATE" if rx is SQL_UPDATE else "DELETE"
                if not ctx.loop:
                    st.add(line, "M170", f"{stmt} {norm_table(table)}{where}")
                elif not ctx.autocommit:
                    st.add(line, "M171", f"{stmt} {norm_table(table)}{where}")
        if SQL_DROP_TABLE.search(sql):
            st.add(line, "M160", f"DROP TABLE{where}")
        for m in SQL_CREATE_TABLE.finditer(sql):
            if not m.group(1):
                st.non_idempotent.append((line, f"CREATE TABLE {norm_table(m.group(2))}"))
            # a FOREIGN KEY to a big table locks it (SHARE ROW EXCLUSIVE)
            if any(st.big(r) for r in re.findall(r"\bREFERENCES\s+" + NAME, sql, re.I)):
                st.locking_ddl.append(line)


SQL_VALIDATE = r"\s*VALIDATE\s+CONSTRAINT\s+\S+\s*"
SQL_NOT_NULL_CHECK = re.compile(r"\bCHECK\s*\(\s*\"?(\w+)\"?\s+IS\s+NOT\s+NULL\s*\)", re.I)
SQL_ADD_NN_CHECK = re.compile(
    r"ADD\s+CONSTRAINT\s+\"?(\w+)\"?\s+CHECK\s*\(\s*\"?(\w+)\"?\s+IS\s+NOT\s+NULL\s*\)", re.I
)
LT_EVENT = re.compile(
    r"\bSET\s+(?P<scope>LOCAL\s+|SESSION\s+)?lock_timeout\s*(?:=|\bTO\b)\s*"
    r"(?P<value>''[^']*''|'[^']*'|[^\s;,)]+)"  # ''5s'': quoted inside a quoted DO/EXECUTE
    r"|\bset_config\s*\(\s*'lock_timeout'\s*,\s*(?P<cvalue>'[^']*'|[^,]+?)\s*,\s*"
    r"(?P<clocal>true|false)\s*\)"
    r"|\bRESET\s+(?:lock_timeout|ALL)\b",
    re.I,
)


def lock_timeout_events(sql: str) -> list[tuple[str, bool]]:
    """[(scope, timeout on?)] in order: scope "local" (SET LOCAL, set_config(..., true)) or
    "session" (SET, SET SESSION, set_config(..., false), RESET). `0` / DEFAULT / RESET turn
    the timeout off (0 is PostgreSQL's default: wait forever)."""
    out = []
    for m in LT_EVENT.finditer(sql):
        if m.group("value") is not None:
            scope = "local" if (m.group("scope") or "").strip().upper() == "LOCAL" else "session"
            value = m.group("value")
        elif m.group("cvalue") is not None:
            scope = "local" if m.group("clocal").lower() == "true" else "session"
            value = m.group("cvalue")
        else:
            out.append(("session", False))
            continue
        v = value.strip().strip("'").strip().lower()
        zero = re.fullmatch(r"0+(\.0*)?\s*(us|ms|s|min|h|d)?", v)
        out.append((scope, v not in ("", "default") and zero is None))
    return out


def note_not_null_check(st: State, t: str, name: str, col: str, not_valid: bool) -> None:
    if not_valid:
        st.nn_pending[(t, name.lower())] = col.lower()
    else:
        st.not_null_ok.add((t, col.lower()))


def split_actions(body: str) -> list[str]:
    """`ADD COLUMN a int, ADD CONSTRAINT c CHECK (a IN (1, 2))` -> the two actions."""
    parts, depth, cur, quote = [], 0, [], ""
    for ch in body:
        if quote:
            quote = "" if ch == quote else quote
        elif ch in "'\"":
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def check_alter_action(st, t, big, action, ctx, line, where, idempotent_guard) -> None:
    """One action of an ALTER TABLE on table `t`."""
    up = ctx.phase == "upgrade"
    add_col = SQL_ADD_COLUMN.match(action)
    if add_col:
        col = action[add_col.end() :]
        if (
            re.search(r"(?<!IS )\bNOT\s+NULL\b", col, re.I)
            and not re.search(r"\bDEFAULT\b", col, re.I)
            and t not in st.new_tables
        ):
            st.add(line, "M130", f"ALTER TABLE {t} ADD ...{where}")
        vol = re.search(r"\bDEFAULT\b(.*)", col, re.I)
        if (
            big
            and up
            and (
                (vol and any(v in vol.group(1).lower() for v in VOLATILE))
                or re.search(r"\b(SMALL|BIG)?SERIAL\b|\bGENERATED\b", col, re.I)
            )
        ):
            st.add(line, "M131", f"ALTER TABLE {t} ADD ...{where}")
        if not re.search(r"\bIF\s+NOT\s+EXISTS\b", col, re.I):
            st.non_idempotent.append((line, f"ADD COLUMN on {t}"))
    if not up:
        return
    not_valid = re.search(r"\bNOT\s+VALID\b", action, re.I)
    # the NOT NULL safe pattern, followed in the order the actions run
    ck = SQL_ADD_NN_CHECK.match(action)
    if ck:
        note_not_null_check(st, t, ck.group(1), ck.group(2), bool(not_valid))
    v = re.fullmatch(r"VALIDATE\s+CONSTRAINT\s+\"?(\w+)\"?", action, re.I)
    if v and (t, v.group(1).lower()) in st.nn_pending:
        st.not_null_ok.add((t, st.nn_pending[(t, v.group(1).lower())]))
    if re.search(r"\bRENAME\b(?!\s+CONSTRAINT\b)", action, re.I):
        st.add(line, "M142", f"ALTER TABLE {t} RENAME{where}")
    if re.match(r"DROP\s+(COLUMN\b|(?!CONSTRAINT\b|DEFAULT\b|NOT\b|IDENTITY\b)\w)", action, re.I):
        st.add(line, "M160", f"ALTER TABLE {t} DROP COLUMN{where}")
    if not big:
        return
    # "ALTER COLUMN type SET DEFAULT": `type` is the column's name here, not the keyword
    alter = re.sub(r"^ALTER\s+COLUMN\s+", "ALTER ", action, flags=re.I)
    if re.match(r"ALTER\s+\"?\w+\"?\s+(?:SET\s+DATA\s+)?TYPE\b", alter, re.I):
        st.add(line, "M140", f"ALTER TABLE {t}{where}")
    nn = re.match(r"ALTER\s+\"?(\w+)\"?\s+SET\s+NOT\s+NULL\b", alter, re.I)
    if nn and (t, nn.group(1).lower()) not in st.not_null_ok:
        st.add(line, "M141", f"ALTER TABLE {t}{where}")
    if re.search(r"\bCHECK\s*\(", action, re.I) and not not_valid:
        st.add(line, "M150", f"ALTER TABLE {t}{where}")
    # a new column without a default is all NULL: PostgreSQL skips validating its FK
    null_new_col = add_col and not re.search(r"\bDEFAULT\b", action, re.I)
    fk = re.search(r"\b(FOREIGN\s+KEY|REFERENCES)\b", action, re.I)
    if fk and not not_valid and not null_new_col:
        st.add(line, "M151", f"ALTER TABLE {t}{where}")
    if re.search(r"\b(UNIQUE|PRIMARY\s+KEY|EXCLUDE)\b", action, re.I) and not re.search(
        r"\bUNIQUE\s+USING\s+INDEX\b", action, re.I
    ):
        st.add(line, "M152", f"ALTER TABLE {t}{where}")
    if re.match(r"ADD\s+CONSTRAINT\b", action, re.I) and not idempotent_guard:
        st.non_idempotent.append((line, f"ADD CONSTRAINT on {t}"))


def fk_targets(node: ast.AST, consts: dict[str, str]) -> list[str]:
    """Tables referenced by `sa.ForeignKey("orders.id")` inside `node`."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Call) and call_name(n) == "ForeignKey" and n.args:
            ref = sql_of(n.args[0], consts)
            out.append(ref.rsplit(".", 1)[0] if ref else UNKNOWN)
    return out


def check_op(
    st: State, call: ast.Call, ctx: Context, consts: dict[str, str], batch: str | None = None
) -> None:
    """An `op.<name>(...)` call, or `<alias>.<name>(...)` of `op.batch_alter_table(batch)`
    (batch operations take no table argument)."""
    name, line, up = call_name(call), call.lineno, ctx.phase == "upgrade"

    def table_arg(i: int, kwname: str) -> str | None:
        return batch if batch is not None else arg(call, i, kwname, consts)

    if name == "batch_alter_table":
        table = arg(call, 0, "table_name", consts)
        recreate = sql_of(kw(call, "recreate"), consts)
        if up and recreate == "always" and st.big(table):
            st.add(line, "M140", f"batch_alter_table(recreate='always') copies {norm_table(table)}")
    elif name == "create_index":
        table = table_arg(1, "table_name")
        conc = kw_true(call, "postgresql_concurrently")
        if conc and not ctx.autocommit:
            st.add(line, "M121", f"create_index on {norm_table(table)}")
        if up and not conc and st.big(table):
            st.add(line, "M120", f"create_index on {norm_table(table)}")
        ine = kw_true(call, "if_not_exists")
        if up and conc and ctx.autocommit and not (ine and st.checks_indisvalid):
            st.add(line, "M122", f"create_index on {norm_table(table)}")
        if up and not ine:
            st.non_idempotent.append((line, f"create_index on {norm_table(table)}"))
    elif name == "drop_index":
        table = table_arg(1, "table_name")
        conc = kw_true(call, "postgresql_concurrently")
        if conc and not ctx.autocommit:
            st.add(line, "M121", f"drop_index on {norm_table(table)}")
        elif up and not conc and st.big(table):
            st.add(line, "M123", f"drop_index on {norm_table(table)}")
            st.locking_ddl.append(line)
    elif name == "add_column":
        table = table_arg(0, "table_name")
        i = 0 if batch is not None else 1
        col = call.args[i] if len(call.args) > i else kw(call, "column")
        if not isinstance(col, ast.Call):
            return
        nullable = kw(col, "nullable")
        not_null = (isinstance(nullable, ast.Constant) and nullable.value is False) or (
            nullable is None and kw_true(col, "primary_key")
        )
        default = kw(col, "server_default")
        if not_null and default is None and norm_table(table) not in st.new_tables:
            st.add(line, "M130", f"add_column on {norm_table(table)}")
        fks = fk_targets(col, consts)
        if up and any(st.big(r) for r in fks):
            st.locking_ddl.append(line)  # SHARE ROW EXCLUSIVE on the referenced table
        if up and st.big(table):
            st.locking_ddl.append(line)
            src = ast.unparse(col).lower()
            dflt = "" if default is None else f"{sql_of(default, consts)} {ast.unparse(default)}"
            vol = any(v in dflt.lower() for v in VOLATILE)
            if vol or "identity(" in src or "computed(" in src:
                st.add(line, "M131", f"add_column on {norm_table(table)}")
            # without a default the new column is all NULL and PostgreSQL skips the check;
            # with one, the FK is validated in the same ALTER (it can't be NOT VALID)
            if fks and default is not None:
                st.add(line, "M151", f"add_column with ForeignKey on {norm_table(table)}")
        if up and not kw_true(call, "if_not_exists"):
            st.non_idempotent.append((line, f"add_column on {norm_table(table)}"))
    elif not up:
        return
    elif name == "alter_column":
        table = table_arg(0, "table_name")
        i = 0 if batch is not None else 1
        column = sql_of(call.args[i] if len(call.args) > i else kw(call, "column_name"), consts)
        if kw(call, "new_column_name") is not None:
            st.add(line, "M142", f"alter_column on {norm_table(table)}")
        if st.big(table):
            st.locking_ddl.append(line)
            if kw(call, "type_") is not None:
                st.add(line, "M140", f"alter_column on {norm_table(table)}")
            nullable = kw(call, "nullable")
            if (
                isinstance(nullable, ast.Constant)
                and nullable.value is False
                and (norm_table(table), (column or "").lower()) not in st.not_null_ok
            ):
                st.add(line, "M141", f"alter_column on {norm_table(table)}")
    elif name in ("create_check_constraint", "create_foreign_key", "create_unique_constraint",
                  "create_primary_key"):  # fmt: skip
        table = table_arg(1, "table_name" if name != "create_foreign_key" else "source_table")
        if name == "create_check_constraint":
            cond = arg(call, 2 if batch is None else 1, "condition", consts) or ""
            nn = SQL_NOT_NULL_CHECK.search(f"CHECK ({cond})")
            node = call.args[0] if call.args else kw(call, "constraint_name")
            t = norm_table(table)
            if isinstance(node, ast.Call) and call_name(node) == "f" and node.args:
                names = [sql_of(node.args[0], consts)]  # op.f("..."): the name as given
            else:
                # the naming convention (app/models/base.py) makes "x" ck_<table>_x; the
                # VALIDATE in raw SQL uses that full name
                short = sql_of(node, consts)
                names = [short, f"ck_{t}_{short}"] if short else []
            not_valid = kw_true(call, "postgresql_not_valid")
            for cname in filter(None, names):
                if nn:
                    note_not_null_check(st, t, cname, nn.group(1), not_valid)
        if st.big(table):
            st.locking_ddl.append(line)
            code = {"create_check_constraint": "M150", "create_foreign_key": "M151"}.get(
                name, "M152"
            )
            if code == "M152" or not kw_true(call, "postgresql_not_valid"):
                st.add(line, code, f"{name} on {norm_table(table)}")
        st.non_idempotent.append((line, f"{name} on {norm_table(table)}"))
    elif name in ("drop_column", "drop_table"):
        table = table_arg(0, "table_name")
        st.add(line, "M160", f"{name} {norm_table(table)}")
        if name == "drop_column" and st.big(table):
            st.locking_ddl.append(line)
    elif name == "drop_constraint":
        if st.big(table_arg(1, "table_name")):
            st.locking_ddl.append(line)
    elif name == "rename_table":
        st.add(line, "M142", f"rename_table {norm_table(arg(call, 0, 'old_table_name', consts))}")
    elif name == "create_table":
        if not kw_true(call, "if_not_exists"):
            st.non_idempotent.append(
                (line, f"create_table {norm_table(arg(call, 0, 'table_name', consts))}")
            )
        if any(st.big(t) for t in fk_targets(call, consts)):
            st.locking_ddl.append(line)  # SHARE ROW EXCLUSIVE on the referenced table


def module_consts(tree: ast.Module) -> dict[str, str]:
    consts: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name):
            resolved = sql_of(value, consts)
            if resolved is not None:
                consts[target.id] = resolved
    return consts


def is_autocommit_with(node: ast.AST) -> bool:
    return isinstance(node, ast.With | ast.AsyncWith) and any(
        isinstance(i.context_expr, ast.Call) and call_name(i.context_expr) == "autocommit_block"
        for i in node.items
    )


def batch_aliases(node: ast.AST, consts: dict[str, str]) -> dict[str, str]:
    """`with op.batch_alter_table("orders") as b:` -> {"b": "orders"}."""
    out = {}
    if isinstance(node, ast.With | ast.AsyncWith):
        for i in node.items:
            c = i.context_expr
            if (
                isinstance(c, ast.Call)
                and call_name(c) == "batch_alter_table"
                and isinstance(i.optional_vars, ast.Name)
            ):
                out[i.optional_vars.id] = arg(c, 0, "table_name", consts) or UNKNOWN
    return out


FUNC_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
MAX_REPLAYED_CALLS = 10_000  # helpers calling helpers many times over: stop following order
LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.comprehension, ast.ListComp, ast.SetComp,
         ast.DictComp, ast.GeneratorExp)  # fmt: skip


def nested_defs(func: ast.AST) -> list[ast.FunctionDef]:
    """Functions defined directly inside `func` (not inside its nested functions)."""
    out = []
    for c in ast.iter_child_nodes(func):
        if isinstance(c, FUNC_DEFS):
            out.append(c)
        elif not isinstance(c, ast.Lambda | ast.ClassDef):
            out.extend(nested_defs(c))
    return out


def collect_calls(funcs: dict[str, ast.FunctionDef], consts: dict[str, str]) -> list:
    """(call, Context) for every call that upgrade() and downgrade() run, in source order.
    A function (module-level or nested) is followed where it is called, or where it is used
    by name (a callback, `for step in (_a, _b): step()`), with the context of that place:
    inside an autocommit_block? a loop? Functions never reached that way are checked as if
    upgrade() called them at its top level, so nothing goes unchecked."""
    reached: set[int] = set()
    out: list = []
    # the calls one entry into a function produces, by (function, phase, autocommit, loop,
    # call stack): a helper called from many places is walked once and replayed (in order)
    done: dict[tuple, list] = {}
    truncated = []

    def enter(fn, phase, ac, loop, scope, outer, stack):
        key = (id(fn), phase, ac, loop, stack)
        if key in done:
            # replayed for the order of steps (lock_timeout); past the budget each call has
            # still been checked once, from its first walk
            if len(out) + len(done[key]) <= MAX_REPLAYED_CALLS:
                out.extend(done[key])
            elif not truncated:
                truncated.append(fn.lineno)
            return
        start = len(out)
        reached.add(id(fn))
        cs = scope_consts(fn, outer)
        inner = {**scope, **{d.name: (d, cs) for d in nested_defs(fn)}}
        walk(fn, phase, ac, loop, {}, cs, inner, stack | {id(fn)})
        for d in nested_defs(fn):  # defined but never called or passed on
            if id(d) not in reached:
                enter(d, phase, ac, loop, inner, cs, stack | {id(fn)})
        done[key] = out[start:]

    def follow(name: str, phase, ac, loop, scope, stack):
        fn, outer = scope.get(name, (None, None))
        if fn is not None and id(fn) not in stack:
            enter(fn, phase, ac, loop, scope, outer, stack)

    def walk(node, phase, ac, loop, batch, cs, scope, stack):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, FUNC_DEFS):
                continue  # runs where it is called, see follow()
            c_ac = ac or is_autocommit_with(child)
            c_loop = loop or isinstance(child, LOOPS)
            c_batch = {**batch, **batch_aliases(child, cs)}
            if isinstance(child, ast.Call):
                out.append((child, Context(phase, ac, loop, batch, cs)))
                if isinstance(child.func, ast.Name):
                    follow(child.func.id, phase, ac, loop, scope, stack)
            elif (
                isinstance(child, ast.Name)
                and isinstance(child.ctx, ast.Load)
                and not (isinstance(node, ast.Call) and node.func is child)
            ):
                follow(child.id, phase, ac, loop, scope, stack)
            walk(child, phase, c_ac, c_loop, c_batch, cs, scope, stack)

    module_scope = {name: (fn, consts) for name, fn in funcs.items()}
    for phase in ("upgrade", "downgrade"):
        if phase in funcs:
            enter(funcs[phase], phase, False, False, module_scope, consts, frozenset())
    for fn in funcs.values():
        if id(fn) not in reached:
            enter(fn, "upgrade", False, False, module_scope, consts, frozenset())
    return out, truncated[0] if truncated else None


EXECUTE_CALLS = {"execute", "exec_driver_sql"}


def check_execute(st: State, call: ast.Call, ctx: Context, sql: str | None, tables) -> None:
    """`op.execute(x)`, `conn.execute(x)`, `conn.exec_driver_sql(x)`."""
    a0 = call.args[0]
    if sql is not None and not re.sub(r"\{[^{}]*\}|[\s;()]", "", sql):
        # nothing but placeholders: f"{stmt}", "%s" % stmt
        st.add(call.lineno, "M172", ast.unparse(a0)[:60])
        return
    if sql is not None:
        label = a0.id if isinstance(a0, ast.Name) else ""
        if isinstance(a0, ast.Call) and a0.args and isinstance(a0.args[0], ast.Name):
            label = a0.args[0].id
        check_sql(st, sql, ctx, call.lineno, label)
        return
    dml = core_dml(a0, tables)
    if dml:
        kind, table, has_where = dml
        if ctx.phase == "upgrade" and st.big(table):
            if not has_where or not ctx.loop:
                st.add(call.lineno, "M170", f"{kind} {norm_table(table)} (SQLAlchemy Core)")
            elif not ctx.autocommit:
                st.add(call.lineno, "M171", f"{kind} {norm_table(table)} (SQLAlchemy Core)")
        return
    names = {call_name(n) for n in ast.walk(a0) if isinstance(n, ast.Call)}
    if names & SAFE_EXECUTABLES:
        return
    st.add(call.lineno, "M172", ast.unparse(a0)[:60])


def empty_body(func: ast.FunctionDef) -> bool:
    body = [
        s
        for s in func.body
        if not (isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant))  # docstring, ...
    ]
    return all(isinstance(s, ast.Pass) for s in body)


def revision_info(tree: ast.Module) -> dict[str, object]:
    out: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for t in targets:
                if isinstance(t, ast.Name) and t.id in ("revision", "down_revision"):
                    try:
                        out[t.id] = ast.literal_eval(node.value)
                    except (ValueError, TypeError, SyntaxError):
                        out[t.id] = "?"
    return out


def check_chain(st: State, tree: ast.Module, path: Path) -> None:
    info = revision_info(tree)
    rev, down = info.get("revision"), info.get("down_revision", "missing")
    if not isinstance(rev, str) or down == "missing":
        st.add(1, "M101")
        return
    others: dict[Path, dict[str, object]] = {}
    for p in sorted(path.parent.glob("*.py")):
        if p.resolve() == path.resolve():
            continue
        try:
            others[p] = revision_info(ast.parse(p.read_text(encoding="utf-8")))
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
    revs = {o.get("revision") for o in others.values()}
    if rev in revs:
        st.add(1, "M102", f"revision {rev!r} is used by another file")
    downs = [down] if isinstance(down, str) or down is None else list(down)
    for d in downs:
        if d is not None and d not in revs:
            st.add(1, "M102", f"down_revision {d!r} is not a revision in {path.parent.name}/")
    for p, o in others.items():
        o_down = o.get("down_revision")
        o_downs = [o_down] if isinstance(o_down, str) or o_down is None else list(o_down)
        if set(downs) & set(o_downs):
            st.add(1, "M102", f"{p.name} also revises {down!r}: two heads")


def apply_ignores(st: State, lines: list[str]) -> None:
    ignores: dict[int, tuple[set[str], str]] = {}
    for i, text in enumerate(lines, start=1):
        m = IGNORE_RE.search(text)
        if m:
            ignores[i] = ({c.strip() for c in m.group(1).split(",")}, m.group(2).strip())
    extra = []
    for f in st.findings:
        for at in (f.line, f.line - 1):
            codes, reason = ignores.get(at, (set(), ""))
            if f.code in codes:
                if reason:
                    f.level, f.message = IGNORED, f"{f.message} (ignored: {reason})"
                else:
                    extra.append(Finding(st.path, at, WARNING, "M199", RULES["M199"][1],
                                         RULES["M199"][2]))  # fmt: skip
                break
    st.findings.extend(extra)


def check_text(
    text: str,
    path: Path,
    display: str | None = None,
    small: frozenset[str] = SMALL_TABLES,
    env_lock_timeout: bool = False,
) -> list[Finding]:
    """All findings for one migration file's text."""
    st = State(display or path.as_posix(), text, small, env_lock_timeout)
    try:
        tree = ast.parse(text)
    except SyntaxError as e:
        st.add(e.lineno or 1, "M100", str(e.msg))
        return st.findings
    consts = module_consts(tree)
    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}

    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module]
            if any(m and (m == "app" or m.startswith("app.")) for m in mods):
                st.add(node.lineno, "M190", ", ".join(m for m in mods if m))

    check_chain(st, tree, path)
    if "downgrade" not in funcs:
        st.add(1, "M110", "no downgrade() function")
    elif empty_body(funcs["downgrade"]):
        st.add(funcs["downgrade"].lineno, "M110", "downgrade() only passes")

    calls, truncated_at = collect_calls(funcs, consts)
    if truncated_at is not None:
        st.add(truncated_at, "M172", "helpers call each other too often to follow in order")
    tables = table_vars(tree)

    def executed_sql(call: ast.Call, ctx: Context) -> str | None:
        if call_name(call) not in EXECUTE_CALLS or not call.args:
            return None
        sql = sql_of(call.args[0], ctx.consts)
        return strip_sql_comments(sql) if sql is not None else None

    # first pass: what the whole migration does, needed to judge single steps
    for call, ctx in calls:
        up = ctx.phase == "upgrade"
        if up and ctx.autocommit:
            st.uses_autocommit = True
        if up and is_op_call(call) and call_name(call) == "create_table":
            st.new_tables.add(norm_table(arg(call, 0, "table_name", consts)))
        sql = executed_sql(call, ctx)
        if sql is None:
            continue
        if "indisvalid" in sql.lower():
            st.checks_indisvalid = True
        if up:
            for m in SQL_CREATE_TABLE.finditer(sql):
                st.new_tables.add(norm_table(m.group(2)))

    # second pass, in execution order. lock_timeout is followed per transaction: Alembic's
    # autocommit_block commits on entry and starts a new transaction on exit, so a SET LOCAL
    # ends there; inside the block (no transaction) PostgreSQL ignores SET LOCAL. A plain SET
    # (or env.py) lasts for the connection.
    # lt_local is None when no SET LOCAL is in effect; a plain SET or RESET in a transaction
    # also overrides an earlier SET LOCAL of it.
    lt_session, in_block, any_lt = env_lock_timeout, False, env_lock_timeout
    lt_local: bool | None = None
    uncovered: list[int] = []
    for call, ctx in calls:
        f, up = call.func, ctx.phase == "upgrade"
        if up and ctx.autocommit != in_block:
            in_block, lt_local = ctx.autocommit, None
        sql = executed_sql(call, ctx)
        if up and sql is not None:
            for scope, on in lock_timeout_events(sql):
                any_lt = any_lt or on
                if scope == "session":
                    lt_session, lt_local = on, None
                elif not ctx.autocommit:  # outside a transaction SET LOCAL does nothing
                    lt_local = on
        covered = lt_local if lt_local is not None else lt_session
        before = len(st.locking_ddl)
        if is_op_call(call) and call_name(call) != "execute":
            check_op(st, call, ctx, consts)
        elif (
            isinstance(f, ast.Attribute)
            and isinstance(f.value, ast.Name)
            and f.value.id in ctx.batch
            and call_name(call) not in EXECUTE_CALLS
        ):
            check_op(st, call, ctx, consts, batch=ctx.batch[f.value.id])
        elif call_name(call) in EXECUTE_CALLS and call.args:
            check_execute(st, call, ctx, sql, tables)
        if up and not covered:
            uncovered += st.locking_ddl[before:]

    if uncovered and not any_lt:
        line = funcs["upgrade"].lineno if "upgrade" in funcs else uncovered[0]
        st.add(line, "M191", f"first at line {min(uncovered)}")
    elif uncovered:
        st.add(uncovered[0], "M191", "lock_timeout is set, but not in this transaction")
    if st.uses_autocommit:
        for line, what in sorted(set(st.non_idempotent)):
            st.add(line, "M192", what)

    apply_ignores(st, text.splitlines())
    order = {ERROR: 0, WARNING: 1, IGNORED: 2}
    # one finding per (line, code)
    unique = {(f.line, f.code, f.message): f for f in st.findings}
    return sorted(unique.values(), key=lambda f: (f.line, order[f.level], f.code))


# --- files and git ----------------------------------------------------------------------------


def find_root(start: Path) -> Path:
    for p in (start, *start.parents):
        if (p / "alembic.ini").is_file():
            return p
    return start


def _git(root: Path, *args: str) -> str:
    try:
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
        raise RuntimeError("git is not installed") from e
    except subprocess.CalledProcessError as e:
        raise RuntimeError(e.stderr.strip() or f"git {' '.join(args)} failed") from e


def changed_migrations(root: Path, base: str | None) -> list[Path]:
    out = _git(root, "status", "--porcelain", "-z", "--untracked-files=all", "--no-renames")
    paths = {e[3:] for e in out.split("\0") if len(e) > 3}
    if base:
        for ref in (base, f"origin/{base}"):
            try:
                diff = _git(root, "diff", "--name-only", "-z", "--no-renames", f"{ref}...HEAD")
                break
            except RuntimeError:
                continue
        else:
            raise RuntimeError(f"base ref {base!r} not found (nor origin/{base})")
        paths.update(p for p in diff.split("\0") if p)
    return sorted(
        root / p
        for p in paths
        if p.startswith(f"{VERSIONS}/") and p.endswith(".py") and (root / p).is_file()
    )


def env_sets_lock_timeout(root: Path) -> bool:
    env = root / "migrations" / "env.py"
    try:
        code = [line.split("#", 1)[0] for line in env.read_text(encoding="utf-8").splitlines()]
    except OSError:
        return False
    return "lock_timeout" in "\n".join(code)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="migration files (default: the changed ones)")
    ap.add_argument("--base", help="also check migrations changed on this branch since REF")
    ap.add_argument("--all", action="store_true", help=f"check every file in {VERSIONS}/")
    ap.add_argument("--json", action="store_true", help="print findings as JSON")
    ap.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    ap.add_argument("--small", default="", help="extra small tables, comma separated")
    ap.add_argument("--list-rules", action="store_true", help="print every rule and exit")
    args = ap.parse_args(argv)

    if args.list_rules:
        for code, (level, what, hint) in RULES.items():
            print(f"{code} {level:7} {what}\n             fix: {hint}")
        return 0

    cwd = Path.cwd()
    root = find_root(cwd)
    small = SMALL_TABLES | {t.strip().lower() for t in args.small.split(",") if t.strip()}
    if args.files:
        files = [Path(f) if Path(f).is_absolute() else cwd / f for f in args.files]
    elif args.all:
        files = sorted((root / VERSIONS).glob("*.py"))
    else:
        try:
            files = changed_migrations(root, args.base)
        except RuntimeError as e:
            print(f"check_migration: {e}; pass files or --all", file=sys.stderr)
            return 2
        if not files:
            print("check_migration: no changed migrations", file=sys.stderr)
            return 0

    findings: list[Finding] = []
    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except OSError as e:
            print(f"check_migration: {f}: {e}", file=sys.stderr)
            return 2
        try:
            display = f.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            display = f.as_posix()
        findings += check_text(text, f, display, small, env_sets_lock_timeout(root))

    errors = sum(f.level == ERROR for f in findings)
    warnings = sum(f.level == WARNING for f in findings)
    if args.json:
        print(json.dumps([asdict(f) for f in findings], indent=2))
    else:
        for f in findings:
            print(f.text())
        print(f"check_migration: {errors} error(s), {warnings} warning(s) in {len(files)} file(s)")
    return 1 if errors or (args.strict and warnings) else 0


if __name__ == "__main__":
    sys.exit(main())
