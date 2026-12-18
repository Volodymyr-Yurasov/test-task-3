# E4 results

Model: claude-haiku-5-5. Claude Code: 2.1.332. Runs: 50 (0 not successful). Estimated API-equivalent cost (total_cost_usd): $0.0756.

File and text sizes (characters), from results/sizes.json:

- a1-small/.claude/skills/e4-refund-policy/SKILL.md: 263
- a2-heavy/.claude/skills/e4-refund-policy/SKILL.md: 48,751
- a2-heavy/.claude/skills/e4-refund-policy/lookup.py: 19
- a2-heavy/.claude/skills/e4-refund-policy/reference.md: 28,373
- a3-long-desc/.claude/skills/e4-refund-policy/SKILL.md: 3,449
- a4-desc-plus-when/.claude/skills/e4-refund-policy/SKILL.md: 2,204
- description: SHORT_DESC: 143
- description: LONG_DESC: 3,329
- description: HALF_DESC (a4: description and when_to_use): 1,035
- description: BULK_DESC (each bulk skill, plus an 11-char prefix): 989
- description: CODES_DESC: 1,006
- description: CODES_SHORT_DESC: 126
- body: HEAVY_BODY: 48,561

## A. `/context` (no model call)

Total and Skills in thousands of tokens. Test skills = rows for `e4-*` skills: with a description (~N tokens) or name only (< 20).

| Case | Total | Skills | Test skills | With description | Name only | Test-skill rows (single-skill cases) | Built-in rows: name only | Same in every run |
|---|---|---|---|---|---|---|---|---|
| a0-none | 7.8 | 2.8 | 0 | 0 | 0 |  | 0 of 17 | True (2) |
| a1-small | 7.9 | 2.8 | 1 | 1 | 0 | e4-refund-policy ~50 | 0 of 17 | True (2) |
| a2-heavy | 7.9 | 2.8 | 1 | 1 | 0 | e4-refund-policy ~50 | 0 of 17 | True (2) |
| a3-long-desc | 8.4 | 3.3 | 1 | 1 | 0 | e4-refund-policy ~520 | 0 of 17 | True (2) |
| a4-desc-plus-when | 8.4 | 3.3 | 1 | 1 | 0 | e4-refund-policy ~520 | 0 of 17 | True (2) |
| a5-many-020 | 14.6 | 9.6 | 20 | 20 | 0 | last with description: e4-bulk-020 | 0 of 17 | True (2) |
| a5-many-060 | 14.8 | 9.7 | 60 | 20 | 40 | last with description: e4-bulk-020 | 0 of 17 | True (2) |
| a5-many-120 | 15 | 9.9 | 120 | 20 | 100 | last with description: e4-bulk-020 | 2 of 17 (init, security-review) | True (2) |
| a5-many-240 | 14.8 | 9.8 | 240 | 18 | 222 | last with description: e4-bulk-018 | 0 of 17 | True (2) |
| a6-budget-240 | 54.9 | 49.8 | 240 | 138 | 102 | last with description: e4-bulk-138 | 1 of 17 (security-review) | True (2) |
| a7-crowded-060 | 14.8 | 9.7 | 61 | 20 | 41 | last with description: e4-bulk-020 | 0 of 17 | True (2) |
| a8-alone | 8.2 | 3.1 | 1 | 1 | 0 | e4-zz-refund-codes ~340 | 0 of 17 | True (2) |
| a9-crowded-short-060 | 14.8 | 9.8 | 61 | 21 | 40 | last with description: e4-zz-refund-codes | 0 of 17 | True (2) |

## B. Real calls: input tokens per request

Requests = input tokens of each API request in order. Step = increase from the previous request (what the previous turn added: tool result plus the model's message).

| Case | Run | Requests (input tokens) | Steps | Tools called | Expected answer | Expected skill called |
|---|---|---|---|---|---|---|
| b0-desc-when-ok | 1 | 9,673 | — | — | True | — |
| b0-desc-when-ok | 2 | 9,673 | — | — | True | — |
| b0-desc-when-ok | 3 | 9,669 | — | — | True | — |
| b0-heavy-ok | 1 | 9,024 | — | — | True | — |
| b0-heavy-ok | 2 | 9,024 | — | — | True | — |
| b0-heavy-ok | 3 | 9,024 | — | — | True | — |
| b0-longdesc-ok | 1 | 9,663 | — | — | True | — |
| b0-longdesc-ok | 2 | 9,667 | — | — | True | — |
| b0-longdesc-ok | 3 | 9,663 | — | — | True | — |
| b0-small-ok | 1 | 9,016 | — | — | True | — |
| b0-small-ok | 2 | 9,019 | — | — | True | — |
| b0-small-ok | 3 | 9,018 | — | — | True | — |
| b1-heavy-invoke | 1 | 9,035, 28,307 | +19,272 | Skill(e4-refund-policy) | True | True |
| b1-heavy-invoke | 2 | 9,035, 28,315 | +19,280 | Skill(e4-refund-policy) | True | True |
| b1-heavy-invoke | 3 | 9,042, 28,314 | +19,272 | Skill(e4-refund-policy) | True | True |
| b2-heavy-reference | 1 | 9,042, 28,360, 50,010 | +19,318, +21,650 | Skill(e4-refund-policy), Read(reference.md) | True | True |
| b2-heavy-reference | 2 | 9,041, 28,359, 49,965 | +19,318, +21,606 | Skill(e4-refund-policy), Read(reference.md) | True | True |
| b2-heavy-reference | 3 | 9,040, 28,348, 50,021 | +19,308, +21,673 | Skill(e4-refund-policy), Read(reference.md) | True | True |
| b3-alone-trigger | 1 | 9,358, 9,731, 10,554, 10,896, 11,122 | +373, +823, +342, +226 | Skill(e4-zz-refund-codes), Read(SKILL.md), Read(a8-alone), Skill(e4-zz-refund-codes) | — | True |
| b3-alone-trigger | 2 | 9,362, 9,727, 10,555, 10,905 | +365, +828, +350 | Skill(e4-zz-refund-codes), Read(SKILL.md), Read(a8-alone) | — | True |
| b3-alone-trigger | 3 | 9,360, 9,727, 10,580 | +367, +853 | Skill(e4-zz-refund-codes), Read(SKILL.md) | — | True |
| b3-crowded-trigger | 1 | 15,539, 15,956, 16,896, 17,211 | +417, +940, +315 | Skill(e4-zz-refund-codes), Read(SKILL.md), Read(a7-crowded-060) | — | True |
| b3-crowded-trigger | 2 | 15,536, 15,929, 16,820, 17,180, 17,433 | +393, +891, +360, +253 | Skill(e4-zz-refund-codes), Read(SKILL.md), Read(a7-crowded-060), Read(skills) | — | True |
| b3-crowded-trigger | 3 | 15,531, 15,961, 16,805, 17,146 | +430, +844, +341 | Skill(e4-zz-refund-codes), Read(SKILL.md), Read(a7-crowded-060) | — | True |

**First request per case** (before any skill is used):

| Case | Mean | Min–max |
|---|---|---|
| b0-desc-when-ok | 9,672 | 9,669–9,673 |
| b0-heavy-ok | 9,024 | 9,024–9,024 |
| b0-longdesc-ok | 9,664 | 9,663–9,667 |
| b0-small-ok | 9,018 | 9,016–9,019 |
| b1-heavy-invoke | 9,037 | 9,035–9,042 |
| b2-heavy-reference | 9,041 | 9,040–9,042 |
| b3-alone-trigger | 9,360 | 9,358–9,362 |
| b3-crowded-trigger | 15,535 | 15,531–15,539 |
