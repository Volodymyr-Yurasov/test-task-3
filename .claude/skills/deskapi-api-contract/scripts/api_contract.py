#!/usr/bin/env python3
"""Compare DeskAPI's HTTP contract with the committed snapshot and report what breaks clients.

The contract is the app's OpenAPI document plus, on every /api/v1 operation, the roles allowed
to call it (`x-deskapi-roles`, read from MATRIX in tests/test_permissions_matrix.py). The
snapshot is docs/openapi.json; accepted breaking changes are recorded in docs/API_CHANGES.md.

Usage (from the repo root; `check` and `snapshot` import the app, so run them where its
dependencies are installed - the api container, or `uv run`):

    python .claude/skills/deskapi-api-contract/scripts/api_contract.py check
    python .../api_contract.py check --baseline base-openapi.json \
        --baseline-changelog base-API_CHANGES.md                    # breaks since then recorded
    python .../api_contract.py snapshot                             # refresh, no breaks
    python .../api_contract.py snapshot --accept-breaking "why"     # refresh and record breaks
    python .../api_contract.py diff OLD.json [NEW.json]             # files only, stdlib only
    python .../api_contract.py diff --base main                     # snapshot at a git ref
    python .../api_contract.py --list-rules

Exit code: 0 no errors (warnings allowed), 1 errors (or warnings with --strict), 2 usage error.

What it can't see: behaviour that the schema doesn't describe (a field that keeps its type
but changes meaning or units, a new validation rule inside a service, a different sort
order), error codes that are not listed in `responses=` descriptions, and routes hidden from
the schema (`include_in_schema=False`), `response_model_exclude_none` / `_unset` / `_defaults`
(fields then disappear from responses although the schema lists them), and limits that
FastAPI leaves out of the schema (e.g. `pattern` on an optional `X | None` parameter).
Response `required` lists are ignored: by default FastAPI serialises every field.

Needs Python >= 3.9; `diff` on two files uses the standard library only.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ERROR, WARNING, INFO = "error", "warning", "info"
SNAPSHOT = "docs/openapi.json"
CHANGELOG = "docs/API_CHANGES.md"
MATRIX_FILE = "tests/test_permissions_matrix.py"
ROLES_KEY = "x-deskapi-roles"
METHODS = ("get", "put", "post", "delete", "patch")

# code -> (level, what changed, how to keep old clients working)
RULES: dict[str, tuple[str, str, str]] = {
    "A100": (
        ERROR,
        "no snapshot (docs/openapi.json missing or unreadable)",
        "Create it: `api_contract.py snapshot` (make api-snapshot), and commit it.",
    ),
    "A101": (
        ERROR,
        "snapshot out of date: the API differs from docs/openapi.json",
        "Fix the errors listed with it first; then refresh with `api_contract.py "
        "snapshot` (make api-snapshot) and commit the snapshot with the change.",
    ),
    "A110": (
        ERROR,
        "operation removed",
        "Keep the old route working (call the same service) and mark it "
        "`deprecated=True`; remove it only in a recorded breaking change.",
    ),
    "A111": (INFO, "operation added", "Nothing to keep compatible; add it to the snapshot."),
    "A112": (
        ERROR,
        "success status code changed",
        "Keep the old status code; clients and the MCP server check it.",
    ),
    "A113": (INFO, "operation marked deprecated", "Say in the docstring what replaces it."),
    "A120": (
        ERROR,
        "new required parameter",
        "Make it optional with a default that gives the old behaviour.",
    ),
    "A121": (
        ERROR,
        "parameter became required",
        "Keep it optional; use a default that gives the old behaviour.",
    ),
    "A122": (
        WARNING,
        "parameter removed (old clients' value is now silently ignored)",
        "Keep accepting it (deprecated) and map it to the new parameter.",
    ),
    "A123": (
        ERROR,
        "parameter type changed or no longer accepts a value it did",
        "Accept the old type too (a union), or add a new parameter with the new type.",
    ),
    "A124": (
        ERROR,
        "parameter limits tightened (old valid values now get 422)",
        "Keep the old limits; enforce a new rule only for a new parameter.",
    ),
    "A125": (
        ERROR,
        "parameter enum value removed",
        "Keep accepting the old value and map it to its replacement.",
    ),
    "A126": (
        WARNING,
        "default changed (clients that omit it get different behaviour)",
        "Keep the old default; let clients opt in with an explicit value.",
    ),
    "A127": (INFO, "optional parameter added", "Nothing to keep compatible."),
    "A130": (
        ERROR,
        "request body became required, or its media type changed",
        "Keep the body optional (default behaviour) and keep accepting JSON.",
    ),
    "A131": (
        ERROR,
        "request field removed (models are extra=forbid: old clients get 422)",
        "Keep the field in the input schema (deprecated) and ignore or map it.",
    ),
    "A132": (
        ERROR,
        "request field added as required, or became required",
        "Make it optional with a default that gives the old behaviour.",
    ),
    "A133": (
        ERROR,
        "request field type changed or no longer accepts a value it did (e.g. null)",
        "Accept the old type too, or add a new field with the new type.",
    ),
    "A134": (
        ERROR,
        "request field limits tightened (old valid bodies now get 422)",
        "Keep the old limits; put a new rule on a new field.",
    ),
    "A135": (
        ERROR,
        "request enum value removed",
        "Keep accepting the old value and map it to its replacement.",
    ),
    "A136": (INFO, "optional request field added", "Nothing to keep compatible."),
    "A137": (INFO, "request field became optional", "Nothing to keep compatible."),
    "A138": (
        WARNING,
        "request field removed (unknown fields are ignored: old clients' value is lost)",
        "Keep the field in the input schema (deprecated) and map it to its replacement.",
    ),
    "A140": (
        ERROR,
        "response field removed",
        "Keep returning it (deprecated in its Field description) next to the new one.",
    ),
    "A141": (
        ERROR,
        "response field can now be null",
        "Keep it non-null (a default value), or add a new nullable field.",
    ),
    "A142": (
        ERROR,
        "response field type changed",
        "Keep the old field and type; add a new field with the new type.",
    ),
    "A143": (
        WARNING,
        "response enum value added (clients that match every value break)",
        "Tell the clients (the deskapi-mcp server) before they see the new value.",
    ),
    "A144": (ERROR, "response body or media type removed", "Keep returning the old JSON body."),
    "A145": (INFO, "response field added", "Nothing to keep compatible."),
    "A150": (
        ERROR,
        "role removed: callers with that role now get 403",
        "Keep the role, or record the restriction as an intended breaking change.",
    ),
    "A151": (
        WARNING,
        "role added: more callers may use it",
        "Make sure that is intended (permission matrix in docs/PLAN.md §3).",
    ),
    "A160": (
        WARNING,
        "documented error code removed",
        "Clients may handle that code; update them and the MCP tool descriptions.",
    ),
    "A161": (INFO, "documented error code added", "Document it in the docstring too."),
    "A170": (
        ERROR,
        "breaking change not recorded in docs/API_CHANGES.md",
        'Fix it, or record it: `api_contract.py snapshot --accept-breaking "why"`.',
    ),
}


@dataclass(frozen=True)
class Change:
    code: str
    level: str
    where: str
    message: str

    @property
    def key(self) -> str:
        """Stable id of the change; docs/API_CHANGES.md lists accepted breaks by it."""
        return f"{self.code} {self.where}"

    @property
    def fix(self) -> str:
        return RULES[self.code][2]

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "level": self.level,
            "where": self.where,
            "message": self.message,
            "key": self.key,
            "fix": self.fix,
        }


def _change(code: str, where: str, detail: str = "") -> Change:
    level, what, _ = RULES[code]
    return Change(code, level, where, f"{what}: {detail}" if detail else what)


# --- schema helpers -----------------------------------------------------------------------

Spec = dict[str, Any]


def _deref(schema: Any, spec: Spec) -> tuple[dict, str | None]:
    """Follow $ref chains to the component. Returns (schema, last ref name)."""
    name = None
    hops = 0
    while isinstance(schema, dict) and "$ref" in schema and hops < 50:
        ref = schema["$ref"]
        name = ref.rsplit("/", 1)[-1]
        schema = spec.get("components", {}).get("schemas", {}).get(name, {})
        hops += 1
    return (schema if isinstance(schema, dict) else {}), name


@dataclass
class Shape:
    kinds: frozenset[str]
    nullable: bool
    members: list[tuple[dict, str | None]]  # non-null alternatives, with their component name
    default: Any
    has_default: bool
    ref: str | None  # component name of the schema or of its single alternative

    @property
    def body(self) -> dict:
        return self.members[0][0] if len(self.members) == 1 else {}


def _kinds(schema: dict) -> set[str]:
    t = schema.get("type")
    if isinstance(t, str):
        return {t}
    if isinstance(t, list):
        return set(t)
    if "properties" in schema:
        return {"object"}
    if "items" in schema:
        return {"array"}
    if "enum" in schema:
        return {_JSON_KIND.get(type(v).__name__, "any") for v in schema["enum"]} or {"any"}
    return {"any"}


_JSON_KIND = {"str": "string", "int": "integer", "float": "number", "bool": "boolean"}


def _member(schema: dict) -> dict:
    """A single-value Literal is `const: x` in Pydantic's schema: treat it as `enum: [x]`."""
    if "const" in schema and "enum" not in schema:
        schema = {k: v for k, v in schema.items() if k != "const"} | {"enum": [schema["const"]]}
    return schema


