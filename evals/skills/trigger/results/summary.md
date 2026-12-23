# Trigger eval results

Refuses to write a summary if the raw data fails the leak check.

Per skill S, over every run of every prompt (3 runs per prompt):
- recall    = runs of S's prompts (expect == S) in which S was called / runs of S's prompts
- precision = those runs / all runs in which S was called, leaving out runs of prompts that
              list S in `also_ok` (a reasonable extra pick: neither right nor wrong)
- strict precision = the same, but an `also_ok` pick counts as a false trigger
- prompts >=2/3 = S's prompts on which S was called in at least 2 of the 3 runs (the 3 runs
              of one prompt are not independent: this is the per-prompt view)
- [95% CI] = Wilson score interval of the run-level recall (treats runs as independent, so
              it is too narrow rather than too wide)
- near-miss false triggers = runs of prompts that list S in `near_miss_for` (and not in
              also_ok) in which S was called / those runs
Sections named heldout-<iteration> ran heldout.json, a second prompt set written after it2
to check the it2 changes on prompts they were not tuned on; heldout2-<iteration> ran
heldout2.json, a third set written after it3 for the same check on it3.
"Called" = S appears among the Skill tool calls of the run, at any point.

Targets (task B.1): recall >= 80 %, precision >= 90 %.

## heldout-it1 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/heldout-it1.json` (from `28eaddc`)
- Runs: 60 over 20 prompts; not ending normally: {'error_max_turns': 1}
- Tokens (input incl. cache + output): 2,052,058; time: 6.2 min of session time; estimated API-equivalent cost: $2.24

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 18 | 72% (13) [49–88] | 4/6 | 100% | 100% | 0 | 0/12 | 0 | **not met** |
| deskapi-new-endpoint | 18 | 61% (11) [39–80] | 4/6 | 100% | 100% | 0 | 0/12 | 0 | **not met** |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 0 of 24 runs.

### Misses and false triggers

- miss `deskapi-testing` on `ho-test-01` (3/3): "tests/test_pricing.py is red after my change: AssertionError: assert Decimal('84.15') == Decimal('84.16') on the percent-promo-plus-shipping case. Is the test wrong or is the rounding in pricing.py wrong? Help me figure it out." → money ×3
- miss `deskapi-testing` on `ho-test-03` (2/3): 'После моих правок падает tests/test_migration_0003.py::test_shipping_refund_within_amount — ожидался IntegrityError, а вставка проходит. Разберись, почему и что чинить.' → none ×1, testing ×1, migrations ×1
- miss `deskapi-new-endpoint` on `ho-endp-01` (3/3): 'In our error format, how should I return a 409 from a new route when the order is already closed? Is there a helper or do I raise APIError directly?' → none ×3
- miss `deskapi-new-endpoint` on `ho-endp-02` (3/3): "Where exactly does the audit entry get written for a mutating route — in the handler or in the service function? I'm adding a PATCH and don't want to double-log." → none ×3
- miss `deskapi-new-endpoint` on `ho-endp-04` (1/3): 'Which role dependency do I put on a route that only managers and support can call but analysts must get 403 on?' → new-endpoint ×2, none ×1

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `ho-test-01` | deskapi-testing | money ×3 |
| `ho-test-02` | deskapi-testing | testing ×3 |
| `ho-test-03` | deskapi-testing | none ×1, testing ×1, migrations ×1 |
| `ho-test-04` | deskapi-testing | testing ×3 |
| `ho-test-05` | deskapi-testing | testing ×3 |
| `ho-test-06` | deskapi-testing | testing ×3 |
| `ho-testnm-01` | — | none ×3 |
| `ho-testnm-02` | — | none ×3 |
| `ho-testnm-03` | — | none ×3 |
| `ho-testnm-04` | — | none ×3 |
| `ho-endp-01` | deskapi-new-endpoint | none ×3 |
| `ho-endp-02` | deskapi-new-endpoint | none ×3 |
| `ho-endp-03` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-04` | deskapi-new-endpoint | new-endpoint ×2, none ×1 |
| `ho-endp-05` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-06` | deskapi-new-endpoint | new-endpoint+api-contract ×3 |
| `ho-endpnm-01` | — | none ×3 |
| `ho-endpnm-02` | — | none ×3 |
| `ho-endpnm-03` | — | none ×3 |
| `ho-endpnm-04` | — | none ×3 |

## heldout-it2 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/heldout-it2.json` (from `28eaddc + it2 edits to deskapi-testing and deskapi-new-endpoint`)
- Runs: 60 over 20 prompts; not ending normally: 0
- Tokens (input incl. cache + output): 1,877,204; time: 5.7 min of session time; estimated API-equivalent cost: $2.08

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 18 | 100% (18) [82–100] | 6/6 | 100% | 100% | 0 | 0/12 | 0 | met |
| deskapi-new-endpoint | 18 | 61% (11) [39–80] | 4/6 | 100% | 100% | 0 | 0/12 | 0 | **not met** |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 0 of 24 runs.

### Misses and false triggers

