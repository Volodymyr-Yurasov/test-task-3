"""Tests for api_contract.py. The diff works on plain dicts: no app, no database, no network."""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("api_contract", HERE / "api_contract.py")
ac = importlib.util.module_from_spec(spec)
sys.modules["api_contract"] = ac
spec.loader.exec_module(ac)


# --- a small contract in the shape FastAPI produces ---------------------------------------


def base_spec() -> dict:
    return {
        "openapi": "3.1.0",
        "info": {"title": "DeskAPI", "version": "0.1.0"},
        "paths": {
            "/api/v1/orders": {
                "post": {
                    "x-deskapi-roles": ["manager", "support"],
                    "parameters": [],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/OrderCreate"}
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "Successful Response",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/OrderOut"}
                                }
                            },
                        },
                        "409": {"description": "promo_code_inactive, insufficient_stock"},
                        "422": {"description": "Validation Error"},
                    },
                },
                "get": {
                    "x-deskapi-roles": ["analyst", "manager", "support"],
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "required": False,
                            "schema": {
                                "type": "integer",
                                "minimum": 1,
                                "maximum": 100,
                                "default": 50,
                            },
                        },
                        {
                            "name": "status",
                            "in": "query",
                            "required": False,
                            "schema": {
                                "anyOf": [{"$ref": "#/components/schemas/Status"}, {"type": "null"}]
                            },
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Successful Response",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "array",
                                        "items": {"$ref": "#/components/schemas/OrderOut"},
                                    }
                                }
                            },
                        }
                    },
                },
            },
            "/api/v1/orders/{order_id}": {
                "get": {
                    "x-deskapi-roles": ["analyst", "manager", "support"],
                    "parameters": [
                        {
                            "name": "order_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "integer", "minimum": 1},
                        },
                        {
                            "name": "Idempotency-Key",
                            "in": "header",
                            "required": False,
                            "schema": {"type": "string", "maxLength": 255},
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Successful Response",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/OrderOut"}
                                }
                            },
                        },
                        "404": {"description": "order_not_found"},
                    },
                }
            },
        },
        "components": {
            "schemas": {
                "Status": {"type": "string", "enum": ["new", "paid", "refunded"]},
                "OrderCreate": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["customer_email", "items"],
                    "properties": {
                        "customer_email": {"type": "string", "maxLength": 320},
                        "comment": {
                            "anyOf": [{"type": "string", "maxLength": 5000}, {"type": "null"}]
                        },
                        "items": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 50,
                            "items": {"$ref": "#/components/schemas/ItemIn"},
                        },
                        "priority": {"type": "string", "enum": ["low", "high"], "default": "low"},
                    },
                },
                "ItemIn": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["product_id"],
                    "properties": {
                        "product_id": {"type": "integer", "minimum": 1},
                        "quantity": {"type": "integer", "minimum": 1, "maximum": 100, "default": 1},
                    },
                },
                "OrderOut": {
                    "type": "object",
                    "required": ["id", "number", "status", "total_cents"],
                    "properties": {
                        "id": {"type": "integer"},
                        "number": {"type": "string"},
                        "status": {"$ref": "#/components/schemas/Status"},
                        "total_cents": {"type": "integer"},
                        "paid_at": {
                            "anyOf": [{"type": "string", "format": "date-time"}, {"type": "null"}]
                        },
                        "lines": {
                            "type": "array",
                            "items": {"$ref": "#/components/schemas/LineOut"},
                        },
                    },
                },
                "LineOut": {
                    "type": "object",
                    "properties": {
                        "sku": {"type": "string"},
                        "parent": {
                            "anyOf": [{"$ref": "#/components/schemas/LineOut"}, {"type": "null"}]
                        },
                    },
                },
            }
        },
    }


def changes(old: dict, new: dict) -> list[ac.Change]:
    return ac.diff(old, new)


def codes(found: list[ac.Change], level: str | None = None) -> list[str]:
    return sorted(c.code for c in found if level is None or c.level == level)


def schemas(s: dict) -> dict:
    return s["components"]["schemas"]


@pytest.fixture
def old() -> dict:
    return base_spec()


@pytest.fixture
def new() -> dict:
    return base_spec()


# --- identical, informational ------------------------------------------------------------


def test_identical_specs_have_no_changes(old, new):
    assert changes(old, new) == []