def _shape(schema: Any, spec: Spec) -> Shape:
    outer, ref = _deref(schema, spec)
    has_default = "default" in outer
    default = outer.get("default")
    alts = outer.get("anyOf") or outer.get("oneOf")
    candidates = [_deref(a, spec) for a in alts] if alts else [(outer, ref)]
    nullable = False
    members: list[tuple[dict, str | None]] = []
    for m, name in candidates:
        k = _kinds(m)
        if "null" in k:
            nullable = True
            k = k - {"null"}
            if not k:
                continue
            m = {**m, "type": sorted(k)[0] if len(k) == 1 else sorted(k)}
        members.append((_member(m), name))
    kinds: set[str] = set()
    for m, _ in members:
        kinds |= _kinds(m)
    if len(members) == 1:
        body, name = members[0]
        if "default" in body and not has_default:
            has_default, default = True, body["default"]
        ref = name or ref
    return Shape(frozenset(kinds), nullable, members, default, has_default, ref)


def _strip(schema: dict, spec: Spec, depth: int = 0) -> Any:
    """Schema without titles/descriptions, refs inlined (bounded), for matching alternatives."""
    if depth > 6:
        return "..."
    schema, _ = _deref(schema, spec)
    out: dict[str, Any] = {}
    for k, v in schema.items():
        if k in ("title", "description", "examples"):
            continue
        if isinstance(v, dict):
            out[k] = (
                _strip(v, spec, depth + 1)
                if k != "properties"
                else {p: _strip(s, spec, depth + 1) for p, s in v.items()}
            )
        elif isinstance(v, list) and k in ("anyOf", "oneOf", "allOf"):
            out[k] = [_strip(s, spec, depth + 1) for s in v]
        else:
            out[k] = v
    return out


