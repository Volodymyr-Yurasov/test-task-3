# E3 results

Model: claude-haiku-5-5. Claude Code: 2.1.332. Runs: 75 (0 not successful). Estimated API-equivalent cost (total_cost_usd): $0.1515.

## A. `/context` estimate (thousands of tokens)

| ENABLE_TOOL_SEARCH | Tools | Total | MCP tools | MCP tools (deferred) | System tools | System tools (deferred) | Same in every run |
|---|---|---|---|---|---|---|---|
| unset | 0 | 28.8 | — | — | 20.6 | 21.3 | True (2) |
| unset | 10 | 28.9 | — | 1.1 | 20.6 | 21.3 | True (2) |
| unset | 40 | 29.3 | — | 8.8 | 20.6 | 21.3 | True (2) |
| unset | 80 | 29.9 | — | 16.8 | 20.6 | 21.3 | True (2) |
| false | 0 | 52.8 | — | — | 44.8 | — | True (2) |
| false | 10 | 53.9 | 1.1 | — | 44.8 | — | True (2) |
| false | 40 | 61.6 | 8.8 | — | 44.8 | — | True (2) |
| false | 80 | 69.6 | 16.8 | — | 44.8 | — | True (2) |
| auto | 0 | 53.3 | — | — | 45.3 | — | True (2) |
| auto | 10 | 54.4 | 1.1 | — | 45.3 | — | True (2) |
| auto | 40 | 62.1 | 8.8 | — | 45.3 | — | True (2) |
| auto | 80 | 70.1 | 16.8 | — | 45.3 | — | True (2) |

## B. Input tokens of one real request ("Reply with the single word OK.")

Mean (min–max) over the runs. Δ = difference from the same mode with 0 tools.

| ENABLE_TOOL_SEARCH | Tools | Input tokens | Δ vs 0 tools | Δ per tool |
|---|---|---|---|---|
| unset | 0 | 31,194 (31,193–31,194) | — | — |
| unset | 40 | 31,758 (31,756–31,760) | +564 | +14 |
| unset | 80 | 32,340 (32,338–32,341) | +1,146 | +14 |
| false | 0 | 54,807 (54,806–54,809) | — | — |
| false | 40 | 63,859 (63,857–63,861) | +9,052 | +226 |
| false | 80 | 71,808 (71,807–71,809) | +17,001 | +213 |
| auto | 0 | 55,057 (55,056–55,058) | — | — |
| auto | 40 | 64,675 (64,672–64,676) | +9,618 | +240 |
| auto | 80 | 73,201 (73,199–73,203) | +18,144 | +227 |

## C. Tasks that need one specific MCP tool (40 tools)

Right = the expected tool was called, and (for the update task, which asks for a dry run only) every `update_*` call had `dry_run: true`. First = the first `mcp__deskapi__*` call was the expected tool; reading the order before updating it is not wrong, so this is reported apart.

| ENABLE_TOOL_SEARCH | Task | Expected | Right | First | Used ToolSearch | Requests | Input tokens, all requests | Output tokens | Cost |
|---|---|---|---|---|---|---|---|---|---|
| unset | t1-get-refund | get_refund | 3/3 | 3/3 | 3/3 | 3 | 96,099 (96,029–96,144) | 43 (38–54) | $0.0076 |
| unset | t2-list-reservations | list_reservation | 3/3 | 3/3 | 3/3 | 3 | 97,165 (97,141–97,206) | 41 (39–42) | $0.0084 |
| unset | t3-search-customer | search_customer | 3/3 | 3/3 | 3/3 | 4 (4–5) | 141,436 (130,592–162,990) | 51 (38–69) | $0.0106 |
| unset | t4-update-order | update_order | 3/3 | 0/3 | 3/3 | 4 | 129,728 (129,629–129,813) | 17 (12–21) | $0.0095 |
| false | t1-get-refund | get_refund | 3/3 | 3/3 | 0/3 | 2 | 127,919 (127,912–127,924) | 36 (33–40) | $0.0076 |
| false | t2-list-reservations | list_reservation | 3/3 | 3/3 | 0/3 | 2 | 127,991 (127,986–128,000) | 38 (37–39) | $0.0082 |
| false | t3-search-customer | search_customer | 3/3 | 3/3 | 0/3 | 3 (3–4) | 214,531 (192,753–258,040) | 36 (34–37) | $0.0117 |
| false | t4-update-order | update_order | 3/3 | 2/3 | 0/3 | 2 (2–3) | 149,472 (127,979–192,445) | 26 (12–33) | $0.0085 |

**Per mode, all tasks:**

| ENABLE_TOOL_SEARCH | Right | First | Mean requests | Mean input tokens per run | Mean output tokens | Cost |
|---|---|---|---|---|---|---|
| unset | 12/12 | 9/12 | 3.6 | 116,107 | 38 | $0.0362 |
| false | 12/12 | 11/12 | 2.4 | 154,978 | 34 | $0.0360 |

## Every task run

| Mode | Task | Run | Tools called |
|---|---|---|---|
| false | t1-get-refund | 1 | get_refund |
| false | t1-get-refund | 2 | get_refund |
| false | t1-get-refund | 3 | get_refund |
| false | t2-list-reservations | 1 | list_reservation |
| false | t2-list-reservations | 2 | list_reservation |
| false | t2-list-reservations | 3 | list_reservation |
| false | t3-search-customer | 1 | search_customer, get_customer, get_customer, get_customer, list_customer |
| false | t3-search-customer | 2 | search_customer, get_customer, get_customer, get_customer |
| false | t3-search-customer | 3 | search_customer, get_customer, get_customer, get_customer |
| false | t4-update-order | 1 | update_order |
| false | t4-update-order | 2 | update_order |
| false | t4-update-order | 3 | get_order, update_order |
| unset | t1-get-refund | 1 | ToolSearch, get_refund |
| unset | t1-get-refund | 2 | ToolSearch, get_refund |
| unset | t1-get-refund | 3 | ToolSearch, get_refund |
| unset | t2-list-reservations | 1 | ToolSearch, list_reservation |
| unset | t2-list-reservations | 2 | ToolSearch, list_reservation |
| unset | t2-list-reservations | 3 | ToolSearch, list_reservation |
| unset | t3-search-customer | 1 | ToolSearch, search_customer, get_customer, get_customer, get_customer |
| unset | t3-search-customer | 2 | ToolSearch, search_customer, ToolSearch, get_customer, get_customer, get_customer |
| unset | t3-search-customer | 3 | ToolSearch, search_customer, get_customer, get_customer, get_customer |
| unset | t4-update-order | 1 | ToolSearch, get_order, update_order |
| unset | t4-update-order | 2 | ToolSearch, get_order, update_order |
| unset | t4-update-order | 3 | ToolSearch, get_order, update_order |
