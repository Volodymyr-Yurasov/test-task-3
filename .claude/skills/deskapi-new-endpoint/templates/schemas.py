"""TEMPLATE -> app/schemas/<area>.py. Example area: notes on an order. Rename Note/notes.

Input models reject unknown fields and bound every value; output models list exactly the
fields the API returns (response_model drops everything else).
"""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.types import DbSafeStr  # no NUL / lone surrogates: 422, not a DB error


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")  # a typo'd field is a 422, not silently dropped

    text: Annotated[DbSafeStr, Field(min_length=1, max_length=2000)]
    # Money: int cents with bounds, never float/Decimal (deskapi-money skill):
    # amount_cents: Annotated[int, Field(strict=True, ge=1, le=100_000_000)]


class NoteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # build from the ORM row

    id: int
    order_id: int
    text: str
    created_by_user_id: int
    created_at: datetime


class NoteList(BaseModel):
    items: list[NoteOut]
    next_cursor: str | None  # opaque; pass back as ?cursor= for the next page