def _pair(
    old: list[tuple[dict, str | None]],
    new: list[tuple[dict, str | None]],
    old_spec: Spec,
    new_spec: Spec,
) -> tuple[list, list, list]:
    """Match union alternatives: same component, then same schema, then same kind of value.
    Returns (pairs, old ones without a match, new ones without a match)."""
    left, right = list(old), list(new)
    pairs = []

    def canon(m: tuple[dict, str | None], spec: Spec) -> str:
        return json.dumps(_strip(m[0], spec), sort_keys=True, default=str)

    matchers = (
        lambda a, b: a[1] is not None and a[1] == b[1],
        lambda a, b: canon(a, old_spec) == canon(b, new_spec),
        lambda a, b: _kinds(a[0]) == _kinds(b[0]),
    )
    for same in matchers:
        for a in list(left):
            for b in right:
                if same(a, b):
                    pairs.append((a, b))
                    left.remove(a)
                    right.remove(b)
                    break
    return pairs, left, right


def _label(members: list[tuple[dict, str | None]]) -> str:
    return ", ".join(name or "/".join(sorted(_kinds(m))) for m, name in members)


def _as_ref(member: tuple[dict, str | None]) -> dict:
    """The alternative as a schema to recurse into (a $ref keeps the cycle guard working)."""
    schema, name = member
    return {"$ref": f"#/components/schemas/{name}"} if name else schema


def _extra_values(schema: dict) -> dict | None:
    """Schema of a dict's values: `additionalProperties` as a schema, `{}` (anything) when it
    is true, or missing on an object without fixed properties; None when extra keys are
    rejected or the object is a model with fixed properties."""
    extra = schema.get("additionalProperties")
    if isinstance(extra, dict):
        return extra
    if extra is True or (extra is None and not schema.get("properties")):
        return {}
    return None


def _at(where: str, loc: str) -> str:
    return f"{where} {loc}" if loc else where


def _accepts(container: frozenset[str], kind: str) -> bool:
    return "any" in container or kind in container or (kind == "integer" and "number" in container)


TIGHTER_IF_LOWER = ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties")
TIGHTER_IF_HIGHER = ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties")
TIGHTER_IF_CHANGED = ("pattern", "format", "multipleOf")


