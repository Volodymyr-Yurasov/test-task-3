"""Pricing service (PLAN §2): pure, deterministic, integer cents."""

import json
import random

import pytest
from sqlalchemy.orm import Session

from app.models.enums import PromoKind
from app.services import pricing
from app.services.pricing import (
    FREE_SHIPPING_FROM_CENTS,
    SHIPPING_CENTS,
    VAT_RATE_BP,
    PriceLine,
    Promo,
    PromoMinOrderNotMet,
    allocate,
    price_order,
)


def line(price: int, qty: int = 1, n: int = 1) -> PriceLine:
    return PriceLine(
        product_id=n, sku=f"SKU-{n}", name=f"Product {n}", unit_price_cents=price, quantity=qty
    )


def percent(bp: int, min_order: int = 0, code: str = "PCT") -> Promo:
    return Promo(code=code, kind=PromoKind.PERCENT, percent_bp=bp, min_order_cents=min_order)


def fixed(amount: int, min_order: int = 0, code: str = "FIX") -> Promo:
    return Promo(code=code, kind=PromoKind.FIXED, amount_cents=amount, min_order_cents=min_order)


def check_invariants(r: pricing.PriceResult) -> None:
    assert r.subtotal_cents == sum(li.line_total_cents for li in r.lines)
    assert r.discounted_subtotal_cents == r.subtotal_cents - r.discount_cents
    assert 0 <= r.discount_cents <= r.subtotal_cents
    assert r.total_cents == r.discounted_subtotal_cents + r.shipping_cents + r.tax_cents
    assert sum(li.discount_cents for li in r.lines) == r.discount_cents
    assert sum(li.tax_cents for li in r.lines) + r.shipping_tax_cents == r.tax_cents
    assert sum(li.total_cents for li in r.lines) + r.shipping_cents + r.shipping_tax_cents == (
        r.total_cents
    )
    assert r.shipping_cents > 0 or r.shipping_tax_cents == 0
    assert 0 <= r.shipping_tax_cents <= r.tax_cents
    for li in r.lines:
        assert li.line_total_cents == li.unit_price_cents * li.quantity
        assert 0 <= li.discount_cents <= li.line_total_cents
        assert li.tax_cents >= 0
        assert li.total_cents == li.line_total_cents - li.discount_cents + li.tax_cents
    for value in _all_numbers(r.breakdown):
        assert type(value) is int