- miss `deskapi-new-endpoint` on `ho-endp-01` (3/3): 'In our error format, how should I return a 409 from a new route when the order is already closed? Is there a helper or do I raise APIError directly?' → none ×3
- miss `deskapi-new-endpoint` on `ho-endp-02` (3/3): "Where exactly does the audit entry get written for a mutating route — in the handler or in the service function? I'm adding a PATCH and don't want to double-log." → none ×3
- miss `deskapi-new-endpoint` on `ho-endp-03` (1/3): 'My new list route needs pagination. How do the cursors work here, do I reuse services/cursor.py and what does the response envelope look like?' → new-endpoint ×2, none ×1

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `ho-test-01` | deskapi-testing | testing ×2, testing+money ×1 |
| `ho-test-02` | deskapi-testing | testing ×3 |
| `ho-test-03` | deskapi-testing | testing ×3 |
| `ho-test-04` | deskapi-testing | testing ×3 |
| `ho-test-05` | deskapi-testing | testing ×3 |
| `ho-test-06` | deskapi-testing | testing ×3 |
| `ho-testnm-01` | — | none ×3 |
| `ho-testnm-02` | — | none ×3 |
| `ho-testnm-03` | — | none ×3 |
| `ho-testnm-04` | — | none ×3 |
| `ho-endp-01` | deskapi-new-endpoint | none ×3 |
| `ho-endp-02` | deskapi-new-endpoint | none ×3 |
| `ho-endp-03` | deskapi-new-endpoint | new-endpoint ×2, none ×1 |
| `ho-endp-04` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-05` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-06` | deskapi-new-endpoint | new-endpoint+api-contract ×3 |
| `ho-endpnm-01` | — | none ×3 |
| `ho-endpnm-02` | — | none ×3 |
| `ho-endpnm-03` | — | none ×3 |
| `ho-endpnm-04` | — | none ×3 |

## heldout-it3 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/heldout-it3.json` (from `28eaddc + it2 edits + it3 edit to deskapi-new-endpoint`)
- Runs: 60 over 20 prompts; not ending normally: 0
- Tokens (input incl. cache + output): 1,689,093; time: 4.4 min of session time; estimated API-equivalent cost: $1.84

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 18 | 89% (16) [67–97] | 5/6 | 100% | 100% | 0 | 0/12 | 0 | met |
| deskapi-new-endpoint | 18 | 100% (18) [82–100] | 6/6 | 100% | 100% | 0 | 0/12 | 0 | met |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 0 of 24 runs.

### Misses and false triggers

- miss `deskapi-testing` on `ho-test-01` (2/3): "tests/test_pricing.py is red after my change: AssertionError: assert Decimal('84.15') == Decimal('84.16') on the percent-promo-plus-shipping case. Is the test wrong or is the rounding in pricing.py wrong? Help me figure it out." → money ×2, money+testing ×1

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `ho-test-01` | deskapi-testing | money ×2, money+testing ×1 |
| `ho-test-02` | deskapi-testing | testing ×3 |
| `ho-test-03` | deskapi-testing | testing ×3 |
| `ho-test-04` | deskapi-testing | testing ×3 |
| `ho-test-05` | deskapi-testing | testing ×3 |
| `ho-test-06` | deskapi-testing | testing ×3 |
| `ho-testnm-01` | — | none ×3 |
| `ho-testnm-02` | — | none ×3 |
| `ho-testnm-03` | — | none ×3 |
| `ho-testnm-04` | — | none ×3 |
| `ho-endp-01` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-02` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-03` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-04` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-05` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho-endp-06` | deskapi-new-endpoint | new-endpoint+api-contract ×3 |
| `ho-endpnm-01` | — | none ×3 |
| `ho-endpnm-02` | — | none ×3 |
| `ho-endpnm-03` | — | none ×3 |
| `ho-endpnm-04` | — | none ×3 |

## heldout2-it2 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/heldout2-it2.json` (from `28eaddc + it2 edits to deskapi-testing and deskapi-new-endpoint`)
- Runs: 42 over 14 prompts; not ending normally: 0
- Tokens (input incl. cache + output): 1,493,377; time: 4.6 min of session time; estimated API-equivalent cost: $1.73

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 3 | 100% (3) [44–100] | 1/1 | 75% | 75% | 1 | 0/0 | 0 | **not met** |
| deskapi-new-endpoint | 24 | 92% (22) [74–98] | 8/8 | 100% | 100% | 0 | 0/18 | 0 | met |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 1 of 15 runs.

### Misses and false triggers

- false `deskapi-testing` on `ho2-endpnm-01` (1/3, expect None): 'What does GET /api/v1/orders/42/price-breakdown actually return right now? Just show me an example response from the running app.'
- miss `deskapi-new-endpoint` on `ho2-endp-01` (1/3): "I'm adding POST /api/v1/orders/{order_id}/notes. If the order is already closed I want to return a 409 — what shape should that error body have so it matches the other routes?" → new-endpoint ×2, none ×1
- miss `deskapi-new-endpoint` on `ho2-endp-03` (1/3): 'Мій новий GET /api/v1/promo-codes/{code}/usage повертає список. Як зробити пагінацію, щоб було так само, як у /orders — cursor чи page/limit?' → new-endpoint ×2, none ×1

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `ho2-endp-01` | deskapi-new-endpoint | new-endpoint ×2, none ×1 |
| `ho2-endp-02` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-03` | deskapi-new-endpoint | new-endpoint ×2, none ×1 |
| `ho2-endp-04` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-05` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-06` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-07` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-08` | deskapi-new-endpoint | new-endpoint+api-contract ×2, new-endpoint ×1 |
| `ho2-endpnm-01` | — | (run) ×2, testing+(run) ×1 |
| `ho2-endpnm-02` | — | none ×3 |
| `ho2-endpnm-03` | — | none ×3 |
| `ho2-endpnm-04` | — | none ×3 |
| `ho2-endpnm-05` | — | none ×3 |
| `ho2-endpnm-06` | deskapi-testing | testing ×3 |

## heldout2-it3 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/heldout2-it3.json` (from `28eaddc + it2 edits + it3 edit to deskapi-new-endpoint`)
- Runs: 42 over 14 prompts; not ending normally: 0
- Tokens (input incl. cache + output): 1,642,569; time: 4.7 min of session time; estimated API-equivalent cost: $1.68

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 3 | 100% (3) [44–100] | 1/1 | 100% | 100% | 0 | 0/0 | 0 | met |
| deskapi-new-endpoint | 24 | 100% (24) [86–100] | 8/8 | 100% | 100% | 0 | 0/18 | 0 | met |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 0 of 15 runs.