def _tightened(old: dict, new: dict) -> list[str]:
    out = []
    for k in TIGHTER_IF_LOWER:
        if k in new and (k not in old or new[k] < old[k]):
            out.append(f"{k} {old.get(k, 'none')} -> {new[k]}")
    for k in TIGHTER_IF_HIGHER:
        if k in new and (k not in old or new[k] > old[k]):
            out.append(f"{k} {old.get(k, 'none')} -> {new[k]}")
    for k in TIGHTER_IF_CHANGED:
        if k in new and new.get(k) != old.get(k):
            out.append(f"{k} {old.get(k, 'none')!r} -> {new[k]!r}")
    if new.get("additionalProperties") is False and old.get("additionalProperties") is not False:
        out.append("extra fields now rejected (additionalProperties: false)")
    return out


INPUT_CODES = {"type": "A133", "limits": "A134", "enum": "A135", "default": "A126"}
PARAM_CODES = {"type": "A123", "limits": "A124", "enum": "A125", "default": "A126"}


@dataclass
class Walk:
    old_spec: Spec
    new_spec: Spec
    op: str  # "POST /api/v1/orders"
    out: list[Change]

    def input(
        self,
        old: Any,
        new: Any,
        where: str,
        codes: dict[str, str],
        loc: str,
        seen: frozenset = frozenset(),
    ) -> None:
        """Request side: the new schema must accept everything the old one did."""
        o, n = _shape(old, self.old_spec), _shape(new, self.new_spec)
        pair = (o.ref, n.ref)
        if (o.ref or n.ref) and pair in seen:
            return  # a recursive schema: this pair is already being compared further up
        seen = seen | {pair}
        place = _at(where, loc)
        if o.has_default and n.has_default and o.default != n.default:
            self.out.append(_change(codes["default"], place, f"{o.default!r} -> {n.default!r}"))
        if o.nullable and not n.nullable:
            self.out.append(_change(codes["type"], place, "no longer accepts null"))
            return
        if len(o.members) != 1 or len(n.members) != 1:
            pairs, lost, _ = _pair(o.members, n.members, self.old_spec, self.new_spec)
            if lost:
                self.out.append(_change(codes["type"], place, f"no longer accepts {_label(lost)}"))
            for a, b in pairs:
                self.input(_as_ref(a), _as_ref(b), where, codes, loc, seen)
            return
        lost_kinds = sorted(k for k in o.kinds if not _accepts(n.kinds, k))
        if lost_kinds:
            self.out.append(
                _change(codes["type"], place, f"no longer accepts {', '.join(lost_kinds)}")
            )
            return
        ob, nb = o.body, n.body
        if "enum" in nb:
            removed = [v for v in ob.get("enum", []) if v not in nb["enum"]]
            if "enum" not in ob:
                self.out.append(_change(codes["enum"], place, f"now limited to {nb['enum']}"))
            elif removed:
                self.out.append(_change(codes["enum"], place, f"removed {removed}"))
        tight = _tightened(ob, nb)
        if tight:
            self.out.append(_change(codes["limits"], place, "; ".join(tight)))
        if "object" in o.kinds and "object" in n.kinds:
            op_, np_ = ob.get("properties", {}), nb.get("properties", {})
            oreq, nreq = set(ob.get("required", [])), set(nb.get("required", []))
            closed = ob.get("additionalProperties") is False
            for name in op_:
                if name not in np_:
                    self.out.append(
                        _change("A131" if closed else "A138", _at(where, f"{loc}.{name}"))
                    )
            for name in np_:
                sub = _at(where, f"{loc}.{name}")
                if name not in op_:
                    self.out.append(_change("A132" if name in nreq else "A136", sub))
                    continue
                if name in nreq and name not in oreq:
                    self.out.append(_change("A132", sub))
                elif name in oreq and name not in nreq:
                    self.out.append(_change("A137", sub))
                self.input(op_[name], np_[name], where, codes, f"{loc}.{name}", seen)
            oa, na = _extra_values(ob), _extra_values(nb)
            if oa is not None and na is not None:
                self.input(oa, na, where, codes, f"{loc}{{}}", seen)
        if "array" in o.kinds and "array" in n.kinds and "items" in ob and "items" in nb:
            self.input(ob["items"], nb["items"], where, codes, f"{loc}[]", seen)

    def output(
        self, old: Any, new: Any, where: str, loc: str, seen: frozenset = frozenset()
    ) -> None:
        """Response side: everything the new schema returns, old clients must understand."""
        o, n = _shape(old, self.old_spec), _shape(new, self.new_spec)
        pair = (o.ref, n.ref)
        if (o.ref or n.ref) and pair in seen:
            return  # a recursive schema: this pair is already being compared further up
        seen = seen | {pair}
        place = _at(where, loc)
        if n.nullable and not o.nullable:
            self.out.append(_change("A141", place))
        if len(o.members) != 1 or len(n.members) != 1:
            pairs, _, extra = _pair(o.members, n.members, self.old_spec, self.new_spec)
            if extra:
                self.out.append(_change("A142", place, f"may now return {_label(extra)}"))
            for a, b in pairs:
                self.output(_as_ref(a), _as_ref(b), where, loc, seen)
            return
        extra_kinds = sorted(k for k in n.kinds if not _accepts(o.kinds, k))
        if extra_kinds:
            self.out.append(_change("A142", place, f"{sorted(o.kinds)} -> {sorted(n.kinds)}"))
            return
        ob, nb = o.body, n.body
        if "enum" in ob:
            added = [v for v in nb.get("enum", []) if v not in ob["enum"]]
            if "enum" not in nb:
                self.out.append(_change("A143", place, "no longer limited to a fixed set"))
            elif added:
                self.out.append(_change("A143", place, f"added {added}"))
        if "object" in o.kinds and "object" in n.kinds:
            op_, np_ = ob.get("properties", {}), nb.get("properties", {})
            for name in op_:
                sub = f"{loc}.{name}"
                if name not in np_:
                    self.out.append(_change("A140", _at(where, sub)))
                else:
                    self.output(op_[name], np_[name], where, sub, seen)
            for name in np_:
                if name not in op_:
                    self.out.append(_change("A145", _at(where, f"{loc}.{name}")))
            oa, na = _extra_values(ob), _extra_values(nb)
            if oa is not None and na is not None:
                self.output(oa, na, where, f"{loc}{{}}", seen)
        if "array" in o.kinds and "array" in n.kinds and "items" in ob and "items" in nb:
            self.output(ob["items"], nb["items"], where, f"{loc}[]", seen)