def _all_numbers(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _all_numbers(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _all_numbers(v)
    elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
        yield obj


# --- worked example and rounding ------------------------------------------------------------


def test_plan_worked_example():
    r = price_order([line(1999, 2, 1), line(999, 1, 2)], percent(1000))
    assert (r.subtotal_cents, r.discount_cents, r.discounted_subtotal_cents) == (4997, 500, 4497)
    assert (r.shipping_cents, r.tax_cents, r.shipping_tax_cents) == (490, 997, 98)
    assert r.total_cents == 5984
    assert [li.discount_cents for li in r.lines] == [400, 100]
    assert [li.tax_cents for li in r.lines] == [719, 180]
    assert [li.total_cents for li in r.lines] == [4317, 1079]
    check_invariants(r)


def test_matches_factory_values(db_session: Session):
    """make_order delegates to the service: same numbers for the same input."""
    from tests import factories as f

    p1 = f.make_product(db_session, unit_price_cents=1999)
    p2 = f.make_product(db_session, unit_price_cents=999)
    promo = f.make_promo_code(db_session, kind=PromoKind.PERCENT, percent_bp=1000)
    order = f.make_order(db_session, items=[(p1, 2), (p2, 1)], promo_code=promo)
    r = price_order(
        [PriceLine(p.id, p.sku, p.name, p.unit_price_cents, qty) for p, qty in [(p1, 2), (p2, 1)]],
        percent(1000, code=promo.code),
    )
    assert order.total_cents == r.total_cents
    assert order.shipping_tax_cents == r.shipping_tax_cents
    assert [(i.discount_cents, i.tax_cents) for i in order.items] == [
        (li.discount_cents, li.tax_cents) for li in r.lines
    ]
    assert order.price_breakdown == r.breakdown


@pytest.mark.parametrize(
    ("price", "bp", "discount"),
    [
        (1005, 1000, 101),  # 100.5 -> 101 (half-up, not banker's 100)
        (1015, 1000, 102),  # 101.5 -> 102
        (1004, 1000, 100),  # 100.4 -> 100
        (1, 5000, 1),  # 0.5 -> 1
        (3, 5000, 2),  # 1.5 -> 2
        (1, 4999, 0),  # 0.4999 -> 0
    ],
)
def test_percent_discount_rounds_half_up(price, bp, discount):
    assert price_order([line(price)], percent(bp)).discount_cents == discount


@pytest.mark.parametrize(
    ("price", "tax"),
    [
        (5002, 1000),  # 1000.4 -> 1000
        (5003, 1001),  # 1000.6 -> 1001
        (12_502, 2500),  # 2500.4 -> 2500
        (12_504, 2501),  # 2500.8 -> 2501
    ],
)
def test_vat_rounds_half_up(price, tax):
    # 20% of an integer base never ends in exactly .5 cent; .4 goes down, .6 goes up.
    assert price_order([line(price)]).tax_cents == tax


def test_percent_100_makes_goods_free_but_not_shipping():
    r = price_order([line(1234, 3)], percent(10_000))
    assert r.discount_cents == r.subtotal_cents == 3702
    assert r.discounted_subtotal_cents == 0
    assert (r.shipping_cents, r.tax_cents, r.shipping_tax_cents) == (490, 98, 98)
    assert r.total_cents == 588
    assert all(li.total_cents == 0 for li in r.lines)
    check_invariants(r)


def test_fixed_promo_capped_at_subtotal():
    r = price_order([line(300)], fixed(1000))
    assert r.discount_cents == 300
    assert r.total_cents == 490 + 98
    promo_step = _step(r.breakdown, "promo")
    assert promo_step["capped"] is True
    assert promo_step["discount_cents"] == 300
    check_invariants(r)


def test_fixed_promo_below_subtotal_not_capped():
    r = price_order([line(3000)], fixed(500))
    assert r.discount_cents == 500
    assert _step(r.breakdown, "promo")["capped"] is False


@pytest.mark.parametrize(
    ("discounted", "shipping"), [(5000, 0), (4999, SHIPPING_CENTS), (5001, 0), (0, 490)]
)
def test_free_shipping_boundary(discounted, shipping):
    r = price_order([line(discounted)])
    assert r.shipping_cents == shipping
    check_invariants(r)


def test_free_shipping_uses_discounted_subtotal():
    r = price_order([line(5000)], fixed(1))
    assert r.discounted_subtotal_cents == 4999
    assert r.shipping_cents == SHIPPING_CENTS


def test_zero_price_lines():
    r = price_order([line(0, 3, 1), line(1000, 1, 2), line(0, 1, 3)], percent(1000))
    assert [li.discount_cents for li in r.lines] == [0, 100, 0]
    assert [li.tax_cents for li in r.lines][0] == 0
    assert r.lines[2].tax_cents == 0
    check_invariants(r)


def test_all_zero_price_lines():
    r = price_order([line(0, 2, 1), line(0, 1, 2)], percent(5000))
    assert (r.subtotal_cents, r.discount_cents) == (0, 0)
    assert (r.shipping_cents, r.tax_cents, r.shipping_tax_cents, r.total_cents) == (
        490,
        98,
        98,
        588,
    )
    check_invariants(r)


def test_single_line_no_promo():
    r = price_order([line(1999, 2)])
    assert (r.subtotal_cents, r.discount_cents, r.shipping_cents) == (3998, 0, 490)
    assert r.tax_cents == 898  # (3998 + 490) * 0.2 = 897.6 -> 898
    assert r.lines[0].tax_cents + r.shipping_tax_cents == 898
    assert r.total_cents == 3998 + 490 + 898
    check_invariants(r)


def test_min_order_not_met_raises():
    with pytest.raises(PromoMinOrderNotMet) as exc_info:
        price_order([line(2999)], percent(1000, min_order=3000, code="BIG"))
    err = exc_info.value
    assert (err.code, err.min_order_cents, err.subtotal_cents) == ("BIG", 3000, 2999)


def test_min_order_checked_on_subtotal_inclusive():
    r = price_order([line(3000)], fixed(2000, min_order=3000))
    assert r.discount_cents == 2000  # subtotal 3000 >= 3000, discounted 1000 irrelevant


def test_invalid_input_rejected():
    with pytest.raises(ValueError):
        price_order([])
    with pytest.raises(ValueError):
        price_order([line(100, 0)])
    with pytest.raises(ValueError):
        price_order([line(-1)])


def test_no_float_in_results():
    r = price_order([line(1999, 2, 1), line(999, 1, 2)], percent(1250))
    for li in r.lines:
        for v in (li.discount_cents, li.tax_cents, li.total_cents, li.line_total_cents):
            assert type(v) is int
    for v in (r.subtotal_cents, r.discount_cents, r.tax_cents, r.total_cents):
        assert type(v) is int
    assert not any(isinstance(v, float) for v in _all_numbers(r.breakdown))


# --- allocation -----------------------------------------------------------------------------


def test_allocate_sums_and_is_proportional():
    assert allocate(500, [3998, 999]) == [400, 100]
    assert allocate(0, [1, 2]) == [0, 0]
    for total, weights in [(997, [3498, 999, 490]), (1, [1, 1, 1]), (100, [33, 33, 34])]:
        assert sum(allocate(total, weights)) == total


def test_allocate_tie_break_is_by_position():
    assert allocate(1, [1, 1, 1]) == [1, 0, 0]
    assert allocate(2, [1, 1, 1]) == [1, 1, 0]
    assert allocate(1, [5, 5]) == [1, 0]


def test_allocation_deterministic_across_calls():
    lines = [line(333, 1, 1), line(333, 1, 2), line(333, 1, 3)]
    a = price_order(lines, fixed(100))
    b = price_order(list(lines), fixed(100))
    assert [li.discount_cents for li in a.lines] == [34, 33, 33]
    assert a == b
    assert json.dumps(a.breakdown, sort_keys=True) == json.dumps(b.breakdown, sort_keys=True)


def test_allocate_zero_weight_sum_with_nonzero_total_rejected():
    with pytest.raises(ValueError):
        allocate(5, [0, 0])


# --- price_breakdown JSON -------------------------------------------------------------------


def _step(breakdown: dict, name: str) -> dict:
    return next(s for s in breakdown["steps"] if s["step"] == name)


def test_breakdown_shape_and_step_order():
    r = price_order([line(1999, 2, 1), line(999, 1, 2)], percent(1000, code="SAVE10"))
    b = r.breakdown
    assert b["version"] == 1
    assert b["currency"] == "EUR"
    assert [s["step"] for s in b["steps"]] == ["lines", "promo", "shipping", "vat", "total"]
    assert all(isinstance(s["explanation"], str) and s["explanation"] for s in b["steps"])
    json.dumps(b)  # JSON-serialisable


def test_breakdown_numbers_reconcile():
    r = price_order([line(1999, 2, 1), line(999, 1, 2)], percent(1000, code="SAVE10"))
    b = r.breakdown
    lines_step = _step(b, "lines")
    assert [x["line_total_cents"] for x in lines_step["lines"]] == [3998, 999]
    assert (
        lines_step["subtotal_cents"]
        == 4997
        == sum(x["line_total_cents"] for x in lines_step["lines"])
    )
    assert lines_step["lines"][0] == {
        "line_no": 1,
        "product_id": 1,
        "sku": "SKU-1",
        "name": "Product 1",
        "unit_price_cents": 1999,
        "quantity": 2,
        "line_total_cents": 3998,
    }
    promo = _step(b, "promo")
    assert promo == {
        "step": "promo",
        "status": "applied",
        "code": "SAVE10",
        "kind": "percent",
        "percent_bp": 1000,
        "amount_cents": None,
        "min_order_cents": 0,
        "base_cents": 4997,
        "discount_cents": 500,
        "capped": False,
        "rounding": "half_up",
        "discounted_subtotal_cents": 4497,
        "explanation": promo["explanation"],
    }
    shipping = _step(b, "shipping")
    assert shipping["rule"] == "flat"
    assert shipping["flat_cents"] == SHIPPING_CENTS
    assert shipping["free_from_cents"] == FREE_SHIPPING_FROM_CENTS
    assert shipping["base_cents"] == 4497
    assert shipping["shipping_cents"] == 490
    vat = _step(b, "vat")
    assert vat["rate_bp"] == VAT_RATE_BP == 2000
    assert vat["base_cents"] == 4497 + 490
    assert vat["tax_cents"] == 997
    assert vat["rounding"] == "half_up"
    total = _step(b, "total")
    assert (
        total["total_cents"]
        == 5984
        == (promo["discounted_subtotal_cents"] + shipping["shipping_cents"] + vat["tax_cents"])
    )
    alloc = b["allocations"]
    assert alloc["method"] == "largest_remainder"
    assert [
        (x["line_no"], x["discount_cents"], x["tax_cents"], x["total_cents"])
        for x in alloc["lines"]
    ] == [(1, 400, 719, 4317), (2, 100, 180, 1079)]
    assert alloc["shipping"] == {"shipping_cents": 490, "tax_cents": 98, "total_cents": 588}
    assert sum(x["total_cents"] for x in alloc["lines"]) + alloc["shipping"]["total_cents"] == 5984


def test_breakdown_explanations_mention_amounts():
    r = price_order([line(1999, 2, 1), line(999, 1, 2)], percent(1000, code="SAVE10"))
    b = r.breakdown
    assert "49.97 EUR" in _step(b, "lines")["explanation"]
    assert "SAVE10" in _step(b, "promo")["explanation"]
    assert "10%" in _step(b, "promo")["explanation"]
    assert "5.00 EUR" in _step(b, "promo")["explanation"]
    assert "4.90 EUR" in _step(b, "shipping")["explanation"]
    assert "50.00 EUR" in _step(b, "shipping")["explanation"]
    assert "20%" in _step(b, "vat")["explanation"]
    assert "9.97 EUR" in _step(b, "vat")["explanation"]
    assert "59.84 EUR" in _step(b, "total")["explanation"]


def test_breakdown_promo_skipped_without_code():
    b = price_order([line(6000)]).breakdown
    promo = _step(b, "promo")
    assert promo["status"] == "skipped"
    assert promo["reason"] == "no_promo_code"
    assert promo["discount_cents"] == 0
    assert promo["discounted_subtotal_cents"] == 6000
    shipping = _step(b, "shipping")
    assert shipping["rule"] == "free_over_threshold"
    assert shipping["shipping_cents"] == 0
    assert "free" in shipping["explanation"].lower()


def test_breakdown_fixed_promo_fields():
    promo = _step(price_order([line(300)], fixed(1000, code="TENOFF")).breakdown, "promo")
    assert promo["kind"] == "fixed"
    assert promo["amount_cents"] == 1000
    assert promo["percent_bp"] is None
    assert "capped" in promo["explanation"].lower()


def test_format_eur():
    assert pricing.format_eur(0) == "0.00 EUR"
    assert pricing.format_eur(5) == "0.05 EUR"
    assert pricing.format_eur(5984) == "59.84 EUR"
    assert pricing.format_eur(123456789) == "1234567.89 EUR"


# --- property test --------------------------------------------------------------------------


def _random_case(rng: random.Random):
    n = rng.randint(1, 8)
    lines = [
        line(
            rng.choice([0, 1, 5, 99, 333, 999, 1999, 4999, 12_345, rng.randint(0, 50_000)]),
            rng.randint(1, 10),
            i + 1,
        )
        for i in range(n)
    ]
    roll = rng.random()
    if roll < 0.3:
        promo = None
    elif roll < 0.65:
        promo = percent(rng.choice([1, 500, 1000, 1250, 3333, 5000, 9999, 10_000]))
    else:
        promo = fixed(rng.choice([1, 99, 500, 2500, 10_000, 1_000_000]))
    return lines, promo


def test_property_invariants_and_db_compatibility(db_session: Session):
    """≥ 300 seeded-random orders: invariants hold and every row passes the DB CHECKs."""
    from app.services.orders import build_order
    from tests import factories as f

    rng = random.Random(20261217)
    products = {}
    count = 0
    for _ in range(320):
        lines, promo = _random_case(rng)
        r = price_order(lines, promo)
        check_invariants(r)
        assert r.breakdown["steps"][-1]["total_cents"] == r.total_cents
        # DB compatibility: insert with real products (same unit prices).
        db_lines = []
        for li in lines:
            key = li.unit_price_cents
            if key not in products:
                products[key] = f.make_product(db_session, unit_price_cents=key)
            p = products[key]
            db_lines.append(
                PriceLine(
                    product_id=p.id,
                    sku=p.sku,
                    name=p.name,
                    unit_price_cents=p.unit_price_cents,
                    quantity=li.quantity,
                )
            )
        db_result = price_order(db_lines, promo)
        order = build_order(
            db_result,
            number=f"PROP-{count:06d}",
            customer_email=f"p{count}@example.com",
            customer_name="Prop",
        )
        db_session.add(order)
        count += 1
    db_session.flush()
    assert count >= 300
