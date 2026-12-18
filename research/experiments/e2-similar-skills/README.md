# E2: what happens when two skills have similar descriptions?

| | |
|---|---|
| Date | 2026-12-18 |
| Claude Code | 2.1.332 (`claude --version`) |
| Models | `--model haiku` → `claude-haiku-5-5` (126 runs, all variants); `--model sonnet` → `claude-sonnet-5-5` (90 runs, V1, V2, V3, V5, V6). The aliases may resolve to newer models later; the resolved IDs come from each run's init event |
| Platform | macOS (Darwin 27.2) |
| Runs | 216, all ended successfully. 3 runs per variant × prompt × model |
| Cost | Claude Code's estimated API-equivalent cost (`total_cost_usd`): Haiku $0.19, Sonnet $1.78. Not billed: the runs used a subscription login and count against its usage limits |
| Raw data | [`results/raw/<model>/`](results/raw/): stream-json output per run, sanitized (see [Raw data](#raw-data)) |
| Summary | [`results/summary.md`](results/summary.md), built from the raw data by `summarize.py`. The exact SKILL.md files are in [`results/projects.txt`](results/projects.txt) |

## What we checked

The docs say the description decides when a skill is used: "The description is critical for
skill selection: Claude uses it to choose the right Skill from potentially 100+ available
Skills"
([best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices#writing-effective-descriptions)).
They advise being specific and saying both what the skill does and when to use it. We found
nothing on that page or on the [skills page](https://code.claude.com/docs/en/skills) about
what happens when two descriptions overlap, or how the model breaks a tie between them. Part B
gives us exactly that risk: several DeskAPI skills about orders and refunds.

## How

`run.py` builds one throwaway project per variant, with one or two test skills in
`.claude/skills/`.

**What the model sees:** at startup it gets each skill's name and description: "At startup,
the name and description from all Skills' YAML frontmatter are loaded into the system prompt"
([best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices#runtime-environment)).
The body arrives only when the skill is called. Our raw data shows this: the skill body
appears as a separate message after the `Skill` call, and nowhere before it. So name and
description are the only things a variant changes.

**Skill body:** every skill has the same body: "Reply with exactly this one line …
`SKILL-<code> (<name>)`".

| Variant | Skills (name: description) | Question |
|---|---|---|
| V0 single-clear | `refund-status`: clear, says what it is for and not for | Baseline: does one skill fire when it should, and stay quiet otherwise? |
| V1 pair-clear | `refund-status` + `refund-calculator`, both clear with "not for …" | The good case |
| V2 pair-vague | the same names; descriptions "Help with refunds for DeskAPI orders." / "Handle DeskAPI order refund questions." | Can meaningful names make up for vague descriptions? |
| V3 vague-neutral | `refund-helper-1` / `refund-helper-2`, the V2 descriptions | With nothing to tell them apart, what decides? |
| V4 = V3 swapped | the two descriptions swapped between the names | Does the pick follow the wording or the name? |
| V5 vague-fruit | `refund-helper-fig` / `refund-helper-kiwi`, the V2 descriptions | Added after V3/V4, see below |
| V6 = V5 swapped | the two descriptions swapped | As V4 |

**Prompts:**
- `a1`, `a2`: about past refunds; they fit `refund-status`.
- `b1`, `b2`: ask for a new refund amount; they fit `refund-calculator`.
- `amb`: ambiguous ("Can you deal with the refund on order 1042?").
- `ctrl`: the control ("Write a two-line poem about autumn.").

**Signals:**
1. **Primary:** the `Skill` tool calls in the stream-json output, meaning which skill was
   called and in what order.
2. **Secondary:** whether the final answer contains the called skill's codeword.

**Isolation:**

| Flag | Effect |
|---|---|
| `--setting-sources project` | User and local settings files are not read |
| `--strict-mcp-config --mcp-config '{"mcpServers":{}}'` | No MCP servers (init: `mcp_servers_count: 0`) |
| `--tools Skill --allowedTools Skill` | `Skill` is the only built-in tool on offer (init: `tools: ["Skill"]` in all 216 runs), and it needs no permission prompt |
| `--no-session-persistence`, `--max-budget-usd 0.30` | Nothing is saved, and each run stops at an estimated $0.30 |

**What still loaded.** These were listed in every run's init event:
- **22 other skills** (`other_skills_count`), built-in or from the plugins installed on the test
  machine;
- **5 plugins and 7 agents** (`plugins_count`, `agents_count`);
- **59 or 60 commands** (`slash_commands_count`). The count differed between runs; we don't know
  why.

`--setting-sources` controls which settings files are read. Installed plugins still loaded
under it. We could not switch the extra skills off. Two flags were ruled out. We did not try
either; both reasons come from `claude --help` (2.1.332):
- `--disable-slash-commands` is described as "Disable all skills and commands", which would
  remove the test skills too.
- Under `--bare`, "Anthropic auth is strictly ANTHROPIC_API_KEY or apiKeyHelper via
  --settings (OAuth and keychain are never read)", so a subscription login can't be used.

The extra skills are part of the realistic setting, since our own skills will compete with
them too. None of them was ever called (0 of 216 runs).

**Rerun.** You need `claude` on PATH and logged in, Python 3.10+, and macOS or Linux.

```bash
python3 run.py --runs 3 --model haiku
python3 run.py --runs 3 --model sonnet --variants v1-pair-clear,v2-pair-vague,v3-vague-neutral,v5-vague-fruit,v6-vague-fruit-swapped
python3 summarize.py      # leak check, then results/summary.md
```

`run.py` skips any run whose file already ends successfully. After changing a description or
updating Claude Code, delete `results/raw/<model>/` to start from scratch.

## Results

**Right pick** means the prompt had one right skill, and that skill was the only one called.
The refund columns count only the `a` and `b` prompts, 4 prompts × 3 runs = 12 per variant.
The control prompt is reported on its own row.

| Variant | Haiku, refund prompts | Sonnet, refund prompts | Notes |
|---|---|---|---|
| V0 single-clear | 11/12 | — | `a` prompts 6/6. On `b` (no fitting skill) the status skill fired once, on a "work out the refund" prompt it says it is not for |
| V1 pair-clear | 12/12 | 12/12 | |
| V2 pair-vague | 11/12 | 12/12 | The one Haiku miss called both skills |
| Control prompt, every variant | 21/21 none | 15/15 none | No skill ever fired on the poem prompt |

**Ambiguous prompt.** In V1 and V2, the two variants with meaningful names, the pick was
`refund-status` in 11 of 12 runs. The exception was Haiku in V2, which picked `calc` once.

**Tie between vague descriptions (V3–V6, all non-control prompts: a, b and ambiguous):**

| Pair | Model | Picked first, by name | Picked first, by wording |
|---|---|---|---|
| V3 + V4 (`helper-1` / `helper-2`) | Haiku | helper-1 30, helper-2 0 | "Handle…" 15, "Help with…" 15 |
| V3 only (Sonnet did not run the swapped V4) | Sonnet | helper-1 15, helper-2 0 | — (V3 alone can't separate name from wording) |
| V5 + V6 (`fig` / `kiwi`) | Haiku | fig 27, kiwi 3 | "Handle…" 16, "Help with…" 14 |
| V5 + V6 (`fig` / `kiwi`) | Sonnet | fig 28, kiwi 2 | "Handle…" 15, "Help with…" 15 |

Swapping the descriptions did not move the pick. The skill whose name sorts first kept
winning: 100 of 105 tie picks.

**Order in the init event.** It is the same in every run and is not creation order. In V1 and
V2, `refund-calculator` comes before `refund-status`, although `run.py` creates `status`
first. In all three name pairs the order matches alphabetical order.

**Why V5/V6 were added.** In V3/V4, `helper-1` was both first in that list and named "1". In
V5/V6, `fig` sorts first but has no order in its meaning, and it still won 55 of 60. So a
numeral in the name is not what decides. What remains is either the position in the list or
something about the name that sorts first. This experiment cannot tell those two apart,
because the name that sorts first is always listed first.

**Several skills in one run:**
- **Second test skill.** Over the variants both models ran (V1, V2, V3, V5, V6), Haiku called
  a second test skill after the first in 6 of 90 runs; Sonnet did in 0 of 90. Haiku did it
  once more in V4, for 7 of 126 in all.
- **Same skill twice.** Haiku called the same skill twice in 8 runs; Sonnet never did.

**Following the skill once it was called (secondary).**
- **Rates:** Sonnet answered with the codeword in all 75 runs that called a test skill. Haiku
  did in 48 of 100.
- **What Haiku did in the other 52 runs.** The answers show three behaviours, often mixed:
  - It ignored the stub because "reply with a code line" doesn't answer a refund question,
    and said so. Example: "The refund-status skill returned instructions to reply with a fixed
    line and stop using tools. That doesn't match your request, so I ignored it."
  - It tried tools that were not on offer: 57 calls to Bash, Read, Grep and Glob, all
    rejected with "No such tool available". That also broke the stub's "do not call any other
    tools".
  - It treated the stub as if the skill had returned nothing ("the skill didn't run").
- **Missing explanation.** In all but one of the 52 runs, the answer explained why the
  codeword was missing. In the other run, Haiku answered the question with a generic refund
  formula instead.
- **What this measures:** how strictly a model obeys an unhelpful stub skill, not how well
  it follows a useful one.

## Conclusions

1. **Clear descriptions worked.** With "what it is for" and "not for", both models picked the
   right one of two refund skills in 24 of 24 refund-prompt runs (V1). Separately, no skill
   fired on the unrelated prompt in any variant (36 of 36).
2. **Descriptive names rescued vague descriptions in this test (V2: 23 of 24 refund-prompt
   runs).** The names `refund-status` and `refund-calculator` said what the descriptions
   didn't. Don't rely on this: our names here were unusually telling, and the one Haiku miss
   called both skills.
3. **When the descriptions gave nothing to choose by, the wording didn't decide (V3–V6).**
   - Swapping the two descriptions did not move the pick.
   - The skill whose name sorts first, which is also the one listed first in the init event,
     won 100 of 105 tie picks across both models.
   - We cannot tell whether list position or the name itself decided.
   - In these two name pairs, the other skill was almost never picked. A miss that consistent
     is easy to overlook.
   - The order effect showed only when the descriptions meant the same thing. With
     meaningful names, the second-listed `refund-status` won the ambiguous prompt in 11 of 12
     runs.
4. **A single skill can overreach (V0).** With no better skill on offer, `refund-status` fired
   once on a "work out the refund" prompt, despite its "not for" clause (Haiku, 1 of 6 runs
   of the calculation prompts).
5. **Haiku was the noisier model.** On the variants both models ran, Haiku called a second
   test skill in 6 of 90 runs and Sonnet in 0 of 90. Haiku also often ignored a stub skill.
   With 3 runs per cell this is a direction, not a measured rate.

**For the team (Part B):**
- **Write descriptions as a pair.** Each one should say what it is for and what it is not
  for, and name the sibling skill. Use the words users actually type ("was it refunded?" vs
  "how much should we refund?").
- **Give skills names that say what they do.** Never use numbered or generic names
  (`helper-1`, `refund-tools`).
- **Merge skills that you can't describe apart.** Otherwise one of them may in practice never
  trigger.
- **Test triggering with prompts per skill plus negatives**, the way this experiment does. The
  Part B trigger evals will reuse this harness.

## Limits

- **Small sample.** 3 runs per cell. The rates are indicative, not precise: 11/12 vs 12/12 is
  within noise.
- **Two models, one version, macOS only, non-interactive `claude -p` only.** Interactive
  sessions may differ.
- **Sonnet did not run V0 or V4.** V5/V6 cover the swap question for Sonnet.
- **Single-turn English prompts, and only one domain (refunds).** "Right" is our own judgement
  of which skill fits. It is written in `summarize.py` (`EXPECTED`).
- **Only 2 name pairs test the tie.** In both, the name that sorts first was also listed
  first, so position and name can't be separated. We read the order from the init event;
  we cannot see the exact order inside the model's prompt.
- **Untested conditions:**
  - description length close to the listing limit;
  - many more skills (the [skills page](https://code.claude.com/docs/en/skills) describes a
    character budget for the skill listing; not tested here);
  - `when_to_use`;
  - skills from different scopes (user vs project) that overlap.
- **The extra built-in and plugin skills were present in every run.** A different set could
  change the picks.
- **The "followed" check has blind spots:**
  - It is a substring match on the codeword of the first test skill called. In the 7 runs
    with two test skills, the first is not always the one that shaped the answer.
  - The "Pick" column collapses repeated calls of the same skill into one pick. That happened
    in 8 Haiku runs; `summary.md` reports the count.

## Raw data

[`sanitize.py`](sanitize.py) is adapted from E1's. It applies the following before anything is
written:

- **Paths.** Machine paths become `$E2_TMP`, `-E2_TMP`, `$SCRATCH` and `~`.
- **Account data.** `rate_limit_event` lines are dropped. In `system/init`, MCP servers,
  plugins, agents and commands are reduced to counts, and MCP tool names are removed.
- **Skills.** In `system/init`, the test skills are kept by name (`test_skills`) and all
  other skills become `other_skills_count`.

Sanitizing is idempotent. `python3 sanitize.py` exits 1 on any leak (paths, emails, usage
data, connector or plugin names), and `summarize.py` refuses to run if that check fails. The
check covers `results/`. Local `__pycache__/` folders are git-ignored.