# --- operations ---------------------------------------------------------------------------


def _norm_path(path: str) -> str:
    return re.sub(r"\{[^}]*\}", "{}", path)


def _operations(spec: Spec) -> dict[tuple[str, str], tuple[str, dict]]:
    ops = {}
    for path, item in (spec.get("paths") or {}).items():
        for method in METHODS:
            if isinstance(item, dict) and isinstance(item.get(method), dict):
                ops[(method.upper(), _norm_path(path))] = (path, item[method])
    return ops


def _params(op: dict, path: str) -> dict[tuple[str, str], dict]:
    placeholders = re.findall(r"\{([^}]*)\}", path)
    out = {}
    for p in op.get("parameters") or []:
        where, name = p.get("in", "query"), p.get("name", "")
        if where == "path" and name in placeholders:
            key = (where, f"#{placeholders.index(name)}")
        elif where == "header":
            key = (where, name.lower())
        else:
            key = (where, name)
        out[key] = p
    return out


def error_codes(description: str) -> set[str]:
    """Error codes listed in a `responses=` description: 'a_code, other / forbidden'."""
    parts = [p.strip() for p in re.split(r"[,/]", description or "")]
    return {p for p in parts if re.fullmatch(r"[a-z][a-z0-9]*(_[a-z0-9]+)*", p)}


def _json_schema(container: dict) -> tuple[dict | None, set[str]]:
    content = container.get("content") or {}
    return content.get("application/json", {}).get("schema"), set(content)


