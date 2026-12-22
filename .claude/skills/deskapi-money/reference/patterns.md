# Money patterns

Copy these instead of inventing arithmetic. The checker code that catches the wrong version
is in brackets.

## Percentage of an amount (half-up to the cent)

```python
from app.services.pricing import _half_up_bp

discount_cents = _half_up_bp(subtotal_cents, promo.percent_bp)  # 10% = 1000 bp
```

Wrong: `subtotal_cents * 0.1` [F101], `round(subtotal_cents * pct / 100)` [F104, F105],
`Decimal(0.1)` [F106], `.quantize(Decimal(1))` without `ROUND_HALF_UP` [F110],
`int(total_cents * Decimal("0.2"))` (truncates) [F113].
If you must write it out: `Decimal(amount_cents * bp) / Decimal(10_000)`, then
`int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))`.

## Integer division with half-up rounding

```python
average_cents = (2 * gross_cents + n) // (2 * n) if n else 0  # reports.py
```

`a // b` alone rounds down; say so in a comment if that is the rule you want.

## Splitting an amount (shares add up to the whole)

```python
from app.services.pricing import allocate

allocate(100, [1, 1, 1])  # [34, 33, 33]: largest remainder, ties to the earlier one
```

Wrong: `[total // n] * n` (loses cents), `total / n` [F104].

## Refunding k of Q units of a line

```python
from app.services.refunds import unit_share

unit_share(total_cents=1000, quantity=3, already=0, k=1)  # 333, then 333, then 334
```

Refunding every unit, in any split, returns exactly the line's `total_cents`. Shipping and its
VAT go back only with the refund that leaves nothing refundable.

## Sums from the database

```python
total = db.scalar(select(func.coalesce(func.sum(Refund.amount_cents), 0)).where(...))
total = int(total)  # Postgres SUM(bigint) is numeric: convert, never float()
```

## Showing an amount

```python
from app.services.pricing import format_eur

format_eur(5984)  # "59.84 EUR"
```

Wrong: `f"{cents / 100:.2f}"` [F104, F112], `"%.2f" % amount` [F112].

## Types

```python
# model
total_cents: Mapped[int] = mapped_column(BigInteger, nullable=False)  # not Numeric [F108]
# migration
sa.Column("fee_cents", sa.BigInteger(), nullable=False, server_default="0")  # not Integer [F109]
# API schema
amount_cents: int = Field(ge=0, le=100_000_000)  # not float/Decimal [F107, F111]
```

Add a CHECK constraint for the invariant (`>= 0`, `refunded_cents <= total_cents`); see the
deskapi-migrations skill for adding it on a big table.

## Tests

```python
from app.models.enums import PromoKind
from app.services.pricing import PriceLine, Promo, price_order


def test_promo_rounds_half_up_and_parts_add_up():
    # 5% of 1050 = 52.5 cents: half-up gives 53 (half-even would give 52)
    r = price_order(
        [PriceLine(1, "A", "Mug", 1050, 1)], Promo("FIVE", PromoKind.PERCENT, percent_bp=500)
    )
    assert r.discount_cents == 53
    assert r.total_cents == 1784
    parts = sum(line.total_cents for line in r.lines) + r.shipping_cents + r.shipping_tax_cents
    assert parts == r.total_cents
```

Pick inputs where the exact value ends in .5 cents, so the test fails if the rounding mode
changes. Exact integers only; never `pytest.approx` for money.
