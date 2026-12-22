# Keeping a DeskAPI change backward compatible

The rule: a request that worked before still works, and a response field a client read is
still there with the same type and meaning. Add, don't change; deprecate, then remove in a
recorded breaking change.

| Finding | Compatible instead |
| --- | --- |
| A140 response field removed / renamed | Keep the old name as a deprecated computed field (below). |
| A142 response type changed | Keep the old field; add a new one (`total_cents` stays int, add `total_display`). |
| A141 response field can be null | Keep it non-null (a default value), or add a new nullable field. |
| A131 request field removed / renamed | Keep it in the schema, deprecated, and map it (below). |
| A132 new required request field | Optional with a default that gives the old behaviour. |
| A133/A123 type narrowed, null no longer accepted | Accept the old type too (`int \| str`), or a new field. |
| A134/A124 limits tightened | Keep the old limit. A new rule goes on a new field or parameter. |
| A135/A125 enum value removed | Keep accepting it; map it to its replacement in the service. |
| A126 default changed | Keep the old default; clients opt in with an explicit value. |
| A120/A121 parameter required | Optional, default = old behaviour. |
| A110 route removed / moved | Keep the old route calling the same service, `deprecated=True`. |
| A112 success status changed | Keep it. A new status is a new route or an opt-in parameter. |
| A150 role lost access | A security decision, not a compatibility fix: record it (REASON). |

## Rename a response field

The service and model use the new name; the old one stays in the output, marked deprecated
in the OpenAPI document (`deprecated: true`), until a recorded removal:

```python
from pydantic import BaseModel, computed_field


class OrderListItem(BaseModel):
    customer_full_name: str

    @computed_field(deprecated="Use customer_full_name; removed after 2027-03-01.")
    @property
    def customer_name(self) -> str:
        return self.customer_full_name
```

Tests: assert both keys with the same value in the exact key set.

## Rename a request field

Models are `extra="forbid"`, so a client that still sends the old name would get 422. Keep
the old field declared (so it stays in the schema) and map it before validation:

```python
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class OrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Same limits as the old field: the column is still String(255).
    customer_full_name: DbSafeStr | None = Field(None, min_length=1, max_length=255)
    customer_name: DbSafeStr | None = Field(None, deprecated="Use customer_full_name.")

    @model_validator(mode="before")
    @classmethod
    def _old_name(cls, data: Any) -> Any:
        if isinstance(data, dict) and "customer_name" in data:
            data = dict(data)
            if "customer_full_name" in data:
                raise ValueError("send customer_full_name only")
            data["customer_full_name"] = data.pop("customer_name")
        if isinstance(data, dict) and data.get("customer_full_name") is None:
            raise ValueError("customer_full_name is required")
        return data
```

Map in `mode="before"`: reading the deprecated attribute later emits a DeprecationWarning.
Move every `@field_validator("customer_name")` to the new name: the old key is gone before
field validation, so a validator left on it silently stops running. Test both spellings,
that sending both or neither is 422, and the old limits on the new name.

## Keep an old route

```python
@router.get("/orders/{order_id}/history", deprecated=True)
def order_history_old(order_id: OrderId, db: DB, _user: CurrentUser):
    """Deprecated: use GET /audit-log?entity_type=order&entity_id=... Removed after ..."""
    return service.order_history(db, order_id)  # the same service as the new route
```

It keeps its `MATRIX` row (same roles) until it is removed.

## When the change is breaking on purpose

1. Fix what can be fixed compatibly first; only the rest is the break.
2. `make api-snapshot REASON="..."`: the reason says why and who was told.
3. Update the deskapi-mcp server's tool descriptions and schemas, `docs/PLAN.md` §3 for roles,
   and the docstring (it is the OpenAPI description).
4. Commit `docs/openapi.json`, `docs/API_CHANGES.md` and the code together: CI checks the
   breaks against the base (the commit before the push, or the PR's base branch).

## Not in the schema: check by hand

- Meaning or units of a field (`total_cents` now net of VAT): add a new field instead.
- A new service rule that rejects requests that passed before (a new 409): a break even
  though the schema didn't change; announce it like one.
- Order, page size, or defaults chosen in the service (not in `Query(default=...)`).
- Error codes raised but not listed in `responses=`: list every code there, so the checker
  can see one disappear (`A160`).
- `response_model_exclude_none=True` (or `_unset`, `_defaults`) on a route: fields vanish
  from responses while the schema still lists them.
- Limits FastAPI leaves out of the schema, e.g. `pattern=` on an optional `X | None` query or
  header parameter: removing or tightening it shows no diff.