def _diff_operation(w: Walk, old_path: str, o: dict, new_path: str, n: dict) -> None:
    op = w.op
    if n.get("deprecated") and not o.get("deprecated"):
        w.out.append(_change("A113", op))

    # roles
    oroles, nroles = o.get(ROLES_KEY), n.get(ROLES_KEY)
    if isinstance(oroles, list) and isinstance(nroles, list):
        lost = sorted(set(oroles) - set(nroles))
        gained = sorted(set(nroles) - set(oroles))
        if lost:
            w.out.append(_change("A150", f"{op} roles", f"{', '.join(lost)} lost access"))
        if gained:
            w.out.append(_change("A151", f"{op} roles", f"{', '.join(gained)} gained access"))

    # parameters
    op_, np_ = _params(o, old_path), _params(n, new_path)
    for key, p in op_.items():
        if key not in np_:
            w.out.append(_change("A122", f"{op} {p.get('in')} {p.get('name')}"))
    for key, p in np_.items():
        where = f"{op} {p.get('in')} {p.get('name')}"
        if key not in op_:
            w.out.append(_change("A120" if p.get("required") else "A127", where))
            continue
        if p.get("required") and not op_[key].get("required"):
            w.out.append(_change("A121", where))
        w.input(op_[key].get("schema", {}), p.get("schema", {}), where, PARAM_CODES, "")

    # request body
    ob, nb = o.get("requestBody"), n.get("requestBody")
    if nb:
        nschema, _ = _json_schema(nb)
        if not ob:
            if nb.get("required"):
                w.out.append(_change("A130", f"{op} body", "a body is now required"))
        else:
            oschema, _ = _json_schema(ob)
            if nb.get("required") and not ob.get("required"):
                w.out.append(_change("A130", f"{op} body", "a body is now required"))
            if oschema is not None and nschema is None:
                w.out.append(_change("A130", f"{op} body", "no longer accepts application/json"))
            elif oschema is not None:
                w.input(oschema, nschema, f"{op} body", INPUT_CODES, "")

    # responses
    oresp, nresp = o.get("responses") or {}, n.get("responses") or {}
    osucc = {s for s in oresp if s.startswith("2")}
    nsucc = {s for s in nresp if s.startswith("2")}
    gone = sorted(osucc - nsucc)
    if gone:
        w.out.append(_change("A112", op, f"{', '.join(gone)} -> {', '.join(sorted(nsucc))}"))
    for status in sorted(osucc & nsucc):
        oschema, otypes = _json_schema(oresp[status])
        nschema, ntypes = _json_schema(nresp[status])
        where = f"{op} {status}"
        missing = sorted(otypes - ntypes)
        if missing:
            w.out.append(_change("A144", where, f"no longer returns {', '.join(missing)}"))
        elif oschema is not None and nschema is not None:
            w.output(oschema, nschema, where, "")
    ocodes = {
        (s, c) for s, r in oresp.items() if s >= "4" for c in error_codes(r.get("description", ""))
    }
    ncodes = {
        (s, c) for s, r in nresp.items() if s >= "4" for c in error_codes(r.get("description", ""))
    }
    for s, c in sorted(ocodes - ncodes):
        w.out.append(_change("A160", f"{op} {s} {c}"))
    for s, c in sorted(ncodes - ocodes):
        w.out.append(_change("A161", f"{op} {s} {c}"))


def diff(old: Spec, new: Spec) -> list[Change]:
    """Every difference between two contracts that matters to a client, sorted by key."""
    out: list[Change] = []
    oops, nops = _operations(old), _operations(new)
    for key, (path, _) in oops.items():
        if key not in nops:
            out.append(_change("A110", f"{key[0]} {path}"))
    for key, (path, op) in nops.items():
        if key not in oops:
            out.append(_change("A111", f"{key[0]} {path}"))
            continue
        old_path, old_op = oops[key]
        w = Walk(old, new, f"{key[0]} {old_path}", out)
        _diff_operation(w, old_path, old_op, path, op)
    return sorted(out, key=lambda c: (c.key, c.message))


# --- roles from the permission matrix -----------------------------------------------------


def _role_set(node: ast.AST, names: dict[str, list[str]]) -> list[str] | None:
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in ("frozenset", "set")
        and len(node.args) == 1
        and isinstance(node.args[0], (ast.Set, ast.List, ast.Tuple))
    ):
        vals = [
            e.value
            for e in node.args[0].elts
            if isinstance(e, ast.Constant) and isinstance(e.value, str)
        ]
        return sorted(vals)
    return None


def roles_from_matrix(source: str) -> dict[tuple[str, str], list[str]]:
    """(METHOD, path) -> sorted roles, from MATRIX rows `Call(method, path, ROLES, ...)`."""
    tree = ast.parse(source)
    names: dict[str, list[str]] = {}
    roles: dict[tuple[str, str], list[str]] = {}
    for stmt in tree.body:
        if not (
            isinstance(stmt, ast.Assign)
            and len(stmt.targets) == 1
            and isinstance(stmt.targets[0], ast.Name)
        ):
            continue
        target = stmt.targets[0].id
        value = _role_set(stmt.value, names)
        if value is not None:
            names[target] = value
        if target == "MATRIX" and isinstance(stmt.value, ast.List):
            for row in stmt.value.elts:
                if not (isinstance(row, ast.Call) and len(row.args) >= 3):
                    continue
                method, path = row.args[0], row.args[1]
                allowed = _role_set(row.args[2], names)
                if (
                    isinstance(method, ast.Constant)
                    and isinstance(path, ast.Constant)
                    and allowed is not None
                ):
                    roles[(str(method.value).upper(), str(path.value))] = allowed
    return roles


