# How the trigger prompt sets were written

Each set was written by a separate Claude Code subagent (model below) that was told not to
open `.claude/` (the skill files), `evals/` or `research/`, and did not see the skill
descriptions. The instructions it got are reproduced verbatim below; only local paths are
replaced (`<repo>`, `$SCRATCH`). The files were copied into this folder unchanged, except
the four label fixes listed under prompts.json.

## Known limits of the labels

- **Scope summary leakage.** The writer of prompts.json got a plain one-line scope for each
  skill. That summary was written by the same person who wrote the descriptions, so its
  vocabulary overlaps them, and a few prompts reuse it almost verbatim (for example
  `contract-p02` "what changed in the API since main?" is a phrase from the scope list).
  Such prompts are easier than real ones; recall on prompts.json is therefore an upper
  bound. heldout.json and heldout2.json were asked for by behaviour ("questions asked
  while adding a route"), not by scope wording, and are the fairer check.
- **One labeller.** `expect`/`also_ok` are one agent's judgement, reviewed by one more
  agent; four labels were changed after review (below). No inter-rater agreement.
- **In-sample tuning.** it2 was tuned on prompts.json misses, it3 on heldout.json misses;
  each tuned iteration is re-checked on a set written after it (heldout.json for it2,
  heldout2.json for it3).

## prompts.json

Label fixes after review (made after the it1 and it2 results had been seen, during the
first review of the harness; every table is recomputed from the raw runs with the
current labels, so the fixes apply to all iterations alike): `migrations-p10` also_ok += deskapi-money; `neg-nmmoney-07`
also_ok += deskapi-testing; `testing-p13`, `endpoint-p01`, `endpoint-p10` near_miss_for +=
deskapi-api-contract.

Model: sonnet. Instructions:

```text
Write a test prompt set for a "skill trigger" evaluation of Claude Code skills in a repo called DeskAPI (a FastAPI + Postgres support-desk API: orders, payments, refunds, promo codes, stock reservations, sales reports, audit log; roles analyst/support/manager; money in integer cents with VAT 20% and shipping; Alembic migrations; pytest tests in Docker; an OpenAPI snapshot `docs/openapi.json` checked in CI). You may read the repo at <repo> (app/, tests/, docs/, migrations/) to make prompts concrete and realistic, but do NOT open anything under `.claude/` (the skill files) and do not try to guess their exact wording: the point is that prompts are written the way developers really ask, independently of the skill descriptions. Do not edit any repo file.

The five skills and their scope (plain summary, not their descriptions):
1. testing: running tests, choosing which tests to run after a change, writing new tests (fixtures, factories, role clients), concurrency tests, debugging failing/hanging/flaky tests.
2. migrations: writing/reviewing Alembic migrations or deciding what migration a model change needs: new columns, NOT NULL, indexes, constraints, type changes, renames, drops, backfills; safe on big tables, re-runnable, downgradable.
3. money: any code that computes/stores/rounds/splits/formats money: prices, discounts, fees, shipping, VAT, totals, refund amounts, report sums; cent-off bugs.
4. new-endpoint: adding or changing a REST route under /api/v1: roles allowed, schemas, service logic, errors, audit, pagination, permission tests, OpenAPI docs.
5. api-contract: whether a change breaks API clients / backward compatibility: renaming or removing fields, new required params, tighter validation, changed status/error codes, deprecating routes, role losing access, "what changed in the API since main", refreshing the OpenAPI snapshot when the contract check fails.

Produce a JSON file at $SCRATCH/trigger_prompts.json, a list of objects:
{"id": "<skill>-p01" or "neg-g01" etc, "prompt": "...", "expect": "<skill name or null>", "also_ok": [other skill names that would be a reasonable additional or alternative pick], "note": "why"}
Skill names to use: deskapi-testing, deskapi-migrations, deskapi-money, deskapi-new-endpoint, deskapi-api-contract.

Requirements:
- 15 positive prompts per skill (75 total): `expect` = that skill. Vary them: short and long, vague and specific, task requests and questions, a few bug reports, 2-3 per skill in Ukrainian (the team is Ukrainian), some that don't use the obvious keyword (e.g. a money prompt that never says "money"). Make them realistic for this repo (real entity names, file names, endpoints).
- For each skill, at least 10 should-NOT prompts that are similar but about something else (near misses): these can be other skills' positives that sound close, but also write 30 general negatives (`expect`: null, id neg-gNN) that are about DeskAPI but none of the five skills: e.g. docker-compose / ports, README, explaining auth tokens, git, CI YAML, logging config, a CLI command, seed script performance, a hook, MCP config, code reading questions ("what does X do"), refactoring a helper, renaming a variable, reviewing a PR description, writing an ADR. Include tricky near misses: e.g. "run the seed with 1000 orders" (not testing), "explain how price_order works" (reading money code: put deskapi-money in also_ok? decide and note), "add a column to the seed output CSV" (not migrations), "what's our VAT rate" (question, probably money also_ok), "rename a local variable in orders service" (not api-contract), "write a SQL query for top customers" (not migrations, not money?).
- `also_ok` must be honest: when a prompt reasonably needs two skills (e.g. "add a refunded_total field to the order response" = new-endpoint + money + api-contract), put the main one in expect and the others in also_ok.
- Add a field "near_miss_for": [skills this prompt is a hard negative for] on every prompt whose expect is not that skill but which sounds related to it. Make sure each of the 5 skills has at least 10 prompts listing it in near_miss_for.

Return a short summary: counts per expect value, counts of near_miss_for per skill, and any judgement calls you made.
```

## heldout.json (written after it2)

Model: sonnet. Instructions:

```text
Write a small held-out prompt set for a Claude Code skill-trigger evaluation in the DeskAPI repo (<repo>: FastAPI + Postgres support-desk API with orders, payments, refunds, promo codes, reservations, reports, audit log; roles analyst/support/manager; pytest tests in Docker; Alembic migrations). You may read app/, tests/, migrations/ to make prompts concrete. Do NOT open .claude/, evals/ or research/ (they contain the skill descriptions and the existing prompt set; this set must be independent). Do not edit any repo file.

Write the JSON to $SCRATCH/heldout_prompts.json: a list of {"id","prompt","expect","also_ok","near_miss_for","note"}. Skill names: deskapi-testing, deskapi-migrations, deskapi-money, deskapi-new-endpoint, deskapi-api-contract (expect may be null).

Two behaviours are being checked, so write prompts for exactly these:
A. "testing" skill = running/writing/debugging tests. Write 6 prompts where a specific existing test FAILS (an assertion error, wrong status code, wrong value) and the cause might be in domain code (money amounts, an endpoint, a migration): expect deskapi-testing; put the domain skill in also_ok. ids ho-test-01..06. Also write 4 near-misses that mention tests but are not about running/writing/debugging them (e.g. counting tests, renaming a test file in docs, asking what a fixture is named), expect null, near_miss_for ["deskapi-testing"]. ids ho-testnm-01..04.
B. "new-endpoint" skill = adding/changing a REST route under /api/v1 (roles, schemas, service, errors, audit, pagination, permission tests). Write 6 QUESTIONS a developer asks while adding or changing a route (not "add X" commands): e.g. how to return a 409 in our error format, where the route's audit entry is written, how pagination cursors work for a new list route, which role dependency to use. expect deskapi-new-endpoint. ids ho-endp-01..06. Also write 4 near-misses: questions about existing routes or HTTP that are not about building one (e.g. "what does GET /api/v1/me return for a manager", how tokens are hashed, curl usage), expect null, near_miss_for ["deskapi-new-endpoint"]. ids ho-endpnm-01..04.

Use your own wording; vary length; 2 of the 20 in Ukrainian. Return the counts and your note on any borderline ones.
```

## heldout2.json (written after it3's description change)

Model: sonnet. Instructions:

```text
Write a small held-out prompt set for a Claude Code skill-trigger evaluation in the DeskAPI repo (<repo>: FastAPI + Postgres support-desk API with orders, payments, refunds, promo codes, reservations, reports, audit log; roles analyst/support/manager; pytest tests in Docker; Alembic migrations). You may read app/, tests/, migrations/ to make prompts concrete. Do NOT open .claude/, evals/ or research/ (they contain the skill descriptions and the existing prompt sets; this set must be independent). Do not edit any repo file.

Write the JSON to $SCRATCH/heldout2_prompts.json: a list of {"id","prompt","expect","also_ok","near_miss_for","note"}. Skill names: deskapi-testing, deskapi-migrations, deskapi-money, deskapi-new-endpoint, deskapi-api-contract (expect may be null; also_ok is a list of other skills that would also be a reasonable pick).

The behaviour checked: the "new-endpoint" skill = adding or changing a REST route under /api/v1 (which roles may call it, request/response schemas, service logic, error responses, audit entries, pagination, permission-matrix tests, OpenAPI docs).
1. Write 8 prompts a developer sends while adding or changing a route, expect deskapi-new-endpoint, ids ho2-endp-01..08. Mix: 4 QUESTIONS asked mid-work about how something is done for the route they are building (pick topics freely across the list above, e.g. the error shape for a conflict, the audit entry for a new write, validation errors, response schema, a list route's paging, role restriction, OpenAPI description); 4 short task requests (add/change a specific route).
2. Write 6 near-misses, expect null (or another skill if clearly about it), near_miss_for ["deskapi-new-endpoint"], ids ho2-endpnm-01..06: they touch the same vocabulary (routes, errors, audit log, pagination, roles, HTTP) but are NOT about building or changing a route, e.g. reading what an existing endpoint returns, operating the running API with curl, querying the audit log table for an incident, explaining an error a client got from production, token management.

Use your own wording; vary length and style; 2 of the 14 in Ukrainian. Return the counts and your note on any borderline ones.
```