def test_description_and_title_changes_are_not_breaking(old, new):
    new["paths"]["/api/v1/orders"]["post"]["description"] = "New words"
    schemas(new)["OrderOut"]["properties"]["number"]["title"] = "Order number"
    new["info"]["version"] = "0.2.0"
    assert codes(changes(old, new), ac.ERROR) == []


def test_added_operation_is_info(old, new):
    new["paths"]["/api/v1/notes"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    found = changes(old, new)
    assert codes(found) == ["A111"]
    assert found[0].level == ac.INFO


def test_added_optional_request_field_and_response_field_are_info(old, new):
    schemas(new)["OrderCreate"]["properties"]["tag"] = {"type": "string"}
    schemas(new)["OrderOut"]["properties"]["tag"] = {"type": "string"}
    assert codes(changes(old, new)) == ["A136", "A145", "A145", "A145"]  # OrderOut: 3 operations
    assert codes(changes(old, new), ac.ERROR) == []


def test_ref_cycle_does_not_recurse_forever(old, new):
    schemas(new)["LineOut"]["properties"]["sku"] = {"type": "integer"}
    found = changes(old, new)
    assert "A142" in codes(found, ac.ERROR)


# --- operations ---------------------------------------------------------------------------


def test_removed_operation_is_error(old, new):
    del new["paths"]["/api/v1/orders"]["get"]
    found = changes(old, new)
    assert codes(found) == ["A110"]
    assert found[0].key == "A110 GET /api/v1/orders"


def test_renamed_path_parameter_is_the_same_operation(old, new):
    paths = new["paths"]
    paths["/api/v1/orders/{id}"] = paths.pop("/api/v1/orders/{order_id}")
    paths["/api/v1/orders/{id}"]["get"]["parameters"][0]["name"] = "id"
    assert codes(changes(old, new), ac.ERROR) == []


def test_success_status_changed_is_error(old, new):
    responses = new["paths"]["/api/v1/orders"]["post"]["responses"]
    responses["200"] = responses.pop("201")
    assert "A112" in codes(changes(old, new), ac.ERROR)


def test_deprecated_is_info(old, new):
    new["paths"]["/api/v1/orders"]["get"]["deprecated"] = True
    assert codes(changes(old, new)) == ["A113"]


# --- parameters ---------------------------------------------------------------------------


def _params(s: dict, path="/api/v1/orders", method="get") -> list[dict]:
    return s["paths"][path][method]["parameters"]


def test_new_required_parameter_is_error_optional_is_info(old, new):
    _params(new).append(
        {"name": "q", "in": "query", "required": True, "schema": {"type": "string"}}
    )
    _params(new).append(
        {"name": "r", "in": "query", "required": False, "schema": {"type": "string"}}
    )
    assert codes(changes(old, new)) == ["A120", "A127"]


def test_parameter_became_required_is_error(old, new):
    _params(new)[0]["required"] = True
    assert codes(changes(old, new)) == ["A121"]


def test_removed_parameter_is_warning(old, new):
    del _params(new)[0]
    found = changes(old, new)
    assert codes(found) == ["A122"]
    assert found[0].level == ac.WARNING


def test_parameter_type_changed_is_error(old, new):
    _params(new)[0]["schema"]["type"] = "string"
    assert codes(changes(old, new)) == ["A123"]


def test_parameter_integer_to_number_is_loosening(old, new):
    _params(new)[0]["schema"]["type"] = "number"
    assert codes(changes(old, new), ac.ERROR) == []


@pytest.mark.parametrize(
    ("key", "value", "breaking"),
    [("maximum", 50, True), ("maximum", 500, False), ("minimum", 5, True), ("minimum", 0, False)],
)
def test_parameter_bounds(old, new, key, value, breaking):
    _params(new)[0]["schema"][key] = value
    found = codes(changes(old, new), ac.ERROR)
    assert found == (["A124"] if breaking else [])


def test_parameter_enum_value_removed_is_error_added_is_fine(old, new):
    schemas(new)["Status"]["enum"] = ["new", "paid"]
    # Status is a query enum and a response enum: removal breaks the query parameter only.
    assert codes(changes(old, new), ac.ERROR) == ["A125"]
    newer = base_spec()
    schemas(newer)["Status"]["enum"].append("cancelled")
    assert codes(changes(old, newer), ac.ERROR) == []


def test_parameter_default_changed_is_warning(old, new):
    _params(new)[0]["schema"]["default"] = 20
    assert codes(changes(old, new), ac.WARNING) == ["A126"]


def test_header_names_are_case_insensitive(old, new):
    _params(new, "/api/v1/orders/{order_id}")[1]["name"] = "idempotency-key"
    assert changes(old, new) == []


# --- request body -------------------------------------------------------------------------


def test_request_field_removed_is_error(old, new):
    del schemas(new)["OrderCreate"]["properties"]["comment"]
    found = changes(old, new)
    assert codes(found) == ["A131"]
    assert found[0].key == "A131 POST /api/v1/orders body .comment"


def test_request_field_added_required_is_error(old, new):
    schemas(new)["OrderCreate"]["properties"]["source"] = {"type": "string"}
    schemas(new)["OrderCreate"]["required"].append("source")
    assert codes(changes(old, new)) == ["A132"]


def test_request_field_became_required_is_error(old, new):
    schemas(new)["OrderCreate"]["required"].append("comment")
    assert codes(changes(old, new)) == ["A132"]


def test_request_field_became_optional_is_info(old, new):
    schemas(new)["OrderCreate"]["required"].remove("customer_email")
    assert codes(changes(old, new), ac.ERROR) == []


def test_nested_request_field_location(old, new):
    schemas(new)["ItemIn"]["properties"]["quantity"]["maximum"] = 10
    found = changes(old, new)
    assert codes(found) == ["A134"]
    assert found[0].key == "A134 POST /api/v1/orders body .items[].quantity"
    assert "maximum 100 -> 10" in found[0].message


def test_request_type_changed_is_error(old, new):
    schemas(new)["ItemIn"]["properties"]["product_id"]["type"] = "string"
    assert codes(changes(old, new)) == ["A133"]


def test_request_null_removed_is_tightening(old, new):
    schemas(new)["OrderCreate"]["properties"]["comment"] = {"type": "string", "maxLength": 5000}
    assert codes(changes(old, new)) == ["A133"]


def test_request_null_added_is_fine(old, new):
    schemas(new)["OrderCreate"]["properties"]["customer_email"] = {
        "anyOf": [{"type": "string", "maxLength": 320}, {"type": "null"}]
    }
    assert codes(changes(old, new), ac.ERROR) == []


@pytest.mark.parametrize(
    ("field", "key", "value"),
    [
        ("customer_email", "maxLength", 100),
        ("items", "maxItems", 10),
        ("items", "minItems", 2),
        ("customer_email", "pattern", "^[a-z@.]+$"),
    ],
)
def test_request_constraints_tightened(old, new, field, key, value):
    schemas(new)["OrderCreate"]["properties"][field][key] = value
    assert codes(changes(old, new)) == ["A134"]


def test_request_constraint_loosened_is_fine(old, new):
    schemas(new)["OrderCreate"]["properties"]["customer_email"]["maxLength"] = 1000
    del schemas(new)["OrderCreate"]["properties"]["items"]["maxItems"]
    assert codes(changes(old, new), ac.ERROR) == []


def test_request_extra_forbid_added_is_tightening(old, new):
    old_spec = copy.deepcopy(old)
    del schemas(old_spec)["ItemIn"]["additionalProperties"]
    assert codes(changes(old_spec, new)) == ["A134"]


def test_request_enum_value_removed_is_error(old, new):
    schemas(new)["OrderCreate"]["properties"]["priority"]["enum"] = ["high"]
    assert codes(changes(old, new), ac.ERROR) == ["A135"]


def test_request_default_changed_is_warning(old, new):
    schemas(new)["OrderCreate"]["properties"]["priority"]["default"] = "high"
    assert codes(changes(old, new)) == ["A126"]


def test_request_body_became_required_is_error(old, new):
    old["paths"]["/api/v1/orders"]["post"]["requestBody"]["required"] = False
    assert codes(changes(old, new)) == ["A130"]


def test_request_body_added_to_operation_without_one_is_error(old, new):
    new["paths"]["/api/v1/orders/{order_id}"]["get"]["requestBody"] = {
        "required": True,
        "content": {"application/json": {"schema": {"type": "object"}}},
    }
    assert codes(changes(old, new)) == ["A130"]


# --- responses ----------------------------------------------------------------------------


def test_response_field_removed_is_error_for_each_operation(old, new):
    del schemas(new)["OrderOut"]["properties"]["number"]
    found = changes(old, new)
    assert codes(found) == ["A140", "A140", "A140"]
    keys = sorted(c.key for c in found)
    assert "A140 GET /api/v1/orders 200 [].number" in keys
    assert "A140 GET /api/v1/orders/{order_id} 200 .number" in keys


def test_response_field_becomes_nullable_is_error(old, new):
    schemas(new)["OrderOut"]["properties"]["total_cents"] = {
        "anyOf": [{"type": "integer"}, {"type": "null"}]
    }
    assert codes(changes(old, new)) == ["A141", "A141", "A141"]


def test_response_type_changed_is_error(old, new):
    schemas(new)["OrderOut"]["properties"]["total_cents"] = {"type": "string"}
    assert set(codes(changes(old, new))) == {"A142"}


def test_response_integer_to_number_is_error_number_to_integer_is_fine(old, new):
    schemas(new)["OrderOut"]["properties"]["total_cents"] = {"type": "number"}
    assert set(codes(changes(old, new))) == {"A142"}
    older = base_spec()
    schemas(older)["OrderOut"]["properties"]["total_cents"] = {"type": "number"}
    assert codes(changes(older, base_spec()), ac.ERROR) == []


def test_response_enum_value_added_is_warning(old, new):
    schemas(new)["Status"]["enum"].append("cancelled")
    found = changes(old, new)
    assert set(codes(found, ac.WARNING)) == {"A143"}
    assert codes(found, ac.ERROR) == []


def test_response_required_list_is_ignored(old, new):
    # FastAPI always serialises every field; `required` in an output schema says nothing.
    schemas(new)["OrderOut"]["required"] = ["id"]
    assert changes(old, new) == []


def test_response_schema_removed_is_error(old, new):
    del new["paths"]["/api/v1/orders/{order_id}"]["get"]["responses"]["200"]["content"]
    assert codes(changes(old, new)) == ["A144"]


def test_response_content_type_changed_is_error(old, new):
    resp = new["paths"]["/api/v1/orders/{order_id}"]["get"]["responses"]["200"]
    resp["content"] = {"text/csv": resp["content"]["application/json"]}
    assert codes(changes(old, new)) == ["A144"]


# --- roles and error codes ----------------------------------------------------------------


def test_role_removed_is_error(old, new):
    new["paths"]["/api/v1/orders"]["post"]["x-deskapi-roles"] = ["manager"]
    found = changes(old, new)
    assert codes(found) == ["A150"]
    assert "support" in found[0].message


def test_role_added_is_warning(old, new):
    new["paths"]["/api/v1/orders"]["post"]["x-deskapi-roles"] = ["analyst", "manager", "support"]
    assert codes(changes(old, new), ac.WARNING) == ["A151"]


def test_error_code_removed_is_warning_added_is_info(old, new):
    responses = new["paths"]["/api/v1/orders"]["post"]["responses"]
    responses["409"]["description"] = "insufficient_stock, promo_code_expired"
    found = changes(old, new)
    assert codes(found) == ["A160", "A161"]
    assert {c.code: c.level for c in found} == {"A160": ac.WARNING, "A161": ac.INFO}


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("order_not_found", {"order_not_found"}),
        ("forbidden / refund_limit_exceeded", {"forbidden", "refund_limit_exceeded"}),
        (
            "item_not_in_order, refund_quantity_exceeds_remaining, ...",
            {"item_not_in_order", "refund_quantity_exceeds_remaining"},
        ),
        ("Validation Error", set()),
        ("not active", set()),
        ("", set()),
    ],
)
def test_error_codes_from_description(description, expected):
    assert ac.error_codes(description) == expected


