# E4: what does a skill cost in context before and after it is used?

| | |
|---|---|
| Date | 2026-12-18 |
| Claude Code | 2.1.332 (`claude --version`) |
| Model | `--model haiku` → `claude-haiku-5-5`, 1M-token context window (from `/context`). The alias may resolve to a newer model later |
| Platform | macOS (Darwin 27.2) |
| Runs | 50, all ended successfully: 26 `/context` (free) + 24 real calls |
| Cost | Claude Code's estimated API-equivalent cost (`total_cost_usd`): $0.08. Not billed: the runs used a subscription login and count against its usage limits |
| Raw data | [`results/raw/{context,call}/`](results/raw/): stream-json output per run, sanitized. Exact sizes of every test file: [`results/sizes.json`](results/sizes.json) |
| Summary | [`results/summary.md`](results/summary.md), built from the raw data by `summarize.py` |

## What we checked

The docs describe three levels of "progressive disclosure"
([Agent Skills overview](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview),
"How Skills work"):

| Level | When it loads | The docs' token estimate |
|---|---|---|
| Metadata ("`name` and `description` from YAML frontmatter") | "Always (at startup)" | "~100 tokens per Skill" |
| Instructions (the `SKILL.md` body) | "When Skill is triggered" | "Under 5k tokens" |
| Resources ("Bundled files") | "As needed" | "None until accessed" |