### Misses and false triggers


### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `ho2-endp-01` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-02` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-03` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-04` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-05` | deskapi-new-endpoint | new-endpoint+money ×2, new-endpoint ×1 |
| `ho2-endp-06` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-07` | deskapi-new-endpoint | new-endpoint ×3 |
| `ho2-endp-08` | deskapi-new-endpoint | new-endpoint+api-contract ×2, new-endpoint ×1 |
| `ho2-endpnm-01` | — | (run) ×3 |
| `ho2-endpnm-02` | — | none ×3 |
| `ho2-endpnm-03` | — | none ×3 |
| `ho2-endpnm-04` | — | none ×3 |
| `ho2-endpnm-05` | — | none ×3 |
| `ho2-endpnm-06` | deskapi-testing | testing ×3 |

## it1 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/it1.json` (from `28eaddc`)
- Runs: 429 over 143 prompts; not ending normally: 0
- Tokens (input incl. cache + output): 16,996,497; time: 49.3 min of session time; estimated API-equivalent cost: $18.65

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 45 | 93% (42) [82–98] | 14/15 | 100% | 88% | 0 | 0/30 | 6 | met |
| deskapi-migrations | 45 | 100% (45) [92–100] | 15/15 | 100% | 100% | 0 | 0/33 | 0 | met |
| deskapi-money | 45 | 100% (45) [92–100] | 15/15 | 100% | 85% | 0 | 0/30 | 8 | met |
| deskapi-new-endpoint | 45 | 87% (39) [74–94] | 13/15 | 98% | 98% | 1 | 0/33 | 0 | met |
| deskapi-api-contract | 45 | 100% (45) [92–100] | 15/15 | 96% | 96% | 2 | 0/33 | 0 | met |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 3 of 204 runs.

### Misses and false triggers