# --- recording accepted breaks ------------------------------------------------------------


def test_unrecorded_breaks(old, new):
    del schemas(new)["OrderCreate"]["properties"]["comment"]
    del new["paths"]["/api/v1/orders"]["get"]
    found = changes(old, new)
    log = "## 2026-12-01: drop comment\n\n- `A131 POST /api/v1/orders body .comment`: ...\n"
    missing = ac.unrecorded(found, log)
    assert [m.code for m in missing] == ["A170"]
    assert "A110 GET /api/v1/orders" in missing[0].message


def test_changelog_entry_lists_keys():
    found = [
        ac.Change("A131", ac.ERROR, "POST /api/v1/orders body .comment", "request field removed")
    ]
    text = ac.changelog_entry(found, "drop comment", "2026-12-01")
    assert text.startswith("## 2026-12-01: drop comment\n")
    assert "- `A131 POST /api/v1/orders body .comment`: request field removed" in text


# --- roles from the permission matrix ----------------------------------------------------


MATRIX_SRC = """
ALL = frozenset({"manager", "support", "analyst"})
STAFF = frozenset({"manager", "support"})
MATRIX = [
    Call("GET", "/api/v1/orders", ALL, 200, _static("/api/v1/orders")),
    Call(
        "POST",
        "/api/v1/orders",
        STAFF,
        201,
        _new_order,
    ),  # fmt: skip
    Call("POST", "/api/v1/promo-codes", frozenset({"manager"}), 201, _new_promo),
]
"""


