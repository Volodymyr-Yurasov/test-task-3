---
version: 1
updated: 2026-12-17
---
# DeskAPI refund policy

This policy describes the rules the DeskAPI refund endpoint enforces. Support agents (and the
MCP tools built on the API) can quote it to customers; the API remains the authority.

## Who may refund

- **Support** may refund at most **200.00 EUR per refund**. Larger refunds must be done by a
  **manager**.
- **Managers** have no amount limit.
- **Analysts** cannot refund. Refused attempts are recorded in the order's history.

## What can be refunded

- Only orders that were paid (`paid` or `partially_refunded`). A pending or cancelled order has
  nothing to refund; a fully refunded order has nothing left.
- A refund is either **the whole remaining order** or **selected order lines**, optionally a
  number of units per line. Amounts are never typed in by hand: each line's refundable share
  (its price after discount, plus its VAT) was fixed when the order was placed.
- When units of one line are refunded in several steps, the last unit takes the rounding
  remainder, so refunding every unit returns exactly what was paid for the line.
- **Shipping** and its VAT are returned only with the refund that refunds the last remaining
  item, i.e. when the order becomes fully refunded.
- The total refunded can never exceed what was paid.

## Every refund needs a reason

Write a short, factual reason (for example "Damaged in transit"). It is stored with the refund.

## Preview first, then refund

- A **dry run** (`dry_run=true`) shows the exact amount, lines and shipping part that would be
  refunded, and changes nothing.
- Send an **Idempotency-Key** with the real request. If the request is retried with the same
  key and the same content, the original refund is returned and no money moves twice. The same
  key with different content is rejected.

## Timing

Refunds are processed immediately by the payment provider and appear in the order's history
and refund list.
