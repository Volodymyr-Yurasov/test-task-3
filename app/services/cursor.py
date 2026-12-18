"""Opaque keyset cursors: url-safe base64 (unpadded) of a small JSON object.

Two shapes: {"created_at", "id"} (lists sorted by time, e.g. orders) and {"id"} (lists sorted
by id, e.g. products). Cursors are not signed: forging one only moves the caller's position in
a list they may read anyway. Anything that does not decode to exactly the expected shape is
rejected with 400 `invalid_cursor`.
"""

import base64
import binascii
import json
from datetime import datetime
from typing import Any

from app.errors import APIError

MAX_CURSOR_LENGTH = 512
_MAX_ID = 2**63 - 1


def _encode(data: dict[str, Any]) -> str:
    raw = json.dumps(data, separators=(",", ":"))
    return base64.urlsafe_b64encode(raw.encode()).decode().rstrip("=")


def _invalid() -> APIError:
    return APIError(
        400,
        "invalid_cursor",
        "The pagination cursor is invalid.",
        hint="Pass next_cursor exactly as returned by the previous page, or omit it to start over.",
    )


def _decode(cursor: str, keys: set[str]) -> dict[str, Any]:
    """Decode to a dict with exactly `keys` and a valid BIGINT `id`, else raise ValueError."""
    if len(cursor) > MAX_CURSOR_LENGTH:
        raise ValueError("too long")
    raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
    # Re-encoding must give the same text: rejects stray characters base64 would skip.
    if base64.urlsafe_b64encode(raw).decode().rstrip("=") != cursor:
        raise ValueError("non-canonical base64")
    data = json.loads(raw)
    if not isinstance(data, dict) or set(data) != keys:
        raise ValueError("wrong keys")
    if type(data["id"]) is not int or not 1 <= data["id"] <= _MAX_ID:
        raise ValueError("bad id")
    return data


def encode_cursor(created_at: datetime, row_id: int) -> str:
    return _encode({"created_at": created_at.isoformat(), "id": row_id})


def decode_cursor(cursor: str) -> tuple[datetime, int]:
    try:
        data = _decode(cursor, {"created_at", "id"})
        if not isinstance(data["created_at"], str):
            raise ValueError("wrong type")
        created_at = datetime.fromisoformat(data["created_at"])
        if created_at.tzinfo is None:
            raise ValueError("naive datetime")
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise _invalid() from exc
    return created_at, data["id"]


def encode_id_cursor(row_id: int) -> str:
    return _encode({"id": row_id})


def decode_id_cursor(cursor: str) -> int:
    try:
        return _decode(cursor, {"id"})["id"]
    except (ValueError, binascii.Error, UnicodeDecodeError) as exc:
        raise _invalid() from exc
