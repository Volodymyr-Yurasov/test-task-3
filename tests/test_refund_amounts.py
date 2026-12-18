"""Per-unit refund share: floor(T*(a+k)/Q) - floor(T*a/Q). Pure tests (no DB)."""

import random

import pytest

from app.services.refunds import unit_share


@pytest.mark.parametrize(
    "total,qty,already,k,expected",
    [
        (1000, 3, 0, 1, 333),
        (1000, 3, 1, 1, 333),
        (1000, 3, 2, 1, 334),  # last unit takes the remainder
        (1000, 3, 0, 3, 1000),
        (1000, 3, 1, 2, 667),
        (0, 5, 0, 5, 0),
        (7, 7, 3, 2, 2),
        (1, 3, 0, 2, 0),
        (1, 3, 2, 1, 1),
    ],
)
def test_unit_share_examples(total, qty, already, k, expected):
    assert unit_share(total, qty, already, k) == expected


@pytest.mark.parametrize("bad", [(100, 3, 0, 0), (100, 3, 2, 2), (100, 3, -1, 1), (-1, 3, 0, 1)])
def test_unit_share_rejects_impossible_input(bad):
    with pytest.raises(ValueError):
        unit_share(*bad)


def test_any_split_sums_to_line_total():
    rng = random.Random(20261217)
    for _ in range(2000):
        qty = rng.randint(1, 100)
        total = rng.randint(0, 10_000_000)
        already, parts = 0, []
        while already < qty:
            k = rng.randint(1, qty - already)
            share = unit_share(total, qty, already, k)
            assert share >= 0
            parts.append(share)
            already += k
        assert sum(parts) == total, (total, qty, parts)
