from pydantic import BaseModel, ConfigDict


class ProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    sku: str
    name: str
    unit_price_cents: int
    stock: int
    available: int  # stock − units held by active, unexpired reservations


class ProductList(BaseModel):
    items: list[ProductOut]
    next_cursor: str | None