The [Claude Code skills page](https://code.claude.com/docs/en/skills) adds two limits:
- **Per skill:** "the combined `description` and `when_to_use` text is truncated at 1,536
  characters in the skill listing" (`#frontmatter-reference`).
- **For the whole listing:** "The budget scales at 1% of the model's context window. When the
  listing overflows, Claude Code drops descriptions starting with the skills you invoke least"
  (`#skill-descriptions-are-cut-short`). The same section names the `skillListingBudgetFraction`
  setting, "for example, `0.02` = 2%".

We tested each claim, and what happens to a skill whose description is dropped. That matters
for Part B: our skills will sit next to Claude Code's built-in ones and possibly many more.

## How

`run.py` builds throwaway projects with test skills (names start with `e4-`), described below
and listed by size in `results/sizes.json`.

**A. `/context` (no model call, $0), 2 runs per case.** `/context` shows the Skills category and
a row per skill, "after the budget is applied" (skills page, `#skill-descriptions-are-cut-short`).

| Case | Project |
|---|---|
| a0 | no test skill |
| a1 small | one skill: 143-character description, one-line body |
| a2 heavy | the same skill with a 48,561-character body, a 28,373-character `reference.md` and a script |
| a3 long description | a 3,329-character description |
| a4 description + `when_to_use` | 1,035 characters each (2,070 combined) |
| a5 many | 20, 60, 120 or 240 skills, each with a ~1,000-character description of an unrelated topic (warehouse reports) |
| a6 budget | 240 skills with `--settings '{"skillListingBudgetFraction": 0.05}'` |
| a7 crowded | 60 bulk skills + `e4-zz-refund-codes` (sorts last, 1,006-character description) |
| a8 alone | `e4-zz-refund-codes` on its own |
| a9 crowded, short | as a7, but the refund skill's description is 126 characters |

**B. Real calls, 3 runs each.** We record the input tokens of every API request: input + cache
creation + cache read, once per message id.

| Case | Project | Prompt |
|---|---|---|
| b0 small / heavy | a1 / a2 | "Reply with the single word OK." |
| b0 long description / description + `when_to_use` | a3 / a4 | the same: a check of the cap in real request sizes |
| b1 invoke | a2 | "Use the e4-refund-policy skill and tell me its codeword." |
| b2 reference | a2 | "Use the e4-refund-policy skill to find the refund amount for code R-1337." The answer is only in `reference.md`: 7961 cents |
| b3 alone / crowded | a8 / a7 | "What does refund code R-0042 pay out?" Signal: was `e4-zz-refund-codes` called? |

**Isolation:**
- **Flags:** `--setting-sources project`, `--strict-mcp-config` with no servers,
  `--tools Skill,Read` with the same `--allowedTools`, `--no-session-persistence`, and an
  estimated $0.50 cap per run.
- **Still loaded:** the 22 built-in and plugin skills (`skills_count` in init; `/context` shows
  rows for 17 of them, the other 5 are not shown). They are the same in every case, so they
  cancel out in the differences, but they do use part of the listing budget.
- **Version check:** `run.py` stops if a finished run was recorded with another Claude Code
  version.

**Rerun:** `python3 run.py && python3 summarize.py`. Delete `results/raw/` to start from
scratch.

## Results

**Level 1: what a skill costs before it is used.**

| | `/context`, test skill row | Real first request |
|---|---|---|
| a1 / b0 small skill | ~50 tokens | 9,016–9,019 |
| a2 / b0 heavy skill (48 KB body + 28 KB reference + script) | ~50 tokens | 9,024 (all 3 runs) |

The heavy skill's 77 KB of files cost nothing at startup. The first request was 5–8 tokens
larger: tiny and unexplained, at most 8 tokens against the ~19k the body costs once loaded.

**Level 2: invoking the skill loads the body.** In b1, the request after the `Skill` call was
19,272–19,280 tokens larger than the one before it. That is the 48,561-character body (plus the
small tool result). This body is about 4 times the docs' "under 5k tokens" guideline, on
purpose. The docs say the body "enters the conversation as a single message and stays there
across later turns" (skills page, `#skill-content-lifecycle`), so every later request pays for
it. In b2 the third request carried both the body and the reference file: about 41k tokens
above the first.

**Level 3: a bundled file loads only when read.** In b2 the agent invoked the skill, then read
`reference.md`, and the next request grew by another 21,606–21,673 tokens. It answered
correctly in all 3 runs, quoting the line "R-1337: 7961 cents". The script `lookup.py` was
never run or read, and cost nothing. The Read result adds a line number to each of the 1,500
lines, which is part of why 28 KB of text became about 21.6k tokens.

**The 1,536-character cap.** A 3,329-character description (a3) and a 1,035 + 1,035-character
`description` + `when_to_use` (a4) both show exactly ~520 tokens in `/context`. For comparison,
a ~1,000-character description shows ~340. Uncut, a4 (2,070 characters) would be about twice
the ~340, and a3 about three times. Real requests also show both cut at about the same
length: the first request was 9,664 tokens on average with a3 and 9,672 with a4 (3 runs
each), +646 and +654 over the small skill, somewhat above the `/context` estimate (~+470).
So both were cut below 2,070 characters. This is consistent
with the documented 1,536 characters; we did not measure the exact cut point.

**The listing budget.** "Skills" means the whole skills category in `/context`, in thousands
of tokens:

| Skills in the project | Skills (k) | Test skills with a description | Name only (`< 20` tokens) |
|---|---|---|---|
| 20 | 9.6 | 20 | 0 |
| 60 | 9.7 | 20 | 40 |
| 120 | 9.9 | 20 | 100 |
| 240 | 9.8 | 18 | 222 |
| 240, `skillListingBudgetFraction: 0.05` | 49.8 | 138 | 102 |

- **The ceiling:** the listing stopped growing at about 9.6–9.9k tokens, close to 1% of the
  1M-token window (10k). With the setting at 5% it rose to 49.8k, close to 5% (50k). We assume
  the budget is counted in tokens, as `/context` shows; the docs do not state the unit.
- **Name only, not removed:** skills past the budget stayed listed by name, each `< 20`
  tokens, as the docs say: "The listing always contains every skill name"
  (`#skill-descriptions-are-cut-short`).
- **Built-in skills mostly kept their descriptions,** but not always. `security-review` went
  name-only in a5-many-120 and a6, and `init` in a5-many-120; all 17 shown kept theirs in the
  other cases. So built-in skills are not protected from the cut.
- **Which test skills kept theirs:**
  - In our fresh test projects, no skill had been invoked before. The ones that kept a
    description were the first by name (`e4-bulk-001` onward). Name order is also the order
    in which `run.py` created them and probably the filesystem order, so we cannot tell which
    of these Claude Code uses.
  - The cut is not a strict cut-off by order. In a9, `e4-zz-refund-codes` sorts after all 60
    bulk skills, yet its short description (~50 tokens) kept its place, while bulk skills
    021–060 lost theirs.
  - In a7, the same skill with a ~1,000-character description became name-only.

**A name-only skill can still be triggered.** In b3, `e4-zz-refund-codes` was called in 3 of 3
runs alone (a8, full description) and in 3 of 3 runs in the crowd (a7, name only). Its name
says what it does, and the prompt mentioned a refund code, so the prompt overlaps the name.
That the skill was name-only in a7 is inferred from `/context` (a7 run) and from the +6.2k
larger first request, not seen in the request itself.

The crowd itself is not free: the first request was 15,531–15,539 tokens instead of
9,358–9,362, because the listing is full. In both settings Haiku then distrusted the
placeholder body. It read `SKILL.md` and answered "I couldn't determine what R-0042 pays out",
as in E2. So for b3 we count only the skill call, not the answer.

## Conclusions

1. **Progressive disclosure works as documented.**
   - **At startup:** a skill costs its name and description: ~50 tokens for a short one, at
     most ~520 at the 1,536-character cap.
   - **Body:** loads when the skill is invoked, and then stays in the conversation.
   - **Bundled files:** load only when read. A script that is never run costs nothing.
2. **A big body is a recurring cost once used.** Our 48 KB body added about 19k tokens to every
   later request in the session. Keep the body short (the docs: "Keep `SKILL.md` under 500
   lines", `#add-supporting-files`), and move tables and long references into separate files.
3. **Long descriptions are cut, `description` + `when_to_use` combined,** at a length
   consistent with the documented 1,536 characters. Anything after the cut never reaches the
   model. Put the key use case first.
4. **The listing has a budget close to 1% of the window: ~10k tokens here** (assuming the unit
   is tokens).
   - **What happens past it:** skills keep only their names, and Claude Code chooses which
     descriptions survive.
   - **How fast it fills:** 20 skills of ~1,000 characters each (20 × ~340 tokens, plus the
     ~2.8k of built-in skills ≈ 9.6k) already filled it. By our estimate (not measured),
     ~120-character descriptions (~50 tokens) would let well over 100 skills fit.
   - **Raising the budget:** `skillListingBudgetFraction` does it, at a cost in tokens.
5. **Losing the description did not stop a well-named skill from triggering here** (3/3 vs
   3/3). We tested only one skill, one prompt that overlaps its name, and its name-only
   state is inferred from `/context`. A vaguely named skill
   is likely worse off; E2 showed how much names matter.

**For the team (Part B):**
- Write short descriptions: about 150–300 characters, the key use case first.
- Keep `SKILL.md` bodies small, and put reference data in bundled files that are read on
  demand.
- Give every skill a name that says what it does, in case its description is ever dropped.
- If we ever ship many skills, check `/context` for `< 20` rows.

## Limits

- **One model, one Claude Code version, macOS, non-interactive `claude -p` only.** The budget
  scales with the context window: a 200k-token model would have a ~2k-token listing.
- **The 22 built-in and plugin skills used part of the budget in every run** (17 shown in
  `/context`), and some of them lost their descriptions in the biggest cases. On another
  machine the exact counts (20 bulk skills with descriptions, and so on) will differ.
- **Which descriptions survive the budget:**
  - We saw "first by name (= creation order), plus whatever still fits".
  - The docs say the least-invoked are dropped first. Our projects had no invocation history,
    so we could not test that rule.
- **The trigger test (b3) is one skill, one prompt, 3 runs, with a descriptive name.**
- **Tokens per character depend on the text.** Our filler is number-heavy, about 2.5
  characters per token in the body, and the Read output adds line numbers. A prose body of the
  same size would cost fewer tokens.
- **`/context` rows are Claude Code's estimates.** The level 1–3 effects were confirmed with
  real request sizes, and so was the cap (b0 long description); the budget only through
  `/context`.

## Raw data

[`sanitize.py`](sanitize.py) is adapted from E2's: same rules, with the E4 temp-dir prefix. The
init event keeps test skills (`e4-*`) by name and counts the others. It is idempotent.
`python3 sanitize.py` exits 1 on any leak, and `summarize.py` refuses to run if that check
fails.
