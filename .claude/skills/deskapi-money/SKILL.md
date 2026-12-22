---
name: deskapi-money
description: Write, change or review DeskAPI code that computes, stores, splits, rounds, formats or returns money - prices, a new fee or discount rule, shipping, VAT, order totals (price_order), refund amounts, report sums or averages in euros, money columns or API fields - or debug an amount that is a cent off or totals that don't add up. Keeps amounts exact integer cents with half-up rounding in the fixed pricing order; has a checker that finds floats and wrong rounding. Not for the steps of adding an endpoint (deskapi-new-endpoint) or making a migration safe on big tables (deskapi-migrations).
---

# DeskAPI money

## Rules (always)

1. **Integer cents.** Every amount is an `int` named `*_cents`, a `BigInteger` column and an
   `int` API field (`Field(ge=0)`). One currency: `CURRENCY_EUR`. 4.90 EUR is `490`.
2. **No float, ever**: no float literal next to money, no `float()`, and on money no `/`,
   no `round()`, no `:.2f`. Percentages are basis points: `percent_bp=1000` is 10%,
   `VAT_RATE_BP = 2000`.
3. **Decimal only for a percentage step**, built from ints, rounded half-up to whole cents
   at once: use `_half_up_bp(amount_cents, bp)` in `app/services/pricing.py`.
4. **One pricing pipeline, in a fixed order**: lines → promo → shipping → VAT → total. It
   lives only in `price_order()`. Elsewhere read what it stored (`orders.*_cents`,
   `order_items.total_cents`, `price_breakdown`); never re-derive a total.
5. **Splitting keeps the sum**: `allocate()` for shares of an amount, `unit_share()` for
   refunding k of Q units. The parts always add up to the whole, to the cent.
6. **Refund amounts come from stored shares**, never from the caller; the support role is
   limited to `SUPPORT_REFUND_LIMIT_CENTS` per refund (managers are not), checked in the
   service.
7. **Show money with `format_eur(cents)`**, never by dividing by 100.

## Steps for a change

1. Find the rule above that your change touches. Changing a pricing step, the order of the
   steps or what is stored: read [reference/pricing.md](reference/pricing.md) first.
   Splitting, rounding, sums, reports or formatting: copy the pattern from
   [reference/patterns.md](reference/patterns.md).
2. Write the code, then run the checker and fix every error:
   ```bash
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_money.py"          # changed files
   python3 "${CLAUDE_SKILL_DIR}/scripts/check_money.py" --all    # app/, scripts/, migrations/
   ```
   Standard library only. A warning you accept needs a reason on the line or the line above:
   `# money-check: ignore F103 -- ratio for a log line, not money`.
3. Test the exact cents, not "close enough": the edge where rounding flips (x.5 cents),
   the cap (discount > subtotal), the 50.00 EUR shipping threshold, and that the parts sum
   to the total. Never `pytest.approx` for money. Run them with the deskapi-testing skill.