def test_roles_from_matrix():
    roles = ac.roles_from_matrix(MATRIX_SRC)
    assert roles == {
        ("GET", "/api/v1/orders"): ["analyst", "manager", "support"],
        ("POST", "/api/v1/orders"): ["manager", "support"],
        ("POST", "/api/v1/promo-codes"): ["manager"],
    }


def test_add_roles_marks_unknown_routes_none():
    spec_ = {"paths": {"/health": {"get": {}}, "/api/v1/x": {"get": {}, "post": {}}}}
    ac.add_roles(spec_, {("GET", "/api/v1/x"): ["manager"]})
    assert spec_["paths"]["/api/v1/x"]["get"]["x-deskapi-roles"] == ["manager"]
    assert spec_["paths"]["/api/v1/x"]["post"]["x-deskapi-roles"] is None
    assert "x-deskapi-roles" not in spec_["paths"]["/health"]["get"]


# --- the command line on files ------------------------------------------------------------


def _write(path: Path, data: dict) -> Path:
    path.write_text(ac.dump(data))
    return path


def test_dump_is_stable(old):
    shuffled = json.loads(json.dumps(old))
    shuffled["paths"] = dict(reversed(list(shuffled["paths"].items())))
    assert ac.dump(old) == ac.dump(shuffled)
    assert ac.dump(old).endswith("}\n")


