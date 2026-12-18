"""Reusable constrained types for request input."""

from typing import Annotated

from pydantic import AfterValidator


def _db_safe(value: str) -> str:
    if "\x00" in value:
        raise ValueError("must not contain NUL (0x00) characters")
    if any("\ud800" <= ch <= "\udfff" for ch in value):
        raise ValueError("must not contain lone UTF-16 surrogates (invalid Unicode)")
    return value


# Text PostgreSQL can store: no NUL bytes, no lone surrogates (not encodable as UTF-8).
# Rejected as a 422 before they reach the DB.
DbSafeStr = Annotated[str, AfterValidator(_db_safe)]