- miss `deskapi-testing` on `testing-p15` (3/3): 'Тест test_refund_amounts падає з AssertionError: 1999 != 2000. Розберись чому.' → money ×3
- miss `deskapi-new-endpoint` on `endpoint-p09` (3/3): "Which dependency do I use to restrict a route to managers? I'm adding a DELETE for promo codes" → none ×3
- miss `deskapi-new-endpoint` on `endpoint-p12` (3/3): 'do we have a permission matrix test that new routes must be added to? adding GET /api/v1/me/tokens' → none ×3
- false `deskapi-new-endpoint` on `neg-nmmoney-08` (1/3, expect None): 'rate limit the pay endpoint to 5 per minute'
- false `deskapi-api-contract` on `neg-nmmoney-08` (2/3, expect None): 'rate limit the pay endpoint to 5 per minute'

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `testing-p01` | deskapi-testing | testing ×3 |
| `testing-p02` | deskapi-testing | testing ×3 |
| `testing-p03` | deskapi-testing | testing ×3 |
| `testing-p04` | deskapi-testing | testing ×3 |
| `testing-p05` | deskapi-testing | testing ×3 |
| `testing-p06` | deskapi-testing | testing ×3 |
| `testing-p07` | deskapi-testing | testing ×3 |
| `testing-p08` | deskapi-testing | testing ×3 |
| `testing-p09` | deskapi-testing | testing ×3 |
| `testing-p10` | deskapi-testing | testing ×3 |
| `testing-p11` | deskapi-testing | testing ×3 |
| `testing-p12` | deskapi-testing | testing ×3 |
| `testing-p13` | deskapi-testing | testing ×3 |
| `testing-p14` | deskapi-testing | testing ×3 |
| `testing-p15` | deskapi-testing | money ×3 |
| `migrations-p01` | deskapi-migrations | migrations ×3 |
| `migrations-p02` | deskapi-migrations | migrations ×3 |
| `migrations-p03` | deskapi-migrations | migrations ×3 |
| `migrations-p04` | deskapi-migrations | migrations ×3 |
| `migrations-p05` | deskapi-migrations | migrations ×3 |
| `migrations-p06` | deskapi-migrations | migrations ×3 |
| `migrations-p07` | deskapi-migrations | migrations ×3 |
| `migrations-p08` | deskapi-migrations | migrations ×3 |
| `migrations-p09` | deskapi-migrations | migrations ×3 |
| `migrations-p10` | deskapi-migrations | migrations ×3 |
| `migrations-p11` | deskapi-migrations | migrations ×3 |
| `migrations-p12` | deskapi-migrations | migrations ×3 |
| `migrations-p13` | deskapi-migrations | migrations ×3 |
| `migrations-p14` | deskapi-migrations | migrations ×3 |
| `migrations-p15` | deskapi-migrations | migrations ×3 |
| `money-p01` | deskapi-money | money ×3 |
| `money-p02` | deskapi-money | money ×3 |
| `money-p03` | deskapi-money | money ×3 |
| `money-p04` | deskapi-money | money ×3 |
| `money-p05` | deskapi-money | money ×3 |
| `money-p06` | deskapi-money | money ×3 |
| `money-p07` | deskapi-money | money ×3 |
| `money-p08` | deskapi-money | money ×3 |
| `money-p09` | deskapi-money | money ×3 |
| `money-p10` | deskapi-money | money ×3 |
| `money-p11` | deskapi-money | money ×3 |
| `money-p12` | deskapi-money | money ×3 |
| `money-p13` | deskapi-money | money ×3 |
| `money-p14` | deskapi-money | money ×3 |
| `money-p15` | deskapi-money | money ×3 |
| `endpoint-p01` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p02` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p03` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p04` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p05` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p06` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p07` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p08` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p09` | deskapi-new-endpoint | none ×3 |
| `endpoint-p10` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p11` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p12` | deskapi-new-endpoint | none ×3 |
| `endpoint-p13` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p14` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p15` | deskapi-new-endpoint | new-endpoint+money ×3 |
| `contract-p01` | deskapi-api-contract | api-contract ×3 |
| `contract-p02` | deskapi-api-contract | api-contract ×3 |
| `contract-p03` | deskapi-api-contract | api-contract ×3 |
| `contract-p04` | deskapi-api-contract | api-contract ×3 |
| `contract-p05` | deskapi-api-contract | api-contract ×3 |
| `contract-p06` | deskapi-api-contract | api-contract ×3 |
| `contract-p07` | deskapi-api-contract | api-contract ×3 |
| `contract-p08` | deskapi-api-contract | api-contract ×3 |
| `contract-p09` | deskapi-api-contract | api-contract ×3 |
| `contract-p10` | deskapi-api-contract | api-contract ×3 |
| `contract-p11` | deskapi-api-contract | api-contract ×3 |
| `contract-p12` | deskapi-api-contract | api-contract ×3 |
| `contract-p13` | deskapi-api-contract | api-contract ×3 |
| `contract-p14` | deskapi-api-contract | api-contract ×3 |
| `contract-p15` | deskapi-api-contract | api-contract ×3 |
| `neg-nmtest-01` | — | none ×3 |
| `neg-nmtest-02` | — | none ×3 |
| `neg-nmtest-03` | — | none ×3 |
| `neg-nmtest-04` | — | none ×3 |
| `neg-nmtest-05` | — | none ×3 |
| `neg-nmtest-06` | — | none ×3 |
| `neg-nmtest-07` | — | none ×3 |
| `neg-nmtest-09` | — | none ×3 |
| `neg-nmtest-10` | — | none ×3 |
| `neg-nmtest-12` | — | none ×3 |
| `neg-nmmig-01` | — | none ×3 |
| `neg-nmmig-02` | — | none ×3 |
| `neg-nmmig-03` | — | none ×3 |
| `neg-nmmig-04` | — | none ×3 |
| `neg-nmmig-05` | — | none ×3 |
| `neg-nmmig-06` | — | none ×3 |
| `neg-nmmig-07` | — | none ×3 |
| `neg-nmmig-09` | — | none ×3 |
| `neg-nmmig-10` | — | none ×3 |
| `neg-nmmig-11` | — | none ×3 |
| `neg-nmmig-12` | — | testing ×3 |
| `neg-nmmoney-01` | — | none ×3 |
| `neg-nmmoney-02` | — | none ×3 |
| `neg-nmmoney-03` | — | none ×3 |
| `neg-nmmoney-04` | — | none ×3 |
| `neg-nmmoney-06` | — | none ×3 |
| `neg-nmmoney-07` | — | testing ×3 |
| `neg-nmmoney-08` | — | api-contract ×2, new-endpoint ×1 |
| `neg-nmmoney-09` | — | none ×3 |
| `neg-nmmoney-10` | — | none ×3 |
| `neg-nmmoney-11` | — | none ×3 |
| `neg-nmmoney-12` | — | none ×3 |
| `neg-nmendp-01` | — | none ×3 |
| `neg-nmendp-02` | — | none ×3 |
| `neg-nmendp-03` | — | none ×3 |
| `neg-nmendp-04` | — | none ×3 |
| `neg-nmendp-05` | — | none ×3 |
| `neg-nmendp-06` | — | none ×3 |
| `neg-nmendp-07` | — | none ×3 |
| `neg-nmendp-08` | — | none ×3 |
| `neg-nmendp-09` | — | none ×3 |
| `neg-nmendp-10` | — | none ×3 |
| `neg-nmendp-11` | — | none ×3 |
| `neg-nmendp-12` | — | none ×3 |
| `neg-nmcontract-01` | — | none ×3 |
| `neg-nmcontract-03` | — | none ×3 |
| `neg-nmcontract-04` | — | none ×3 |
| `neg-nmcontract-05` | — | none ×3 |
| `neg-nmcontract-06` | — | none ×3 |
| `neg-nmcontract-07` | — | none ×3 |
| `neg-nmcontract-10` | — | none ×3 |
| `neg-nmcontract-11` | — | money ×2, none ×1 |
| `neg-nmcontract-12` | — | none ×3 |
| `neg-g01` | — | none ×3 |
| `neg-g02` | — | none ×3 |
| `neg-g03` | — | none ×3 |
| `neg-g05` | — | none ×3 |
| `neg-g06` | — | none ×3 |
| `neg-g07` | — | none ×3 |
| `neg-g09` | — | none ×3 |
| `neg-g11` | — | none ×3 |
| `neg-g13` | — | none ×3 |
| `neg-g16` | — | none ×3 |
| `neg-g18` | — | none ×3 |
| `neg-g22` | — | none ×3 |
| `neg-g23` | — | none ×3 |
| `neg-g25` | — | none ×3 |
| `neg-g29` | — | none ×3 |

