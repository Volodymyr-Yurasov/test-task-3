import re
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.enums import PromoKind
from app.models.promo_code import CODE_PATTERN
from app.schemas.types import DbSafeStr

_CODE_RE = re.compile(CODE_PATTERN)
MAX_PROMO_AMOUNT_CENTS = 100_000_000  # 1,000,000.00 EUR: far below BIGINT, blocks typos
StrictInt = Annotated[int, Field(strict=True)]
# Same window as the date query parameters; outside it PostgreSQL could store a timestamp
# (BC / year 10000) that psycopg cannot read back.
MIN_PROMO_TIME = datetime(2000, 1, 1, tzinfo=UTC)
MAX_PROMO_TIME = datetime(2101, 1, 1, tzinfo=UTC)  # exclusive


class PromoCodeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Annotated[DbSafeStr, Field(max_length=64)]
    kind: PromoKind
    percent_bp: Annotated[StrictInt | None, Field(ge=1, le=10_000)] = None
    amount_cents: Annotated[StrictInt | None, Field(ge=1, le=MAX_PROMO_AMOUNT_CENTS)] = None
    min_order_cents: Annotated[StrictInt, Field(ge=0, le=MAX_PROMO_AMOUNT_CENTS)] = 0
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None
    max_uses: Annotated[StrictInt | None, Field(ge=1, le=1_000_000)] = None

    @field_validator("code")
    @classmethod
    def _code(cls, v: str) -> str:
        if not v.isascii():  # before upper(): 'ﬀ'.upper() == 'FF'
            raise ValueError("must be 3-32 characters: letters A-Z, digits, '_' or '-'")
        v = v.strip().upper()
        if not _CODE_RE.fullmatch(v):
            raise ValueError("must be 3-32 characters: letters A-Z, digits, '_' or '-'")
        return v

    @field_validator("valid_from", "valid_to")
    @classmethod
    def _time_window(cls, v: datetime | None) -> datetime | None:
        if v is None:
            return None
        message = "must be between 2000-01-01 and 2100-12-31 (UTC)"
        try:
            v = v.astimezone(UTC)
        except OverflowError:  # e.g. 0001-01-01T00:00+14:00 is before year 1 in UTC
            raise ValueError(message) from None
        if not MIN_PROMO_TIME <= v < MAX_PROMO_TIME:
            raise ValueError(message)
        return v

    @model_validator(mode="after")
    def _kind_fields(self) -> Self:
        if self.kind == PromoKind.PERCENT and (
            self.percent_bp is None or self.amount_cents is not None
        ):
            raise ValueError("kind 'percent' needs percent_bp (1-10000) and no amount_cents")
        if self.kind == PromoKind.FIXED and (
            self.amount_cents is None or self.percent_bp is not None
        ):
            raise ValueError("kind 'fixed' needs amount_cents and no percent_bp")
        return self


class PromoCodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    kind: str
    percent_bp: int | None
    amount_cents: int | None
    min_order_cents: int
    valid_from: datetime
    valid_to: datetime | None
    max_uses: int | None
    used_count: int
    is_active: bool
    created_at: datetime


class PromoCodeList(BaseModel):
    items: list[PromoCodeOut]
    next_cursor: str | None