def test_cli_diff_files_exit_codes(tmp_path, old, new, capsys):
    a = _write(tmp_path / "a.json", old)
    assert ac.main(["diff", str(a), str(a)]) == 0
    del schemas(new)["OrderOut"]["properties"]["number"]
    b = _write(tmp_path / "b.json", new)
    assert ac.main(["diff", str(a), str(b)]) == 1
    out = capsys.readouterr().out
    assert "A140 error" in out and "fix:" in out


def test_cli_diff_json(tmp_path, old, new, capsys):
    new["paths"]["/api/v1/notes"] = {"get": {"responses": {}}}
    a, b = _write(tmp_path / "a.json", old), _write(tmp_path / "b.json", new)
    assert ac.main(["diff", "--json", str(a), str(b)]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data[0]["code"] == "A111" and data[0]["key"] == "A111 GET /api/v1/notes"


def test_cli_strict_fails_on_warning(tmp_path, old, new):
    schemas(new)["Status"]["enum"].append("cancelled")
    a, b = _write(tmp_path / "a.json", old), _write(tmp_path / "b.json", new)
    assert ac.main(["diff", str(a), str(b)]) == 0
    assert ac.main(["diff", "--strict", str(a), str(b)]) == 1


def test_cli_usage_errors(tmp_path, capsys):
    assert ac.main(["diff", str(tmp_path / "missing.json"), str(tmp_path / "x.json")]) == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert ac.main(["diff", str(bad), str(bad)]) == 2


def test_cli_list_rules(capsys):
    assert ac.main(["--list-rules"]) == 0
    out = capsys.readouterr().out
    for code in ("A100", "A110", "A131", "A140", "A150", "A170"):
        assert code in out


# --- check / snapshot with an injected current spec -------------------------------------


@pytest.fixture
def repo(tmp_path, old):
    (tmp_path / "docs").mkdir()
    _write(tmp_path / "docs" / "openapi.json", old)
    return tmp_path


def run(repo: Path, args: list[str], current: dict) -> int:
    return ac.main([*args, "--root", str(repo)], current_spec=lambda root: current)


def test_check_clean(repo, old):
    assert run(repo, ["check"], copy.deepcopy(old)) == 0


def test_check_missing_snapshot(tmp_path, old, capsys):
    (tmp_path / "docs").mkdir()
    assert run(tmp_path, ["check"], old) == 1
    assert "A100" in capsys.readouterr().out


def test_check_stale_snapshot_without_breaks(repo, new, capsys):
    new["paths"]["/api/v1/orders"]["get"]["description"] = "changed"
    assert run(repo, ["check"], new) == 1
    out = capsys.readouterr().out
    assert "A101" in out and "A1" in out


def test_check_breaking_change_lists_it(repo, new, capsys):
    del schemas(new)["OrderOut"]["properties"]["number"]
    assert run(repo, ["check"], new) == 1
    out = capsys.readouterr().out
    assert "A140" in out and "A101" in out


def test_snapshot_writes_when_not_breaking(repo, new):
    new["paths"]["/api/v1/notes"] = {"get": {"responses": {}}}
    assert run(repo, ["snapshot"], new) == 0
    assert json.loads((repo / "docs" / "openapi.json").read_text()) == new
    assert not (repo / "docs" / "API_CHANGES.md").exists()
    assert run(repo, ["check"], new) == 0


def test_snapshot_refuses_breaking_without_reason(repo, old, new, capsys):
    del schemas(new)["OrderOut"]["properties"]["number"]
    assert run(repo, ["snapshot"], new) == 1
    assert json.loads((repo / "docs" / "openapi.json").read_text()) == old
    assert "--accept-breaking" in capsys.readouterr().out


def test_snapshot_accepts_breaking_with_reason_and_records_it(repo, old, new):
    del schemas(new)["OrderOut"]["properties"]["number"]
    args = ["snapshot", "--accept-breaking", "number moved to /receipt", "--date", "2026-12-01"]
    assert run(repo, args, new) == 0
    log = (repo / "docs" / "API_CHANGES.md").read_text()
    assert "## 2026-12-01: number moved to /receipt" in log
    assert "`A140 GET /api/v1/orders/{order_id} 200 .number`" in log
    # Check against the older snapshot: every break is recorded, so it passes.
    base = _write(repo / "base.json", old)
    assert run(repo, ["check", "--baseline", str(base)], new) == 0


def test_snapshot_appends_to_existing_changelog(repo, new):
    (repo / "docs" / "API_CHANGES.md").write_text("# API changes\n\n## 2026-01-01: older\n")
    del schemas(new)["OrderOut"]["properties"]["number"]
    run(repo, ["snapshot", "--accept-breaking", "why", "--date", "2026-12-01"], new)
    log = (repo / "docs" / "API_CHANGES.md").read_text()
    assert log.index("2026-12-01") < log.index("2026-01-01")  # newest first


def test_snapshot_reason_must_not_be_blank(repo, new):
    del schemas(new)["OrderOut"]["properties"]["number"]
    assert run(repo, ["snapshot", "--accept-breaking", "  "], new) == 2


def test_check_baseline_catches_unrecorded_break(repo, old, new, capsys):
    # Someone edited the snapshot by hand: snapshot == current, but the base commit differs.
    del schemas(new)["OrderOut"]["properties"]["number"]
    _write(repo / "docs" / "openapi.json", new)
    base = _write(repo / "base.json", old)
    assert run(repo, ["check"], new) == 0
    assert run(repo, ["check", "--baseline", str(base)], new) == 1
    assert "A170" in capsys.readouterr().out


def test_check_baseline_missing_file_is_usage_error(repo, old):
    assert run(repo, ["check", "--baseline", str(repo / "nope.json")], old) == 2


# --- the real app (only where FastAPI and the app import) --------------------------------


def _app_available() -> bool:
    root = HERE.parents[3]
    return (root / "app" / "main.py").exists() and importlib.util.find_spec("fastapi") is not None


@pytest.mark.skipif(not _app_available(), reason="FastAPI / the app is not importable here")
def test_real_spec_is_deterministic_and_has_roles():
    root = HERE.parents[3]
    first, second = ac.build_current(root), ac.build_current(root)
    assert ac.dump(first) == ac.dump(second)
    op = first["paths"]["/api/v1/promo-codes"]["post"]
    assert op["x-deskapi-roles"] == ["manager"]
    for path, ops in first["paths"].items():
        if path.startswith("/api/v1"):
            for op in ops.values():
                assert op["x-deskapi-roles"], path


# --- review round 1: unions of objects, dict values, const, open models, key reuse -------


def _add_union_models(s: dict) -> None:
    schemas(s)["CardIn"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"last4": {"type": "string"}},
    }
    schemas(s)["IbanIn"] = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"iban": {"type": "string"}},
    }
    schemas(s)["OrderCreate"]["properties"]["target"] = {
        "anyOf": [
            {"$ref": "#/components/schemas/CardIn"},
            {"$ref": "#/components/schemas/IbanIn"},
            {"type": "null"},
        ]
    }
    schemas(s)["OrderOut"]["properties"]["target"] = copy.deepcopy(
        schemas(s)["OrderCreate"]["properties"]["target"]
    )


