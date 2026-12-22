# The pricing pipeline

Source of truth: `app/services/pricing.py` (`price_order`) and `docs/PLAN.md` §2. Pure: no DB,
no clock, no float. `tests/test_pricing.py` covers it.

## The five steps, in this order

| # | Step | Rule | Rounding |
|---|---|---|---|
| 1 | Lines | `unit_price_cents × quantity`; subtotal = Σ lines (prices are net, before VAT) | exact |
| 2 | Promo | percent (`percent_bp`) or fixed (`amount_cents`), **capped at the subtotal**; `min_order_cents` is checked on the subtotal (else `PromoMinOrderNotMet`) | percent: half-up to the cent |
| 3 | Shipping | flat `SHIPPING_CENTS` = 490; free when the **discounted** subtotal ≥ `FREE_SHIPPING_FROM_CENTS` = 5000 | exact |
| 4 | VAT | `VAT_RATE_BP` = 2000 (20%) of (discounted subtotal + shipping) | half-up to the cent |
| 5 | Total | discounted subtotal + shipping + VAT | exact |

Then the discount is allocated to lines in proportion to line totals, and the VAT to lines
and shipping in proportion to their amounts after discount, both by largest remainder
(ties: earlier line first, shipping last). Each line's `total_cents` (line − discount + VAT)
is what refunding that whole line returns.

## Worked example (output of `price_order`)

2 × Mug at 19.99 + 1 × Pen at 9.99, promo TEN (10%):

| Step | Amount |
|---|---|
| Subtotal | 3998 + 999 = **4997** |
| Promo 10% of 4997 = 499.7 → half-up | **500**; goods after discount 4497 |
| Shipping: 4497 < 5000 | **490** |
| VAT 20% of 4497 + 490 = 4987 → 997.4 | **997** (98 of it on shipping) |
| Total 4497 + 490 + 997 | **5984** |

Lines after allocation: Mug 3998 − 400 + 719 = **4317**, Pen 999 − 100 + 180 = **1079**.
Shipping with its VAT: 490 + 98 = 588. Check: 4317 + 1079 + 588 = 5984.

The same order at 3 × Mug (5997) ships free: VAT 1199, total 7196.

## What is stored, and why you must not recompute it

`price_order` returns a `PriceResult`; the order row stores `subtotal_cents`,
`discount_cents`, `shipping_cents`, `tax_cents`, `shipping_tax_cents`, `total_cents`, each item
its `line_total_cents`, `discount_cents`, `tax_cents`, `total_cents`, and the order its
`price_breakdown` (JSONB, versioned with `BREAKDOWN_VERSION`, returned verbatim by
`GET /orders/{id}/price-breakdown` and later `explain_price`).

These are the **price the customer agreed to**. Refunds, reports and explanations read them.
If you change a rule, old orders keep their old amounts: never call `price_order` again for
an existing order to "fix" its totals.

## Changing a step safely

1. Change it only in `price_order` (and its helpers). Keep the step order unless the PLAN
   changes; promo before shipping matters (the threshold uses the discounted subtotal).
2. New constant in cents or basis points, named `*_CENTS` / `*_BP`.
3. The breakdown is shown to customers: update the step's `explanation` text, and bump
   `BREAKDOWN_VERSION` if a field changes meaning or appears/disappears. Readers access
   fields by name (JSONB reorders keys); only `steps` and `lines` order carries meaning.
4. Tests in `tests/test_pricing.py`: the rounding edge (a value ending in .5 cents), the cap,
   the threshold at exactly 5000 and 4999, the sum of line totals + shipping = total, and a
   regression test with fixed numbers like the example above.
5. Refund shares depend on the allocation: run `tests/test_refund_amounts.py` and
   `tests/test_refunds.py` too.