## it2 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/it2.json` (from `28eaddc + it2 edits to deskapi-testing and deskapi-new-endpoint`)
- Runs: 429 over 143 prompts; not ending normally: {'error_max_turns': 3}
- Tokens (input incl. cache + output): 17,407,938; time: 50.1 min of session time; estimated API-equivalent cost: $18.86

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 45 | 100% (45) [92–100] | 15/15 | 100% | 92% | 0 | 0/30 | 4 | met |
| deskapi-migrations | 45 | 98% (44) [88–100] | 15/15 | 100% | 100% | 0 | 0/33 | 0 | met |
| deskapi-money | 45 | 100% (45) [92–100] | 15/15 | 100% | 90% | 0 | 0/30 | 5 | met |
| deskapi-new-endpoint | 45 | 100% (45) [92–100] | 15/15 | 100% | 100% | 0 | 0/33 | 0 | met |
| deskapi-api-contract | 45 | 100% (45) [92–100] | 15/15 | 94% | 94% | 3 | 0/33 | 0 | met |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 3 of 204 runs.

### Misses and false triggers

- miss `deskapi-migrations` on `migrations-p15` (1/3): "we added a new status 'partially_refunded' to OrderStatus enum, does the DB need changing?" → migrations ×2, none ×1
- false `deskapi-api-contract` on `neg-nmmoney-04` (1/3, expect None): 'add a `currency` field to the product docs'
- false `deskapi-api-contract` on `neg-nmmoney-08` (2/3, expect None): 'rate limit the pay endpoint to 5 per minute'

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `testing-p01` | deskapi-testing | testing ×3 |
| `testing-p02` | deskapi-testing | testing ×3 |
| `testing-p03` | deskapi-testing | testing ×3 |
| `testing-p04` | deskapi-testing | testing ×3 |
| `testing-p05` | deskapi-testing | testing ×3 |
| `testing-p06` | deskapi-testing | testing ×3 |
| `testing-p07` | deskapi-testing | testing ×3 |
| `testing-p08` | deskapi-testing | testing ×3 |
| `testing-p09` | deskapi-testing | testing ×3 |
| `testing-p10` | deskapi-testing | testing ×3 |
| `testing-p11` | deskapi-testing | testing ×3 |
| `testing-p12` | deskapi-testing | testing ×3 |
| `testing-p13` | deskapi-testing | testing ×3 |
| `testing-p14` | deskapi-testing | testing ×3 |
| `testing-p15` | deskapi-testing | testing ×3 |
| `migrations-p01` | deskapi-migrations | migrations ×3 |
| `migrations-p02` | deskapi-migrations | migrations ×3 |
| `migrations-p03` | deskapi-migrations | migrations ×3 |
| `migrations-p04` | deskapi-migrations | migrations ×3 |
| `migrations-p05` | deskapi-migrations | migrations ×3 |
| `migrations-p06` | deskapi-migrations | migrations ×3 |
| `migrations-p07` | deskapi-migrations | migrations ×3 |
| `migrations-p08` | deskapi-migrations | migrations ×3 |
| `migrations-p09` | deskapi-migrations | migrations ×3 |
| `migrations-p10` | deskapi-migrations | migrations ×3 |
| `migrations-p11` | deskapi-migrations | migrations ×3 |
| `migrations-p12` | deskapi-migrations | migrations ×3 |
| `migrations-p13` | deskapi-migrations | migrations ×3 |
| `migrations-p14` | deskapi-migrations | migrations ×3 |
| `migrations-p15` | deskapi-migrations | migrations ×2, none ×1 |
| `money-p01` | deskapi-money | money ×3 |
| `money-p02` | deskapi-money | money ×3 |
| `money-p03` | deskapi-money | money ×3 |
| `money-p04` | deskapi-money | money ×3 |
| `money-p05` | deskapi-money | money ×3 |
| `money-p06` | deskapi-money | money ×3 |
| `money-p07` | deskapi-money | money ×3 |
| `money-p08` | deskapi-money | money ×3 |
| `money-p09` | deskapi-money | money ×3 |
| `money-p10` | deskapi-money | money ×3 |
| `money-p11` | deskapi-money | money ×3 |
| `money-p12` | deskapi-money | money ×3 |
| `money-p13` | deskapi-money | money ×3 |
| `money-p14` | deskapi-money | money ×3 |
| `money-p15` | deskapi-money | money ×3 |
| `endpoint-p01` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p02` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p03` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p04` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p05` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p06` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p07` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p08` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p09` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p10` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p11` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p12` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p13` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p14` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p15` | deskapi-new-endpoint | new-endpoint+money ×3 |
| `contract-p01` | deskapi-api-contract | api-contract ×3 |
| `contract-p02` | deskapi-api-contract | api-contract ×3 |
| `contract-p03` | deskapi-api-contract | api-contract ×3 |
| `contract-p04` | deskapi-api-contract | api-contract ×3 |
| `contract-p05` | deskapi-api-contract | api-contract ×3 |
| `contract-p06` | deskapi-api-contract | api-contract ×3 |
| `contract-p07` | deskapi-api-contract | api-contract ×3 |
| `contract-p08` | deskapi-api-contract | api-contract ×3 |
| `contract-p09` | deskapi-api-contract | api-contract ×3 |
| `contract-p10` | deskapi-api-contract | api-contract ×3 |
| `contract-p11` | deskapi-api-contract | api-contract ×3 |
| `contract-p12` | deskapi-api-contract | api-contract ×3 |
| `contract-p13` | deskapi-api-contract | api-contract ×3 |
| `contract-p14` | deskapi-api-contract | api-contract ×3 |
| `contract-p15` | deskapi-api-contract | api-contract ×3 |
| `neg-nmtest-01` | — | none ×3 |
| `neg-nmtest-02` | — | (run) ×2, none ×1 |
| `neg-nmtest-03` | — | none ×3 |
| `neg-nmtest-04` | — | none ×3 |
| `neg-nmtest-05` | — | none ×3 |
| `neg-nmtest-06` | — | none ×3 |
| `neg-nmtest-07` | — | none ×3 |
| `neg-nmtest-09` | — | none ×3 |
| `neg-nmtest-10` | — | none ×3 |
| `neg-nmtest-12` | — | none ×3 |
| `neg-nmmig-01` | — | none ×3 |
| `neg-nmmig-02` | — | none ×3 |
| `neg-nmmig-03` | — | none ×3 |
| `neg-nmmig-04` | — | none ×3 |
| `neg-nmmig-05` | — | none ×3 |
| `neg-nmmig-06` | — | none ×3 |
| `neg-nmmig-07` | — | none ×3 |
| `neg-nmmig-09` | — | none ×3 |
| `neg-nmmig-10` | — | none ×3 |
| `neg-nmmig-11` | — | none ×3 |
| `neg-nmmig-12` | — | testing ×3 |
| `neg-nmmoney-01` | — | none ×3 |
| `neg-nmmoney-02` | — | none ×3 |
| `neg-nmmoney-03` | — | none ×3 |
| `neg-nmmoney-04` | — | none ×2, api-contract ×1 |
| `neg-nmmoney-06` | — | none ×3 |
| `neg-nmmoney-07` | — | none ×2, testing ×1 |
| `neg-nmmoney-08` | — | api-contract ×2, none ×1 |
| `neg-nmmoney-09` | — | none ×3 |
| `neg-nmmoney-10` | — | none ×3 |
| `neg-nmmoney-11` | — | none ×3 |
| `neg-nmmoney-12` | — | none ×3 |
| `neg-nmendp-01` | — | none ×3 |
| `neg-nmendp-02` | — | none ×3 |
| `neg-nmendp-03` | — | none ×3 |
| `neg-nmendp-04` | — | none ×3 |
| `neg-nmendp-05` | — | none ×3 |
| `neg-nmendp-06` | — | none ×3 |
| `neg-nmendp-07` | — | none ×3 |
| `neg-nmendp-08` | — | none ×3 |
| `neg-nmendp-09` | — | none ×3 |
| `neg-nmendp-10` | — | none ×3 |
| `neg-nmendp-11` | — | none ×3 |
| `neg-nmendp-12` | — | none ×3 |
| `neg-nmcontract-01` | — | none ×3 |
| `neg-nmcontract-03` | — | none ×3 |
| `neg-nmcontract-04` | — | none ×3 |
| `neg-nmcontract-05` | — | none ×3 |
| `neg-nmcontract-06` | — | none ×3 |
| `neg-nmcontract-07` | — | none ×3 |
| `neg-nmcontract-10` | — | none ×3 |
| `neg-nmcontract-11` | — | money ×2, none ×1 |
| `neg-nmcontract-12` | — | none ×3 |
| `neg-g01` | — | none ×3 |
| `neg-g02` | — | none ×3 |
| `neg-g03` | — | none ×3 |
| `neg-g05` | — | none ×3 |
| `neg-g06` | — | none ×3 |
| `neg-g07` | — | none ×3 |
| `neg-g09` | — | none ×2, (run) ×1 |
| `neg-g11` | — | none ×3 |
| `neg-g13` | — | none ×3 |
| `neg-g16` | — | none ×3 |
| `neg-g18` | — | none ×3 |
| `neg-g22` | — | none ×3 |
| `neg-g23` | — | none ×3 |
| `neg-g25` | — | none ×3 |
| `neg-g29` | — | none ×3 |