def test_request_union_member_removed_is_error(old, new):
    _add_union_models(old)
    _add_union_models(new)
    schemas(new)["OrderCreate"]["properties"]["target"]["anyOf"].pop(1)  # IbanIn
    found = changes(old, new)
    assert codes(found, ac.ERROR) == ["A133"]
    assert "IbanIn" in found[0].message


def test_union_member_field_changes_are_compared_member_by_member(old, new):
    _add_union_models(old)
    _add_union_models(new)
    schemas(new)["IbanIn"]["properties"]["bic"] = {"type": "string"}  # optional field added
    found = changes(old, new)
    assert codes(found, ac.ERROR) == []
    assert "A136" in codes(found) and "A145" in codes(found)
    schemas(new)["IbanIn"]["properties"]["iban"] = {"type": "integer"}
    assert {"A133", "A142"} <= set(codes(changes(old, new), ac.ERROR))


def test_response_union_gains_a_member_is_error(old, new):
    _add_union_models(old)
    _add_union_models(new)
    schemas(new)["WalletIn"] = {"type": "object", "properties": {"id": {"type": "string"}}}
    schemas(new)["OrderOut"]["properties"]["target"]["anyOf"].insert(
        0, {"$ref": "#/components/schemas/WalletIn"}
    )
    found = [c for c in changes(old, new) if c.level == ac.ERROR]
    assert set(codes(found)) == {"A142"}
    assert "WalletIn" in found[0].message