def add_roles(spec: Spec, roles: dict[tuple[str, str], list[str]]) -> Spec:
    for path, item in (spec.get("paths") or {}).items():
        if not path.startswith("/api/v1"):
            continue
        for method in METHODS:
            if isinstance(item.get(method), dict):
                item[method][ROLES_KEY] = roles.get((method.upper(), path))
    return spec


def build_current(root: Path) -> Spec:
    """The running code's contract. Imports the app (needs its dependencies, not a DB)."""
    sys.path.insert(0, str(root))
    from app.main import create_app  # noqa: PLC0415 - only `check`/`snapshot` need the app

    spec = json.loads(json.dumps(create_app().openapi()))
    matrix = (root / MATRIX_FILE).read_text(encoding="utf-8")
    return add_roles(spec, roles_from_matrix(matrix))


# --- files --------------------------------------------------------------------------------


def dump(spec: Spec) -> str:
    return json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


class UsageError(Exception):
    pass


def _load(path: Path) -> Spec:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise UsageError(f"{path} not found") from e
    except (OSError, ValueError) as e:
        raise UsageError(f"cannot read {path}: {e}") from e
    if not isinstance(data, dict):
        raise UsageError(f"{path} is not a JSON object")
    return data


def _git_snapshot(root: Path, ref: str) -> Spec:
    try:
        out = subprocess.run(
            ["git", "show", f"{ref}:{SNAPSHOT}"],
            cwd=root,
            check=True,
            capture_output=True,
            text=True,
        ).stdout
        return json.loads(out)
    except FileNotFoundError as e:
        raise UsageError("git is not installed here") from e
    except subprocess.CalledProcessError as e:
        raise UsageError(f"git show {ref}:{SNAPSHOT} failed: {e.stderr.strip()}") from e
    except ValueError as e:
        raise UsageError(f"{SNAPSHOT} at {ref} is not JSON: {e}") from e


def unrecorded(found: list[Change], changelog: str, old_changelog: str = "") -> list[Change]:
    """One A170 listing the breaking changes whose key is not in a line of docs/API_CHANGES.md
    added since the baseline (an old entry for the same place doesn't cover a new break)."""
    added = Counter(changelog.splitlines()) - Counter(old_changelog.splitlines())
    new_text = "\n".join(added.elements())
    missing = [c.key for c in found if c.level == ERROR and f"`{c.key}`" not in new_text]
    if not missing:
        return []
    return [_change("A170", CHANGELOG, "; ".join(missing))]


CHANGELOG_HEAD = (
    "# API changes\n\n"
    "Breaking changes to the DeskAPI HTTP API that were made on purpose, newest first.\n"
    "Written by `api_contract.py snapshot --accept-breaking` (deskapi-api-contract skill);\n"
    "each line is the change's key, which `api_contract.py check --baseline` looks for.\n"
)


def changelog_entry(found: list[Change], reason: str, date: str) -> str:
    lines = [f"## {date}: {reason}", ""]
    lines += [f"- `{c.key}`: {c.message}" for c in found if c.level == ERROR]
    return "\n".join(lines) + "\n"


def _record(root: Path, entry: str) -> None:
    path = root / CHANGELOG
    text = path.read_text(encoding="utf-8") if path.exists() else CHANGELOG_HEAD
    head, sep, rest = text.partition("\n## ")
    text = f"{head.rstrip()}\n\n{entry}" + (f"\n## {rest}" if sep else "")
    path.write_text(text, encoding="utf-8")


# --- command line -------------------------------------------------------------------------


def _report(found: list[Change], as_json: bool, strict: bool) -> int:
    errors = sum(c.level == ERROR for c in found)
    warnings = sum(c.level == WARNING for c in found)
    infos = sum(c.level == INFO for c in found)
    if as_json:
        print(json.dumps([c.as_dict() for c in found], indent=2))
    else:
        for c in found:
            print(f"{c.code} {c.level}: {c.where}: {c.message}")
            if c.level != INFO:
                print(f"    fix: {c.fix}")
        print(
            f"api_contract: {errors} error(s), {warnings} warning(s), {infos} info", file=sys.stderr
        )
    return 1 if errors or (strict and warnings) else 0