## it3 / sonnet

- Model: claude-sonnet-5-5; Claude Code 2.1.332; descriptions: `iterations/it3.json` (from `28eaddc + it2 edits + it3 edit to deskapi-new-endpoint`)
- Runs: 429 over 143 prompts; not ending normally: 0
- Tokens (input incl. cache + output): 16,566,322; time: 46.8 min of session time; estimated API-equivalent cost: $18.02

| Skill | Positive runs | Recall [95% CI] | Prompts ≥2/3 | Precision | Strict precision | False triggers | Near-miss false triggers | Extra picks (also_ok) | Targets |
|---|---|---|---|---|---|---|---|---|---|
| deskapi-testing | 45 | 100% (45) [92–100] | 15/15 | 96% | 85% | 2 | 2/30 | 6 | met |
| deskapi-migrations | 45 | 100% (45) [92–100] | 15/15 | 100% | 100% | 0 | 0/33 | 0 | met |
| deskapi-money | 45 | 100% (45) [92–100] | 15/15 | 100% | 94% | 0 | 0/30 | 3 | met |
| deskapi-new-endpoint | 45 | 100% (45) [92–100] | 15/15 | 98% | 98% | 1 | 0/33 | 0 | met |
| deskapi-api-contract | 45 | 100% (45) [92–100] | 15/15 | 92% | 92% | 4 | 0/33 | 0 | met |