def test_dict_values_are_compared(old, new):
    schemas(old)["OrderCreate"]["properties"]["tags"] = {
        "type": "object",
        "additionalProperties": {"type": "integer"},
    }
    schemas(old)["OrderOut"]["properties"]["tags"] = copy.deepcopy(
        schemas(old)["OrderCreate"]["properties"]["tags"]
    )
    new = copy.deepcopy(old)
    schemas(new)["OrderCreate"]["properties"]["tags"]["additionalProperties"] = {"type": "string"}
    schemas(new)["OrderOut"]["properties"]["tags"]["additionalProperties"] = {"type": "string"}
    found = changes(old, new)
    assert "A133 POST /api/v1/orders body .tags{}" in [c.key for c in found]
    assert "A142 GET /api/v1/orders/{order_id} 200 .tags{}" in [c.key for c in found]


def test_const_is_an_enum_of_one(old, new):
    schemas(old)["OrderOut"]["properties"]["kind"] = {"type": "string", "const": "sale"}
    schemas(new)["OrderOut"]["properties"]["kind"] = {"type": "string", "enum": ["sale", "gift"]}
    assert set(codes(changes(old, new))) == {"A143"}
    _params(new)[1]["schema"] = {"anyOf": [{"type": "string", "const": "paid"}, {"type": "null"}]}
    found = [c for c in changes(old, new) if c.code.startswith("A12")]
    assert codes(found) == ["A125"]


def test_request_field_removed_from_open_model_is_warning(old, new):
    del schemas(old)["OrderCreate"]["additionalProperties"]
    del schemas(new)["OrderCreate"]["additionalProperties"]
    del schemas(new)["OrderCreate"]["properties"]["comment"]
    found = changes(old, new)
    assert codes(found) == ["A138"]
    assert found[0].level == ac.WARNING


