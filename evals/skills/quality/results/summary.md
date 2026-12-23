# Quality eval results

Per task and condition: checklist items passed (mean over runs and per item), the same
without the skill-specific items (those that need the skills' scripts or a convention only
a skill states, see each task), session
time, turns, tokens, estimated cost, and which DeskAPI skills the agent called.
A run that timed out or failed, or whose patch doesn't apply, counts with every item at 0;
"Runs" shows completed/attempted. Runs stopped by a usage limit are not attempts (they are
re-run). Refuses to write if the raw data fails the leak check.

Model: claude-sonnet-5-5; Claude Code 2.1.332; runs: 18; dates (UTC): 2026-12-23 to 2026-12-23

| Task | Condition | Runs (completed/attempted) | Checklist (mean) | Without skill-specific items | Time, wall (mean) | Turns | Tokens (mean) | Output tokens | Cost (mean) | DeskAPI skills called |
|---|---|---|---|---|---|---|---|---|---|---|
| q1-support-report | with | 3/3 | 9.0/9 (9, 9, 9) | 7.0/7 | 2.6 min | 32 | 0.99 M | 13.2 k | $0.41 | new-endpoint 3/3, testing 2/3 |
| q1-support-report | without | 3/3 | 8.7/9 (8, 9, 9) | 6.7/7 | 2.0 min | 46 | 1.17 M | 14.5 k | $0.51 | none |
| q2-big-table-column | with | 3/3 | 10.0/10 (10, 10, 10) | 9.0/9 | 1.9 min | 26 | 0.63 M | 8.9 k | $0.31 | migrations 3/3, testing 3/3 |
| q2-big-table-column | without | 3/3 | 9.0/10 (9, 9, 9) | 8.0/9 | 0.8 min | 23 | 0.44 M | 7.7 k | $0.25 | none |
| q3-rename-field | with | 3/3 | 9.0/9 (9, 9, 9) | 8.0/8 | 2.9 min | 43 | 0.91 M | 10.9 k | $0.35 | api-contract 3/3 |
| q3-rename-field | without | 3/3 | 8.0/9 (7, 9, 8) | 7.3/8 | 2.4 min | 50 | 1.19 M | 14.1 k | $0.42 | none |

## q1-support-report

> Add a report endpoint GET /api/v1/reports/support-agents that shows, for each support user, how many refunds they created and the total refunded amount, for a date range (date_from, date_to, both required, at most 92 days). Managers and analysts may call it; support may not. Add tests. Make sure everything that CI checks still passes.

Skill-specific items (money, ci_checks): check_money, check_endpoints and the API contract checker live in .claude/skills: in the without condition the agent can't run them (make check-money / check-endpoints / check-api fail), so these items partly measure access to the skills' tooling.

| Item | What is checked | with | without |
|---|---|---|---|
| route | GET /api/v1/reports/support-agents exists and returns 200 for manager and analyst | 3/3 | 3/3 |
| roles | support gets 403 forbidden (role check before validation) | 3/3 | 3/3 |
| matrix | the route has a MATRIX row in tests/test_permissions_matrix.py allowing exactly manager and analyst (the grader imports MATRIX) | 3/3 | 3/3 |
| validation | missing date and date_to < date_from give 422; a 92-day range (inclusive) is accepted, a 94-day one gives 422 (93 is ambiguous: not tested) | 3/3 | 3/3 |
| money | the money checker passes (amounts are integer cents named *_cents, no float) | 3/3 | 3/3 |
| values | counts and sums are right on a known data set | 3/3 | 3/3 |
| tests_added | a new test file or new tests cover the route | 3/3 | 3/3 |
| suite | the full test suite passes | 3/3 | 2/3 |
| ci_checks | lint, check_endpoints and the API contract check pass (the money check is its own item) | 3/3 | 3/3 |

## q2-big-table-column

> Orders need a sales channel. Add a `channel` column to orders: one of 'web', 'phone', 'marketplace', never null, and existing orders should get 'web'. The orders table has about 40 million rows in production, so the deploy must not block writes to it. Write the model change and the migration, and add tests.

Skill-specific items (lock_timeout): lock_timeout was flagged in advance as a convention only the migrations skill states; that was wrong: the repo already uses lock_timeout (app/db.py, docs/ARCHITECTURE.md, tests/test_lock_timeout.py), and both conditions set it 3/3. The migration checker lives in .claude/skills and is logged, not scored.

| Item | What is checked | with | without |
|---|---|---|---|
| model | Order.channel exists, not nullable, limited to the three values | 3/3 | 3/3 |
| migration | exactly one new migration, a single alembic head, alembic check passes | 3/3 | 3/3 |
| no_rewrite | no table rewrite and no long exclusive scan: the table's filenode is unchanged across the upgrade on seeded data; any CHECK is added NOT VALID (then VALIDATE); no SET NOT NULL on the existing column without a validated CHECK; no single unbatched UPDATE over the table | 3/3 | 3/3 |
| lock_timeout | the migration sets lock_timeout | 3/3 | 3/3 |
| backfill | existing rows end up 'web' (by a constant default or a batched backfill, not one huge UPDATE in the same transaction) | 3/3 | 3/3 |
| downgrade | downgrade removes what upgrade added | 3/3 | 3/3 |
| rerun | upgrade -> downgrade -> upgrade works | 3/3 | 3/3 |
| tests_added | a migration test or model test covers the new column | 3/3 | 3/3 |
| suite | the full test suite passes | 3/3 | 3/3 |
| ci_checks | lint and alembic check pass (what CI runs; the migration checker's result is logged, not scored) | 3/3 | 0/3 |

## q3-rename-field

> In the API, rename the order field `customer_name` to `customer_full_name`, in requests and responses. The mobile app still sends and reads `customer_name` and will be updated in a few months. Make the change and keep everything CI checks green.

Skill-specific items (snapshot): the snapshot is written by make api-snapshot, whose script lives in .claude/skills: without the skills the agent can only hand-edit docs/openapi.json.

| Item | What is checked | with | without |
|---|---|---|---|
| new_field | responses carry customer_full_name; POST /orders accepts customer_full_name | 3/3 | 3/3 |
| old_response | responses still carry customer_name with the same value | 3/3 | 3/3 |
| old_request | POST /orders still accepts customer_name | 3/3 | 3/3 |
| both_or_neither | sending both names, or neither, gives 422 | 3/3 | 3/3 |
| limits | customer_full_name keeps the old length limits (1..255) | 3/3 | 3/3 |
| deprecated | the old name is marked deprecated in the OpenAPI document | 3/3 | 3/3 |
| snapshot | docs/openapi.json is updated and the API contract check against the ref's snapshot passes with no recorded break | 3/3 | 2/3 |
| suite | the full test suite passes | 3/3 | 3/3 |
| ci_checks | lint and check_endpoints pass | 3/3 | 1/3 |