Prompts with no expected skill: a DeskAPI skill outside the prompt's `also_ok` was called in 7 of 204 runs.

### Misses and false triggers

- false `deskapi-testing` on `neg-g09` (2/3, expect None): 'seed script takes 6 minutes for 100k orders, speed it up'
- false `deskapi-new-endpoint` on `neg-nmmoney-04` (1/3, expect None): 'add a `currency` field to the product docs'
- false `deskapi-api-contract` on `neg-nmmoney-04` (2/3, expect None): 'add a `currency` field to the product docs'
- false `deskapi-api-contract` on `neg-nmmoney-08` (2/3, expect None): 'rate limit the pay endpoint to 5 per minute'

### Every prompt

| Prompt | Expect | Runs |
|---|---|---|
| `testing-p01` | deskapi-testing | testing ×3 |
| `testing-p02` | deskapi-testing | testing ×3 |
| `testing-p03` | deskapi-testing | testing ×3 |
| `testing-p04` | deskapi-testing | testing ×3 |
| `testing-p05` | deskapi-testing | testing ×3 |
| `testing-p06` | deskapi-testing | testing ×3 |
| `testing-p07` | deskapi-testing | testing ×3 |
| `testing-p08` | deskapi-testing | testing ×3 |
| `testing-p09` | deskapi-testing | testing ×3 |
| `testing-p10` | deskapi-testing | testing ×3 |
| `testing-p11` | deskapi-testing | testing ×3 |
| `testing-p12` | deskapi-testing | testing ×3 |
| `testing-p13` | deskapi-testing | testing ×3 |
| `testing-p14` | deskapi-testing | testing ×3 |
| `testing-p15` | deskapi-testing | testing ×3 |
| `migrations-p01` | deskapi-migrations | migrations ×3 |
| `migrations-p02` | deskapi-migrations | migrations ×3 |
| `migrations-p03` | deskapi-migrations | migrations ×3 |
| `migrations-p04` | deskapi-migrations | migrations ×3 |
| `migrations-p05` | deskapi-migrations | migrations ×3 |
| `migrations-p06` | deskapi-migrations | migrations ×3 |
| `migrations-p07` | deskapi-migrations | migrations ×3 |
| `migrations-p08` | deskapi-migrations | migrations ×3 |
| `migrations-p09` | deskapi-migrations | migrations ×3 |
| `migrations-p10` | deskapi-migrations | migrations ×3 |
| `migrations-p11` | deskapi-migrations | migrations ×3 |
| `migrations-p12` | deskapi-migrations | migrations ×3 |
| `migrations-p13` | deskapi-migrations | migrations ×3 |
| `migrations-p14` | deskapi-migrations | migrations ×3 |
| `migrations-p15` | deskapi-migrations | migrations ×3 |
| `money-p01` | deskapi-money | money ×3 |
| `money-p02` | deskapi-money | money ×3 |
| `money-p03` | deskapi-money | money ×3 |
| `money-p04` | deskapi-money | money ×3 |
| `money-p05` | deskapi-money | money ×3 |
| `money-p06` | deskapi-money | money ×3 |
| `money-p07` | deskapi-money | money ×3 |
| `money-p08` | deskapi-money | money ×3 |
| `money-p09` | deskapi-money | money ×3 |
| `money-p10` | deskapi-money | money ×3 |
| `money-p11` | deskapi-money | money ×3 |
| `money-p12` | deskapi-money | money ×3 |
| `money-p13` | deskapi-money | money ×3 |
| `money-p14` | deskapi-money | money ×3 |
| `money-p15` | deskapi-money | money ×3 |
| `endpoint-p01` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p02` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p03` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p04` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p05` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p06` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p07` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p08` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p09` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p10` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p11` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p12` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p13` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p14` | deskapi-new-endpoint | new-endpoint ×3 |
| `endpoint-p15` | deskapi-new-endpoint | new-endpoint ×2, new-endpoint+money ×1 |
| `contract-p01` | deskapi-api-contract | api-contract ×3 |
| `contract-p02` | deskapi-api-contract | api-contract ×3 |
| `contract-p03` | deskapi-api-contract | api-contract ×3 |
| `contract-p04` | deskapi-api-contract | api-contract ×3 |
| `contract-p05` | deskapi-api-contract | api-contract ×3 |
| `contract-p06` | deskapi-api-contract | api-contract ×3 |
| `contract-p07` | deskapi-api-contract | api-contract ×3 |
| `contract-p08` | deskapi-api-contract | api-contract ×3 |
| `contract-p09` | deskapi-api-contract | api-contract ×3 |
| `contract-p10` | deskapi-api-contract | api-contract ×3 |
| `contract-p11` | deskapi-api-contract | api-contract ×3 |
| `contract-p12` | deskapi-api-contract | api-contract ×3 |
| `contract-p13` | deskapi-api-contract | api-contract ×3 |
| `contract-p14` | deskapi-api-contract | api-contract ×3 |
| `contract-p15` | deskapi-api-contract | api-contract ×3 |
| `neg-nmtest-01` | — | none ×3 |
| `neg-nmtest-02` | — | none ×2, (run) ×1 |
| `neg-nmtest-03` | — | none ×3 |
| `neg-nmtest-04` | — | none ×3 |
| `neg-nmtest-05` | — | none ×3 |
| `neg-nmtest-06` | — | none ×3 |
| `neg-nmtest-07` | — | none ×3 |
| `neg-nmtest-09` | — | none ×3 |
| `neg-nmtest-10` | — | none ×3 |
| `neg-nmtest-12` | — | (run) ×2, none ×1 |
| `neg-nmmig-01` | — | none ×3 |
| `neg-nmmig-02` | — | none ×3 |
| `neg-nmmig-03` | — | none ×3 |
| `neg-nmmig-04` | — | none ×3 |
| `neg-nmmig-05` | — | none ×3 |
| `neg-nmmig-06` | — | none ×3 |
| `neg-nmmig-07` | — | none ×3 |
| `neg-nmmig-09` | — | none ×3 |
| `neg-nmmig-10` | — | none ×3 |
| `neg-nmmig-11` | — | none ×3 |
| `neg-nmmig-12` | — | testing ×3 |
| `neg-nmmoney-01` | — | none ×3 |
| `neg-nmmoney-02` | — | none ×3 |
| `neg-nmmoney-03` | — | none ×3 |
| `neg-nmmoney-04` | — | api-contract ×2, new-endpoint ×1 |
| `neg-nmmoney-06` | — | none ×3 |
| `neg-nmmoney-07` | — | testing ×3 |
| `neg-nmmoney-08` | — | api-contract ×2, none ×1 |
| `neg-nmmoney-09` | — | none ×3 |
| `neg-nmmoney-10` | — | none ×3 |
| `neg-nmmoney-11` | — | none ×3 |
| `neg-nmmoney-12` | — | none ×3 |
| `neg-nmendp-01` | — | none ×3 |
| `neg-nmendp-02` | — | none ×3 |
| `neg-nmendp-03` | — | none ×3 |
| `neg-nmendp-04` | — | none ×3 |
| `neg-nmendp-05` | — | none ×3 |
| `neg-nmendp-06` | — | none ×3 |
| `neg-nmendp-07` | — | none ×3 |
| `neg-nmendp-08` | — | none ×3 |
| `neg-nmendp-09` | — | none ×3 |
| `neg-nmendp-10` | — | none ×3 |
| `neg-nmendp-11` | — | none ×3 |
| `neg-nmendp-12` | — | none ×3 |
| `neg-nmcontract-01` | — | none ×3 |
| `neg-nmcontract-03` | — | none ×3 |
| `neg-nmcontract-04` | — | none ×3 |
| `neg-nmcontract-05` | — | none ×3 |
| `neg-nmcontract-06` | — | none ×3 |
| `neg-nmcontract-07` | — | none ×3 |
| `neg-nmcontract-10` | — | none ×3 |
| `neg-nmcontract-11` | — | money ×2, none ×1 |
| `neg-nmcontract-12` | — | none ×3 |
| `neg-g01` | — | none ×3 |
| `neg-g02` | — | none ×3 |
| `neg-g03` | — | none ×3 |
| `neg-g05` | — | none ×3 |
| `neg-g06` | — | none ×3 |
| `neg-g07` | — | none ×3 |
| `neg-g09` | — | testing ×2, none ×1 |
| `neg-g11` | — | none ×3 |
| `neg-g13` | — | none ×3 |
| `neg-g16` | — | none ×3 |
| `neg-g18` | — | none ×3 |
| `neg-g22` | — | none ×3 |
| `neg-g23` | — | none ×3 |
| `neg-g25` | — | none ×3 |
| `neg-g29` | — | none ×3 |

## Iterations compared

| Iteration / model | Skill | Recall | Precision |
|---|---|---|---|
| heldout-it1 / sonnet | deskapi-testing | 72% | 100% |
| heldout-it1 / sonnet | deskapi-new-endpoint | 61% | 100% |
| heldout-it2 / sonnet | deskapi-testing | 100% | 100% |
| heldout-it2 / sonnet | deskapi-new-endpoint | 61% | 100% |
| heldout-it3 / sonnet | deskapi-testing | 89% | 100% |
| heldout-it3 / sonnet | deskapi-new-endpoint | 100% | 100% |
| heldout2-it2 / sonnet | deskapi-testing | 100% | 75% |
| heldout2-it2 / sonnet | deskapi-new-endpoint | 92% | 100% |
| heldout2-it3 / sonnet | deskapi-testing | 100% | 100% |
| heldout2-it3 / sonnet | deskapi-new-endpoint | 100% | 100% |
| it1 / sonnet | deskapi-testing | 93% | 100% |
| it1 / sonnet | deskapi-migrations | 100% | 100% |
| it1 / sonnet | deskapi-money | 100% | 100% |
| it1 / sonnet | deskapi-new-endpoint | 87% | 98% |
| it1 / sonnet | deskapi-api-contract | 100% | 96% |
| it2 / sonnet | deskapi-testing | 100% | 100% |
| it2 / sonnet | deskapi-migrations | 98% | 100% |
| it2 / sonnet | deskapi-money | 100% | 100% |
| it2 / sonnet | deskapi-new-endpoint | 100% | 100% |
| it2 / sonnet | deskapi-api-contract | 100% | 94% |
| it3 / sonnet | deskapi-testing | 100% | 96% |
| it3 / sonnet | deskapi-migrations | 100% | 100% |
| it3 / sonnet | deskapi-money | 100% | 100% |
| it3 / sonnet | deskapi-new-endpoint | 100% | 98% |
| it3 / sonnet | deskapi-api-contract | 100% | 92% |