def test_recorded_key_does_not_cover_a_later_break_at_the_same_place():
    first = ac.Change("A134", ac.ERROR, "POST /x body .n", "maximum 1440 -> 60")
    log = ac.changelog_entry([first], "shorter ttl", "2026-12-01")
    later = ac.Change("A134", ac.ERROR, "POST /x body .n", "maximum 60 -> 30")
    # The baseline changelog already had the entry: only newly added lines count.
    assert [m.code for m in ac.unrecorded([later], log, old_changelog=log)] == ["A170"]
    newer = log + "\n" + ac.changelog_entry([later], "even shorter", "2026-12-02")
    assert ac.unrecorded([later], newer, old_changelog=log) == []


def test_check_baseline_changelog_option(repo, old, new, capsys):
    del schemas(new)["OrderOut"]["properties"]["number"]
    base = _write(repo / "base.json", old)
    entry = "- `A140 GET /api/v1/orders/{order_id} 200 .number`: old entry\n"
    (repo / "docs" / "API_CHANGES.md").write_text(entry)
    old_log = repo / "base-changes.md"
    old_log.write_text(entry)
    _write(repo / "docs" / "openapi.json", new)
    args = ["check", "--baseline", str(base), "--baseline-changelog", str(old_log)]
    assert run(repo, args, new) == 1
    assert "A170" in capsys.readouterr().out
    missing = ["check", "--baseline", str(base), "--baseline-changelog", str(repo / "no.md")]
    assert run(repo, missing, new) == 2


def _git(cwd: Path, *args: str) -> None:
    import subprocess

    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.mark.skipif(__import__("shutil").which("git") is None, reason="git not installed")
def test_diff_base_reads_the_snapshot_at_a_git_ref(repo, old, new, capsys):
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    del schemas(new)["OrderOut"]["properties"]["number"]
    assert run(repo, ["diff", "--base", "HEAD"], new) == 1
    assert "A140" in capsys.readouterr().out
    assert run(repo, ["diff", "--base", "no-such-ref"], new) == 2


# --- real Pydantic / FastAPI shapes (where FastAPI is installed) -------------------------


def _fastapi_spec(build) -> dict:
    from fastapi import FastAPI

    app = FastAPI()
    build(app)
    return json.loads(json.dumps(app.openapi()))


@pytest.mark.skipif(importlib.util.find_spec("fastapi") is None, reason="FastAPI not installed")
def test_real_pydantic_shapes():
    from typing import Literal

    from pydantic import ConfigDict, Field, create_model

    def version(kinds, limit, extra_field):
        fields = {"qty": (int, Field(1, ge=1, le=limit))}
        if extra_field:
            fields["note"] = (str | None, None)
        body_model = create_model("In", __config__=ConfigDict(extra="forbid"), **fields)
        out_model = create_model("Out", state=(kinds, ...))

        def create(body):  # pragma: no cover - never called
            raise NotImplementedError

        create.__annotations__ = {"body": body_model}  # this module uses string annotations

        def build(app):
            app.post("/api/v1/things", response_model=out_model)(create)

        return _fastapi_spec(build)

    old = version(Literal["open"], 100, True)
    new = version(Literal["open", "closed"], 10, False)
    found = {c.code for c in ac.diff(old, new)}
    assert {"A143", "A134", "A131"} <= found
    assert ac.diff(old, version(Literal["open"], 100, True)) == []


def test_snapshot_default_date_is_today_iso(repo, new):
    from datetime import datetime, timezone

    del schemas(new)["OrderOut"]["properties"]["number"]
    assert run(repo, ["snapshot", "--accept-breaking", "why"], new) == 0
    today = datetime.now(timezone.utc).date().isoformat()  # noqa: UP017
    assert f"## {today}: why" in (repo / "docs" / "API_CHANGES.md").read_text()


def test_untyped_dict_to_typed_dict(old, new):
    schemas(old)["OrderCreate"]["properties"]["meta"] = {
        "type": "object",
        "additionalProperties": True,
    }
    schemas(old)["OrderOut"]["properties"]["meta"] = {
        "type": "object",
        "additionalProperties": {"type": "integer"},
    }
    schemas(new)["OrderCreate"]["properties"]["meta"] = {
        "type": "object",
        "additionalProperties": {"type": "integer"},
    }
    schemas(new)["OrderOut"]["properties"]["meta"] = {"type": "object"}
    keys = [c.key for c in changes(old, new) if c.level == ac.ERROR]
    assert "A133 POST /api/v1/orders body .meta{}" in keys
    assert "A142 GET /api/v1/orders/{order_id} 200 .meta{}" in keys
