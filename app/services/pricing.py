"""Order pricing (PLAN §2). Pure and deterministic: no DB, no clock, no float.

Pipeline, in this fixed order:
1. Line totals: unit_price_cents × quantity; subtotal = Σ lines.
2. Promo: percent (Decimal, ROUND_HALF_UP to cents) or fixed, capped at the subtotal;
   min_order_cents is checked on the subtotal.
3. Shipping: flat 4.90 EUR, free when the discounted subtotal is ≥ 50.00 EUR.
4. VAT 20% of (discounted subtotal + shipping), ROUND_HALF_UP.
5. Total = discounted subtotal + shipping + VAT.

The discount is allocated to lines, and VAT to lines + shipping, by largest remainder (ties
go to the earlier position; shipping is last), so each line carries an exact refundable share.
All amounts are integer cents; Decimal appears only in the two percentage steps.

price_breakdown is stored as JSONB, which does NOT preserve object key order (it is returned
re-ordered). Consumers must read fields by name; the only ordering that carries meaning is
the `steps` list (and the `lines` lists), which JSONB keeps.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from app.models.enums import CURRENCY_EUR, PromoKind

BREAKDOWN_VERSION = 1
SHIPPING_CENTS = 490
FREE_SHIPPING_FROM_CENTS = 5000
VAT_RATE_BP = 2000  # basis points: 2000 = 20%
_BP = 10_000


class PricingError(Exception):
    """A business rule prevents pricing the order (mapped to an API error by the caller)."""


class PromoMinOrderNotMet(PricingError):
    def __init__(self, code: str, min_order_cents: int, subtotal_cents: int) -> None:
        super().__init__(
            f"Promo code {code} requires a subtotal of at least {format_eur(min_order_cents)}; "
            f"this order's subtotal is {format_eur(subtotal_cents)}."
        )
        self.code = code
        self.min_order_cents = min_order_cents
        self.subtotal_cents = subtotal_cents


@dataclass(frozen=True)
class PriceLine:
    """A line to price: snapshot of the product at order time."""

    product_id: int
    sku: str
    name: str
    unit_price_cents: int
    quantity: int


@dataclass(frozen=True)
class Promo:
    code: str
    kind: PromoKind
    percent_bp: int | None = None
    amount_cents: int | None = None
    min_order_cents: int = 0


@dataclass(frozen=True)
class PricedLine:
    product_id: int
    sku: str
    name: str
    unit_price_cents: int
    quantity: int
    line_total_cents: int
    discount_cents: int  # allocated share of the order discount
    tax_cents: int  # allocated share of the order VAT
    total_cents: int  # refundable amount: line_total - discount + tax


@dataclass(frozen=True)
class PriceResult:
    lines: tuple[PricedLine, ...]
    subtotal_cents: int
    discount_cents: int
    discounted_subtotal_cents: int
    shipping_cents: int
    tax_cents: int
    shipping_tax_cents: int  # part of tax_cents allocated to shipping
    total_cents: int
    breakdown: dict[str, Any]  # persisted as orders.price_breakdown


def format_eur(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d} {CURRENCY_EUR}"


def _format_bp(bp: int) -> str:
    whole, frac = divmod(bp, 100)
    return f"{whole}%" if frac == 0 else f"{whole}.{frac:02d}".rstrip("0") + "%"


def _half_up_bp(amount_cents: int, bp: int) -> int:
    """amount × bp / 10000, rounded half-up to whole cents (exact Decimal division)."""
    value = Decimal(amount_cents * bp) / Decimal(_BP)
    return int(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def allocate(total: int, weights: list[int]) -> list[int]:
    """Split `total` cents proportionally to `weights` by largest remainder.

    Ties are broken by position (earlier first), so the result is deterministic. Each share
    is ≤ its exact proportional value rounded up, hence never exceeds its weight when
    total ≤ Σ weights.
    """
    if total < 0 or any(w < 0 for w in weights):
        raise ValueError("allocate needs non-negative total and weights")
    weight_sum = sum(weights)
    if weight_sum == 0:
        if total != 0:
            raise ValueError("cannot allocate a non-zero total over zero weights")
        return [0] * len(weights)
    shares = [total * w // weight_sum for w in weights]
    remainders = [total * w % weight_sum for w in weights]
    leftover = total - sum(shares)
    for i in sorted(range(len(weights)), key=lambda i: (-remainders[i], i))[:leftover]:
        shares[i] += 1
    return shares


def _validate(lines: list[PriceLine], promo: Promo | None) -> None:
    if not lines:
        raise ValueError("an order needs at least one line")
    for li in lines:
        if li.quantity <= 0:
            raise ValueError("quantity must be positive")
        if li.unit_price_cents < 0:
            raise ValueError("unit price must be non-negative")
    if promo is not None:
        if promo.kind == PromoKind.PERCENT and not (promo.percent_bp and promo.percent_bp > 0):
            raise ValueError("percent promo needs percent_bp > 0")
        if promo.kind == PromoKind.FIXED and not (promo.amount_cents and promo.amount_cents > 0):
            raise ValueError("fixed promo needs amount_cents > 0")


def _promo_step(promo: Promo | None, subtotal: int) -> tuple[int, dict[str, Any]]:
    if promo is None:
        return 0, {
            "step": "promo",
            "status": "skipped",
            "reason": "no_promo_code",
            "discount_cents": 0,
            "discounted_subtotal_cents": subtotal,
            "explanation": "No promo code was used, so there is no discount.",
        }
    if subtotal < promo.min_order_cents:
        raise PromoMinOrderNotMet(promo.code, promo.min_order_cents, subtotal)
    if promo.kind == PromoKind.PERCENT:
        assert promo.percent_bp is not None
        raw = _half_up_bp(subtotal, promo.percent_bp)
        how = (
            f"{_format_bp(promo.percent_bp)} of the subtotal {format_eur(subtotal)}, "
            "rounded half-up to the cent"
        )
    else:
        assert promo.amount_cents is not None
        raw = promo.amount_cents
        how = f"a fixed {format_eur(promo.amount_cents)}"
    discount = min(raw, subtotal)
    capped = raw > subtotal
    explanation = f"Promo code {promo.code} gives {how}: {format_eur(discount)} off"
    if capped:
        explanation += " (capped at the subtotal: the discount cannot exceed the goods' price)"
    explanation += f". Goods after discount: {format_eur(subtotal - discount)}."
    return discount, {
        "step": "promo",
        "status": "applied",
        "code": promo.code,
        "kind": str(promo.kind),
        "percent_bp": promo.percent_bp if promo.kind == PromoKind.PERCENT else None,
        "amount_cents": promo.amount_cents if promo.kind == PromoKind.FIXED else None,
        "min_order_cents": promo.min_order_cents,
        "base_cents": subtotal,
        "discount_cents": discount,
        "capped": capped,
        "rounding": "half_up",
        "discounted_subtotal_cents": subtotal - discount,
        "explanation": explanation,
    }


def price_order(lines: list[PriceLine], promo: Promo | None = None) -> PriceResult:
    """Price an order. Raises PromoMinOrderNotMet, or ValueError on invalid input."""
    lines = list(lines)
    _validate(lines, promo)

    # 1. line totals
    line_totals = [li.unit_price_cents * li.quantity for li in lines]
    subtotal = sum(line_totals)
    lines_step = {
        "step": "lines",
        "lines": [
            {
                "line_no": n,
                "product_id": li.product_id,
                "sku": li.sku,
                "name": li.name,
                "unit_price_cents": li.unit_price_cents,
                "quantity": li.quantity,
                "line_total_cents": lt,
            }
            for n, (li, lt) in enumerate(zip(lines, line_totals, strict=True), start=1)
        ],
        "subtotal_cents": subtotal,
        "explanation": (
            f"Each line is unit price × quantity (net, before VAT); the {len(lines)} line(s) "
            f"add up to a subtotal of {format_eur(subtotal)}."
        ),
    }

    # 2. promo
    discount, promo_step = _promo_step(promo, subtotal)
    discounted = subtotal - discount

    # 3. shipping
    free = discounted >= FREE_SHIPPING_FROM_CENTS
    shipping = 0 if free else SHIPPING_CENTS
    shipping_step = {
        "step": "shipping",
        "rule": "free_over_threshold" if free else "flat",
        "flat_cents": SHIPPING_CENTS,
        "free_from_cents": FREE_SHIPPING_FROM_CENTS,
        "base_cents": discounted,
        "shipping_cents": shipping,
        "explanation": (
            f"Shipping is a flat {format_eur(SHIPPING_CENTS)}, free when the goods after "
            f"discount reach {format_eur(FREE_SHIPPING_FROM_CENTS)}. Goods after discount are "
            f"{format_eur(discounted)}, so shipping is "
            + ("free." if free else f"{format_eur(shipping)}.")
        ),
    }

    # 4. VAT
    vat_base = discounted + shipping
    tax = _half_up_bp(vat_base, VAT_RATE_BP)
    line_discounts = allocate(discount, line_totals)
    line_nets = [lt - d for lt, d in zip(line_totals, line_discounts, strict=True)]
    *line_taxes, shipping_tax = allocate(tax, [*line_nets, shipping])
    vat_step = {
        "step": "vat",
        "rate_bp": VAT_RATE_BP,
        "base_cents": vat_base,
        "tax_cents": tax,
        "shipping_tax_cents": shipping_tax,
        "rounding": "half_up",
        "explanation": (
            f"VAT is {_format_bp(VAT_RATE_BP)} of goods after discount plus shipping "
            f"({format_eur(vat_base)}), rounded half-up to the cent: {format_eur(tax)}."
        ),
    }

    # 5. total
    total = discounted + shipping + tax
    total_step = {
        "step": "total",
        "total_cents": total,
        "formula": "discounted_subtotal + shipping + vat",
        "explanation": (
            f"Total = goods after discount {format_eur(discounted)} + shipping "
            f"{format_eur(shipping)} + VAT {format_eur(tax)} = {format_eur(total)}."
        ),
    }

    priced = tuple(
        PricedLine(
            product_id=li.product_id,
            sku=li.sku,
            name=li.name,
            unit_price_cents=li.unit_price_cents,
            quantity=li.quantity,
            line_total_cents=lt,
            discount_cents=d,
            tax_cents=t,
            total_cents=lt - d + t,
        )
        for li, lt, d, t in zip(lines, line_totals, line_discounts, line_taxes, strict=True)
    )
    allocations = {
        "method": "largest_remainder",
        "explanation": (
            "The discount is shared across lines in proportion to their line totals, and VAT "
            "across lines and shipping in proportion to their amounts after discount; leftover "
            "cents go to the largest remainders (ties: earlier line first, shipping last). A "
            "line's total_cents is what refunding the whole line returns; shipping and its VAT "
            "are refunded only with the last remaining item."
        ),
        "lines": [
            {
                "line_no": n,
                "product_id": p.product_id,
                "sku": p.sku,
                "line_total_cents": p.line_total_cents,
                "discount_cents": p.discount_cents,
                "tax_cents": p.tax_cents,
                "total_cents": p.total_cents,
            }
            for n, p in enumerate(priced, start=1)
        ],
        "shipping": {
            "shipping_cents": shipping,
            "tax_cents": shipping_tax,
            "total_cents": shipping + shipping_tax,
        },
    }
    breakdown = {
        "version": BREAKDOWN_VERSION,
        "currency": CURRENCY_EUR,
        "steps": [lines_step, promo_step, shipping_step, vat_step, total_step],
        "allocations": allocations,
    }
    return PriceResult(
        lines=priced,
        subtotal_cents=subtotal,
        discount_cents=discount,
        discounted_subtotal_cents=discounted,
        shipping_cents=shipping,
        tax_cents=tax,
        shipping_tax_cents=shipping_tax,
        total_cents=total,
        breakdown=breakdown,
    )