def main(
    argv: list[str] | None = None, current_spec: Callable[[Path], Spec] = build_current
) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--list-rules", action="store_true", help="print every rule and exit")
    sub = ap.add_subparsers(dest="cmd")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--root", help="repository root (default: found from this script)")
    common.add_argument("--json", action="store_true", help="print changes as JSON")
    common.add_argument("--strict", action="store_true", help="exit 1 on warnings too")
    p = sub.add_parser("check", parents=[common], help="the API vs the snapshot")
    p.add_argument("--baseline", help="an older snapshot: its breaks must be recorded")
    p.add_argument(
        "--baseline-changelog",
        help="docs/API_CHANGES.md as it was at the baseline: only lines added since count",
    )
    p = sub.add_parser("snapshot", parents=[common], help="write docs/openapi.json")
    p.add_argument(
        "--accept-breaking",
        metavar="REASON",
        help="write even with breaking changes and record them with this reason",
    )
    p.add_argument("--date", help="date for the changelog entry (default: today, UTC)")
    p = sub.add_parser("diff", parents=[common], help="compare two contracts")
    p.add_argument("old", nargs="?", help="older contract file")
    p.add_argument("new", nargs="?", help="newer contract file (default: the current API)")
    p.add_argument("--base", help="use docs/openapi.json at this git ref as the older one")
    args = ap.parse_args(argv)

    if args.list_rules:
        for code, (level, what, fix) in RULES.items():
            print(f"{code} {level:<8} {what}\n              fix: {fix}")
        return 0
    if not args.cmd:
        ap.print_usage(sys.stderr)
        return 2
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parents[4]

    def current() -> Spec:
        try:
            return current_spec(root)
        except ImportError as e:
            raise UsageError(
                f"cannot import the app ({e}); run inside the api container "
                "(make check-api) or with `uv run`"
            ) from e

    try:
        if args.cmd == "diff":
            if args.base:
                old = _git_snapshot(root, args.base)
            elif args.old:
                old = _load(Path(args.old))
            else:
                raise UsageError("diff needs OLD.json or --base REF")
            new = _load(Path(args.new)) if args.new else current()
            return _report(diff(old, new), args.json, args.strict)

        if (
            args.cmd == "snapshot"
            and args.accept_breaking is not None
            and not args.accept_breaking.strip()
        ):
            raise UsageError("--accept-breaking needs a reason")
        baseline = _load(Path(args.baseline)) if getattr(args, "baseline", None) else None
        now = current()
        snap_path = root / SNAPSHOT
        try:
            snap = _load(snap_path)
        except UsageError:
            snap = None

        if args.cmd == "check":
            if snap is None:
                return _report([_change("A100", SNAPSHOT)], args.json, args.strict)
            found = diff(snap, now)
            if dump(snap) != dump(now):
                detail = f"{len(found)} change(s)" if found else "descriptions or metadata"
                found.insert(0, _change("A101", SNAPSHOT, detail))
            if baseline is not None:
                log_path = root / CHANGELOG
                log = log_path.read_text(encoding="utf-8") if log_path.exists() else ""
                old_log = ""
                if args.baseline_changelog:
                    old_path = Path(args.baseline_changelog)
                    if not old_path.exists():
                        raise UsageError(f"{old_path} not found")
                    old_log = old_path.read_text(encoding="utf-8")
                else:
                    print(
                        "api_contract: no --baseline-changelog: any line in "
                        f"{CHANGELOG} counts as a record (make check-api passes both)",
                        file=sys.stderr,
                    )
                found += unrecorded(diff(baseline, now), log, old_log)
            return _report(found, args.json, args.strict)

        # snapshot
        found = diff(snap, now) if snap is not None else []
        breaking = [c for c in found if c.level == ERROR]
        if breaking and args.accept_breaking is None:
            _report(found, args.json, args.strict)
            print(
                "Not written: fix the breaking changes above, or record them with "
                '--accept-breaking "why".'
            )
            return 1
        snap_path.parent.mkdir(parents=True, exist_ok=True)
        snap_path.write_text(dump(now), encoding="utf-8")
        if breaking:
            today = datetime.now(timezone.utc).date()  # noqa: UP017 - no datetime.UTC in 3.9
            date = args.date or today.isoformat()
            _record(root, changelog_entry(breaking, args.accept_breaking.strip(), date))
        print(
            f"api_contract: wrote {SNAPSHOT} ({len(found)} change(s), "
            f"{len(breaking)} breaking recorded)",
            file=sys.stderr,
        )
        return 0
    except UsageError as e:
        print(f"api_contract: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
