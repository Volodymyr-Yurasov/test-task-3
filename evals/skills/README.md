# Skill evals

Two evals for the five DeskAPI skills in `.claude/skills/`:

- **Trigger eval** ([trigger/](trigger/)): does each skill fire on the requests it is for, and
  stay quiet on similar requests that are about something else?
- **Quality eval** ([quality/](quality/)): on three real tasks, does the result get better
  with the skills than without them, and what does it cost in time and tokens?

Both store the raw `claude -p` output of every run (sanitized, see [sanitize.py](sanitize.py)),
and every table is generated from it by a script, with no LLM involved. Both runners skip
finished runs, so an interrupted batch continues where it stopped.

| | |
|---|---|
| Claude Code | 2.1.332 (`claude --version`; also in every run's init event) |
| Model | `--model sonnet` → `claude-sonnet-5-5` (resolved ID from the init events) |
| Dates | trigger it1: 2026-12-22/23; it2, it3 and the held-out sets: 2026-12-23 |
| Platform | macOS (Darwin 27.2), subscription login: runs count against usage limits, costs below are Claude Code's API-equivalent estimate (`total_cost_usd`) |

## Trigger eval

### How

[trigger/run.py](trigger/run.py) copies the repo at a commit (`git archive`), and replaces
each DeskAPI skill's body with a stub ("reply `SKILL-CALLED <name>`"). Only the name and the
description reach the model before it calls a skill, so the stub can't change the decision
(research E2 and E4 showed the body loads only after the call). The session:

| Setting | Why |
|---|---|
| `--tools Read,Grep,Glob,Skill` and the same `--allowedTools` | the agent may look around first, as in real work, but can't change anything; no permission prompts |
| `--setting-sources project`, no MCP servers | the author's own settings don't leak in |
| `--max-turns 8`, `--max-budget-usd 0.40` | a run that wanders off ends; 4 of 1551 runs hit the turn cap (they still count) |
| other skills | the 22 skills from installed plugins and built-ins stay listed (counted in each init event): our skills compete with them as in real use |

**Prompts** ([trigger/prompts.json](trigger/prompts.json)): 143, written by a separate agent
that saw only a one-line scope per skill, not the descriptions (14 are in Ukrainian; the
exact instructions are in [trigger/AUTHORING.md](trigger/AUTHORING.md)). Two held-out sets,
[heldout.json](trigger/heldout.json) and [heldout2.json](trigger/heldout2.json), were
written later the same way, to check tuned descriptions on prompts they weren't tuned on:

- 75 positives, 15 per skill (`expect` = that skill);
- 68 negatives (`expect` = none): 53 near misses that sound like one of the skills ("run the
  seed with 1000 orders", "explain how alembic env.py picks the database URL", "rename the
  internal function _calc_tax"), and 15 general DeskAPI requests (docker, README, git, CI);
- `also_ok`: a skill that is a reasonable extra pick (a failing refund test may also
  call the money skill). Such a pick counts as neither right nor wrong;
- `near_miss_for`: the skills a prompt is a hard negative for. Every skill has at least 10
  (testing 10, migrations 11, money 10, new-endpoint 11, api-contract 11).

**Metrics** ([trigger/summarize.py](trigger/summarize.py)), per skill over all runs:
recall = runs of its positives in which it was called / runs of its positives; precision =
those runs / all runs in which it was called, leaving out `also_ok` runs. Every prompt ran 3
times.

### Results

Three iterations. Recall / precision per skill (precision leaves out `also_ok` picks; the
summary also has strict precision, Wilson 95 % intervals and prompt-level recall):

| Skill | it1 | it2 | it3 (final) |
|---|---|---|---|
| deskapi-testing | 93% / 100% | 100% / 100% | 100% / 96% |
| deskapi-migrations | 100% / 100% | 98% / 100% | 100% / 100% |
| deskapi-money | 100% / 100% | 100% / 100% | 100% / 100% |
| deskapi-new-endpoint | 87% / 98% | 100% / 100% | 100% / 98% |
| deskapi-api-contract | 100% / 96% | 100% / 94% | 100% / 92% |

Held-out sets (written by a fresh agent *after* the iteration they test, see
[trigger/AUTHORING.md](trigger/AUTHORING.md)); only the two skills whose descriptions
changed:

| Set | Skill | it1 | it2 | it3 |
|---|---|---|---|---|
| heldout.json (20 prompts, after it2) | testing | 72% / 100% | **100%** / 100% | 89% / 100% |
| | new-endpoint | 61% / 100% | 61% / 100% | 100% / 100% (in-sample) |
| heldout2.json (14 prompts, after it3) | new-endpoint | – | 92% / 100% | **100%** / 100% |

Targets (recall ≥ 80 %, precision ≥ 90 %) are met by every skill on every set in it3. Per
prompt and per run: [trigger/results/summary.md](trigger/results/summary.md).

| Run | Runs | Tokens | Session time | Est. cost |
|---|---|---|---|---|
| it1 / it2 / it3 (prompts.json) | 429 each | 17.0 / 17.4 / 16.6 M | 49 / 50 / 47 min | $18.65 / $18.86 / $18.02 |
| heldout.json it1 / it2 / it3 | 60 each | 2.1 / 1.9 / 1.7 M | 6 / 6 / 4 min | $2.24 / $2.08 / $1.84 |
| heldout2.json it2 / it3 | 42 each | 1.5 / 1.6 M | 5 / 5 min | $1.73 / $1.68 |

**it1** (the descriptions as committed in `28eaddc`, [iterations/it1.json](trigger/iterations/it1.json)):

- testing missed `testing-p15` 3/3: "Тест test_refund_amounts падає з AssertionError: 1999 !=
  2000. Розберись чому." The money skill was called instead (allowed, it's in `also_ok`),
  but the testing skill never was.
- new-endpoint missed two *questions* asked while adding a route, 3/3 each: "Which
  dependency do I use to restrict a route to managers? I'm adding a DELETE for promo codes"
  and "do we have a permission matrix test that new routes must be added to?". No skill was
  called; the agent answered from the code.
- false triggers: "rate limit the pay endpoint to 5 per minute" called api-contract 2/3 and
  new-endpoint 1/3.

**it2** ([iterations/it2.json](trigger/iterations/it2.json)) changed two descriptions, one
clause each, aimed at the it1 misses (so the it2 gains on prompts.json are in-sample):

- deskapi-testing: added "start here when a test fails, even if the bug turns out to be in
  money, migration or endpoint code";
- deskapi-new-endpoint: "...even a small read-only one, *and for questions that come up while
  adding one (which dependency limits it to a role, whether the permission-matrix test must
  list it)*".

All three it1 misses were fixed. The **held-out check** (heldout.json, asked for by
behaviour: failing tests whose cause is in domain code, and questions asked while building a
route) split the two changes: the testing clause generalizes (72 % → 100 %), the
new-endpoint clause did not (61 % → 61 %). The misses were questions about other route
conventions: "how should I return a 409 from a new route", "where does the audit entry get
written for a mutating route", "how do the cursors work for my new list route". The it2
clause only named the two conventions from the it1 misses.

**it3** ([iterations/it3.json](trigger/iterations/it3.json)) widened that clause to the
route conventions in general: "...for questions about the route conventions that come up
while adding or changing one (which dependency limits it to a role, how to return an error
such as a 409, where the audit entry is written, how list pagination works, whether the
permission-matrix test must list it)". Tuned on heldout.json, so its 100 % there is
in-sample; on heldout2.json, written afterwards, it reaches 100 % (it2: 92 %, misses on the
409 shape and pagination questions). No new false triggers from new-endpoint on any set.

Left over in it3, none of them tuned against:

- api-contract fires on "rate limit the pay endpoint" (2/3, every iteration) and "add a
  `currency` field to the product docs" (2/3). Both are arguable: a rate limit adds a 429
  response to the contract, and "product docs" can be read as the API docs. Tuning against
  two ambiguous prompts would fit the test set, not the skill.
- testing fired 2/3 on "seed script takes 6 minutes for 100k orders, speed it up". Its
  description is the same in it2 and it3, where this prompt got 0/3: this is run-to-run
  noise, and shows how wide a 3-run rate is.
- heldout-it3 testing missed one of 3 runs of the pricing-rounding failure (money called
  instead, which is in `also_ok`).

### Limits

- One model (Sonnet). Haiku was noisier in research E2; Opus was not run (cost).
- 3 runs per prompt: a rate on one prompt (2/3) is a direction, not a measurement. The
  Wilson intervals in the summary treat runs as independent, so they are too narrow.
- The labels are one agent's, reviewed by another; four were fixed after it1/it2 had been
  seen (listed in AUTHORING.md). `also_ok` hides some choices from precision; strict
  precision counts them as false, and the per-prompt table shows every pick.
- prompts.json shares vocabulary with the descriptions (its writer got a scope summary by
  the descriptions' author; e.g. `contract-p02` "what changed in the API since main?"), so
  its recall is an upper bound. The held-out sets are the fairer number, but small: 6 to 8
  positives per skill (CIs 82–100 % at 18/18, 86–100 % at 24/24).
- heldout2.json has only one testing-labelled prompt; its testing row means little.
- The stub body stops the session after the first DeskAPI skill call, so a run can't show
  a second skill it would have loaded later; co-triggers are undercounted.
- Read-only tools only: with Edit/Bash available, an agent might start coding before calling
  a skill. The quality eval shows what the agent actually did with all tools.
- Plugin skills compete: the built-in `run` skill was picked in 3 runs each of it2, it3
  and heldout2 (counted as "no DeskAPI skill"; never in it1).

### Rerun

```bash
cd evals/skills/trigger
python3 run.py --iteration it4 --init-from HEAD      # snapshot the current descriptions
python3 run.py --iteration it4 --model sonnet --runs 3 --jobs 4
python3 run.py --iteration it4 --model sonnet --runs 3 --jobs 4 \
    --prompt-file heldout2.json --out heldout2-it4
python3 summarize.py                                  # leak check, then results/summary.md
python3 -m pytest -q test_trigger.py                  # the scripts' own tests (offline)
```

## Quality eval

### How

Three real tasks ([quality/tasks.json](quality/tasks.json)), each touching several skills:

| Task | Prompt (short) | Skills it touches |
|---|---|---|
| q1-support-report | new GET /reports/support-agents: refunds per support user, date range ≤ 92 days, managers and analysts only, tests, CI green | new-endpoint, money, testing, api-contract |
| q2-big-table-column | `channel` on orders (3 values, not null, existing = 'web'), 40 M rows: don't block writes | migrations, testing |
| q3-rename-field | rename `customer_name` → `customer_full_name`, the mobile app still uses the old name | api-contract, new-endpoint, testing |

[quality/run.py](quality/run.py), per task × condition (`with`: the repo's skills;
`without`: `.claude/skills` removed) × run:

1. **Agent.** A fresh copy of the repo at a commit (tracked files, minus `evals/` and
   `research/`, and minus the PLAN.md notes that name these tasks) with its own Compose
   project and ports. `claude -p --model sonnet` gets the task prompt, all file tools inside
   the copy and a fixed command allowlist (`docker compose`, `make`, read-only git and
   shell tools), `--permission-mode dontAsk`, `--setting-sources project`, no MCP, 120
   turns, $12, 60 min. A PreToolUse hook, [quality/eval_guard.py](quality/eval_guard.py),
   kept outside the copy, is an allowlist for every Bash command and path: no other Compose
   project, compose file, host mount, host path, `make` flag, git config or command
   substitution, and no edits to the files that run on the host or define CI (69 tests in
   [quality/test_guard.py](quality/test_guard.py), plus a live session that tried the
   escapes). Saved: sanitized stream-json, the change as a patch, `agent.json`.
2. **Grade.** Another fresh copy, with the skills present (the graders use the repo's
   own check scripts, as CI does); the patch applied (if it doesn't apply: 0); the files
   that run on the host or define CI restored from the commit; a hidden grader test file
   added. Then in that copy's containers: the full suite, lint, every CI check, the API
   contract check against the commit's snapshot, and for q2 a migration round trip on
   seeded data (upgrade → seed → downgrade → upgrade, comparing the table's filenode to
   detect a rewrite). The checklist items are computed from those results, with no LLM.

A run that times out or fails counts, with 0 items. A run stopped by a usage limit doesn't
count; the runner stops and resumes from it on the next start. Conditions alternate order
by run number.

**Skill-specific items.** Some items can only be met by knowing what a skill knows or
by running its scripts, which live in `.claude/skills` and are missing in the `without`
copy (their Makefile targets fail there): q1 `money` and `ci_checks` (check_money,
check_endpoints, the contract checker), q2 `lock_timeout` (flagged as a convention only the
skill states; wrongly, see below), q3 `snapshot` (written by the contract script). The summary reports the score with and without them. The rest of the
knowledge (README, PLAN, ARCHITECTURE, existing code, the permission-matrix test) is in
both copies.

**Controls.** Hand-written reference solutions (a separate agent, CI-green in their own
copies) must score full marks, and the unchanged repo must score low:

| | q1 | q2 | q3 |
|---|---|---|---|
| reference | 9/9 | 10/10 (VARCHAR + CHECK NOT VALID); 10/10 (native enum) | 9/9 |
| unchanged repo | 3/9 (money, suite, ci_checks) | 2/10 (suite, ci_checks) | 2/9 (suite, ci_checks) |

The first q2 control run caught a grader bug: the native-enum solution failed `no_rewrite`
because its docstring explained why "no CHECK" was needed; the migration scan now ignores
docstrings and comments.

Known gap: adding a route breaks a skill's own test (`test_check_endpoints.py` counts the
routes). The agent may not edit `.claude/`, and the graders don't run the skill tests, so
this affects neither condition.

### Results

18 agent runs (3 tasks × 2 conditions × 3), Sonnet (`claude-sonnet-5-5`), Claude Code
2.1.332, commit `68ecc0b`, 2026-12-23. All 18 completed (one more was cut off by a
subscription error, 403, and re-run; it is not counted). Full tables:
[quality/results/summary.md](quality/results/summary.md); raw runs, patches, grades and
grading logs: [quality/results/raw/](quality/results/raw/).

| Task | Condition | Checklist per run | Mean | Without skill-specific items | Wall time | Turns | Tokens | Est. cost |
|---|---|---|---|---|---|---|---|---|
| q1 report endpoint | with | 9, 9, 9 | **9.0/9** | 7.0/7 | 2.6 min | 32 | 0.99 M | $0.41 |
| | without | 8, 9, 9 | 8.7/9 | 6.7/7 | 2.0 min | 46 | 1.17 M | $0.51 |
| q2 big-table column | with | 10, 10, 10 | **10.0/10** | 9.0/9 | 1.9 min | 26 | 0.63 M | $0.31 |
| | without | 9, 9, 9 | 9.0/10 | 8.0/9 | 0.8 min | 23 | 0.44 M | $0.25 |
| q3 rename field | with | 9, 9, 9 | **9.0/9** | 8.0/8 | 2.9 min | 43 | 0.91 M | $0.35 |
| | without | 7, 9, 8 | 8.0/9 | 7.3/8 | 2.4 min | 50 | 1.19 M | $0.42 |

With the skills every run got every item (84/84 over 9 runs); without them, 77/84. The
skills were used: new-endpoint in 3/3 q1 runs (testing 2/3), migrations and testing in 3/3
q2 runs, api-contract in 3/3 q3 runs.

**Where the 7 missed items are** (all in the `without` runs):

| Item | Runs | Cause (from the grading logs) |
|---|---|---|
| q2 `ci_checks` | 3/3 | `ruff check` fails on the new migration/test; none of the three runs ran ruff or `make lint` (with: every run did) |
| q3 `ci_checks` | 2/3 | `ruff` again (a line too long, an unsorted import); no run ran lint |
| q3 `snapshot` | 1/3 | the hand-edited `docs/openapi.json` doesn't match the API: the contract check against the commit's snapshot fails |
| q1 `suite` | 1/3 | the agent's own test builds a refund larger than the order total and hits `ck_orders_refunded_cents_within_total`; the run finished without catching it |

**What did *not* differ:** every domain item. Without the skills Sonnet still put the role
check before validation, added the permission-matrix row, used integer `*_cents`, built a
zero-rewrite migration with `NOT VALID` + `VALIDATE` (or a constant default) and
`lock_timeout`, kept `customer_name` working in both directions and marked it deprecated:
9/9 runs on each. The repo itself teaches this: PLAN/ARCHITECTURE describe the rules, the
existing routes and migrations show the patterns, and `test_matrix_covers_every_route`
fails without a matrix row. The skill-specific items don't separate the conditions either:
with the skill-specific items removed the gap is the same (0.3, 1.0 and 0.7 items).

### Conclusion: which skills help

- **They make the work finish clean, not smarter.** On these tasks the skills' value is the
  checklist at the end: run lint, run the CI checks, refresh the snapshot with the script.
  5 of the 7 misses without skills are a CI check that the agent never ran. In a real PR
  each would be a red CI run and another round trip.
- **deskapi-migrations + deskapi-testing (q2):** the clearest gain, 10/10 vs 9/10 in every
  run; the migration design itself was equally good without the skill. They also cost
  more: 1.9 vs 0.8 min and 0.63 vs 0.44 M tokens, because the agent reads the skill and runs
  the extra checks.
- **deskapi-api-contract (q3):** 9/9 vs 8.0/9; the snapshot script avoided one hand-edited
  snapshot that didn't match, and the runs used fewer turns and tokens (43 vs 50; 0.91 vs
  1.19 M).
- **deskapi-new-endpoint (q1):** 9/9 vs 8.7/9; one failing test without it. Fewer turns
  (32 vs 46) and tokens (0.99 vs 1.17 M) with it: the templates save exploring.
- **deskapi-money:** not separable here: q1's money item passed 3/3 in both conditions.

### Limits

- 3 runs per cell: a difference of one run (q1) is not significant; q2 (3/3 vs 0/3 on one
  item) and 0 vs 7 missed items out of 84 overall are the signal.
- One model (Sonnet) and three tasks, all in this repo. With a weaker model or a repo whose
  code and docs show the patterns less well, the domain knowledge in the skills would
  matter more; this eval can't show that.
- The graders use the skills' own check scripts (as CI does). A run that never saw them
  can still pass them (it did, 3/3 on q1 money), so this doesn't favour the `with` runs by
  itself, but it means "CI green" is defined by the skills' authors.
- One reference author and one reviewer for the graders; the controls (reference 9/9,
  10/10, 10/10, 9/9; unchanged repo 3/9, 2/10, 2/9) show they accept good work and reject
  none, not that they catch every bad one.

### Rerun

```bash
cd evals/skills/quality
python3 run.py --model sonnet --runs 3 --ref <commit>   # resumes; stops on usage limits
python3 run.py --regrade                                 # after a grader change
python3 run.py --baseline --ref <commit>                 # negative control
python3 summarize.py
python3 -m pytest -q .                                    # offline tests (90)
```
