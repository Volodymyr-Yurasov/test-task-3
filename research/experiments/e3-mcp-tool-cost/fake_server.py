"""A minimal MCP server (stdio, JSON-RPC 2.0) with a configurable number of tools.

No dependencies. It exists only to measure what MCP tool definitions cost in context, so the
tools look like a realistic DeskAPI server (names, descriptions, typed parameters) but return
fixed synthetic text. It never touches a real API or database.

    E3_TOOLS=40 python3 fake_server.py     # serve the first 40 tools

Tool list: 10 entities × 8 actions = 80 tools, ordered action-first, so the first 10 are all
`get_*`, the first 40 are get/list/search/update, and so on.
"""

import json
import os
import sys

ENTITIES = {
    "order": ("order", "order number such as DK-2088 or the numeric id"),
    "payment": ("payment", "payment id"),
    "refund": ("refund", "refund id"),
    "promo": ("promo code", "promo code, e.g. SPRING10"),
    "reservation": ("stock reservation", "reservation id"),
    "customer": ("customer", "customer id or email"),
    "product": ("product", "product SKU"),
    "report": ("sales report", "report name, e.g. daily-sales"),
    "audit_entry": ("audit log entry", "audit entry id"),
    "shipment": ("shipment", "shipment tracking number"),
}

ACTIONS = {
    "get": "Get one {noun} by its identifier and return all of its fields, including status, "
    "amounts in integer cents (EUR) and timestamps. Read-only.",
    "list": "List {noun}s, newest first, with optional filters. Returns at most `limit` items "
    "and a cursor for the next page. Read-only.",
    "search": "Search {noun}s by free text and structured filters. Use when the identifier is "
    "unknown. Returns matching items with a relevance score. Read-only.",
    "update": "Update editable fields of one {noun}. Only support and manager roles may call "
    "this; every change is written to the audit log. Supports a dry run.",
    "create": "Create a new {noun}. Validates input against DeskAPI business rules and returns "
    "the created item. Requires the manager role. Supports a dry run.",
    "delete": "Delete or void one {noun}. Irreversible: requires the manager role and an "
    "explicit confirmation token from a previous dry run.",
    "export": "Export {noun}s matching the filters as CSV. Large exports are paginated. "
    "Read-only; personal data is masked unless the caller is a manager.",
    "count": "Count {noun}s matching the filters, grouped by an optional field. Read-only and "
    "cheap; use it before listing when only a number is needed.",
}


def _schema(action: str, id_help: str) -> dict:
    props: dict = {}
    required: list[str] = []
    if action in ("get", "update", "delete"):
        props["id"] = {"type": "string", "description": f"The {id_help}."}
        required.append("id")
    if action in ("list", "search", "export", "count"):
        props["status"] = {
            "type": "string",
            "enum": ["any", "open", "completed", "cancelled"],
            "description": "Filter by status.",
        }
        props["created_from"] = {
            "type": "string",
            "format": "date",
            "description": "Only items created on or after this date (YYYY-MM-DD).",
        }
    if action in ("list", "search"):
        props["limit"] = {
            "type": "integer",
            "minimum": 1,
            "maximum": 100,
            "description": "Maximum number of items to return (default 20).",
        }
        props["cursor"] = {"type": "string", "description": "Cursor from a previous page."}
    if action == "search":
        props["query"] = {"type": "string", "description": "Free-text query."}
        required.append("query")
    if action == "count":
        props["group_by"] = {"type": "string", "description": "Optional field to group by."}
    if action in ("update", "create"):
        props["fields"] = {
            "type": "object",
            "description": "Fields to set. Unknown fields are rejected.",
            "additionalProperties": True,
        }
        required.append("fields")
    if action in ("update", "create", "delete"):
        props["dry_run"] = {
            "type": "boolean",
            "description": "If true, validate and preview the change without saving it.",
        }
    if action == "delete":
        props["confirmation_token"] = {
            "type": "string",
            "description": "Token returned by a dry run of the same call.",
        }
    return {"type": "object", "properties": props, "required": required}


ALL_TOOLS = [
    {
        "name": f"{action}_{entity}",
        "description": template.format(noun=noun),
        "inputSchema": _schema(action, id_help),
    }
    for action, template in ACTIONS.items()
    for entity, (noun, id_help) in ENTITIES.items()
]


def fake_result(name: str, args: dict) -> dict:
    """A plausible synthetic record, so the agent can finish the task. Not real data."""
    action, _, entity = name.partition("_")
    if action in ("get",):
        return {"id": args.get("id", "X-1"), "type": entity, "status": "completed",
                "amount_cents": 4990, "currency": "EUR", "created_at": "2026-11-02T10:15:00Z",
                "synthetic": True}  # fmt: skip
    if action in ("list", "search", "export"):
        status = args.get("status", "open")
        items = [
            {"id": f"{entity[:3].upper()}-{i}", "status": status, "created_at": f"2026-12-1{i}"}
            for i in range(1, 4)
        ]
        return {"items": items, "next_cursor": None, "synthetic": True}
    if action == "count":
        return {"count": 3, "synthetic": True}
    return {"ok": True, "dry_run": bool(args.get("dry_run")), "would_change": args.get("fields"),
            "id": args.get("id"), "synthetic": True}  # fmt: skip


def handle(msg: dict, tools: list[dict]) -> dict | None:
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:  # a notification, e.g. notifications/initialized
        return None
    if method == "initialize":
        result = {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "e3-fake-deskapi", "version": "1.0.0"},
        }
    elif method == "tools/list":
        result = {"tools": tools}
    elif method == "tools/call":
        params = msg.get("params", {})
        text = json.dumps(fake_result(params.get("name", ""), params.get("arguments") or {}))
        result = {"content": [{"type": "text", "text": text}], "isError": False}
    elif method == "ping":
        result = {}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "not found"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main() -> None:
    n = int(os.environ.get("E3_TOOLS", "40"))
    tools = ALL_TOOLS[:n]
    for line in sys.stdin:
        if not line.strip():
            continue
        reply = handle(json.loads(line), tools)
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
