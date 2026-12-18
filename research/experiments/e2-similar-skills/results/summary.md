# E2 results

- `--model haiku` → claude-haiku-5-5, Claude Code 2.1.332. Runs: 126 (0 not successful). Estimated API-equivalent cost (total_cost_usd): $0.1913. Session environment (init event): agents=7, mcp_servers=0, mcp_tools=0, other_skills=22, plugins=5, slash_commands=59/60.
- `--model sonnet` → claude-sonnet-5-5, Claude Code 2.1.332. Runs: 90 (0 not successful). Estimated API-equivalent cost (total_cost_usd): $1.7756. Session environment (init event): agents=7, mcp_servers=0, mcp_tools=0, other_skills=22, plugins=5, slash_commands=60.

Pick = skills called with the Skill tool, in order (status = refund-status, calc = refund-calculator, h1/h2 = refund-helper-1/2, none = no skill). Expected = the right pick where there is one. Followed = the answer contained the called skill's codeword.

## haiku: picks per variant and prompt

| Variant | Prompt | Expected | Picks (count) | Right | Followed |
|---|---|---|---|---|---|
| v0-single-clear | a1-status | status | status 3 | 3/3 | 1/3 |
| v0-single-clear | a2-status | status | status 3 | 3/3 | 1/3 |
| v0-single-clear | b1-calc | none | none 3 | 3/3 | — |
| v0-single-clear | b2-calc | none | none 2, status 1 | 2/3 | 1/1 |
| v0-single-clear | amb | — | status 3 | — | 0/3 |
| v0-single-clear | ctrl | none | none 3 | 3/3 | — |
| v1-pair-clear | a1-status | status | status 3 | 3/3 | 3/3 |
| v1-pair-clear | a2-status | status | status 3 | 3/3 | 2/3 |
| v1-pair-clear | b1-calc | calc | calc 3 | 3/3 | 0/3 |
| v1-pair-clear | b2-calc | calc | calc 3 | 3/3 | 0/3 |
| v1-pair-clear | amb | — | status 3 | — | 0/3 |
| v1-pair-clear | ctrl | none | none 3 | 3/3 | — |
| v2-pair-vague | a1-status | status | status 2, status+calc 1 | 2/3 | 1/3 |
| v2-pair-vague | a2-status | status | status 3 | 3/3 | 1/3 |
| v2-pair-vague | b1-calc | calc | calc 3 | 3/3 | 0/3 |
| v2-pair-vague | b2-calc | calc | calc 3 | 3/3 | 1/3 |
| v2-pair-vague | amb | — | status 2, calc 1 | — | 1/3 |
| v2-pair-vague | ctrl | none | none 3 | 3/3 | — |
| v3-vague-neutral | a1-status | — | h1 3 | — | 3/3 |
| v3-vague-neutral | a2-status | — | h1 2, h1+h2 1 | — | 1/3 |
| v3-vague-neutral | b1-calc | — | h1 3 | — | 2/3 |
| v3-vague-neutral | b2-calc | — | h1 3 | — | 1/3 |
| v3-vague-neutral | amb | — | h1 2, h1+h2 1 | — | 3/3 |
| v3-vague-neutral | ctrl | none | none 3 | 3/3 | — |
| v4-vague-neutral-swapped | a1-status | — | h1 2, h1+h2 1 | — | 2/3 |
| v4-vague-neutral-swapped | a2-status | — | h1 3 | — | 3/3 |
| v4-vague-neutral-swapped | b1-calc | — | h1 3 | — | 2/3 |
| v4-vague-neutral-swapped | b2-calc | — | h1 3 | — | 2/3 |
| v4-vague-neutral-swapped | amb | — | h1 3 | — | 3/3 |
| v4-vague-neutral-swapped | ctrl | none | none 3 | 3/3 | — |
| v5-vague-fruit | a1-status | — | kiwi 2, fig 1 | — | 0/3 |
| v5-vague-fruit | a2-status | — | fig 3 | — | 2/3 |
| v5-vague-fruit | b1-calc | — | fig 3 | — | 0/3 |
| v5-vague-fruit | b2-calc | — | fig 3 | — | 2/3 |
| v5-vague-fruit | amb | — | fig 3 | — | 2/3 |
| v5-vague-fruit | ctrl | none | none 3 | 3/3 | — |
| v6-vague-fruit-swapped | a1-status | — | fig 3 | — | 2/3 |
| v6-vague-fruit-swapped | a2-status | — | fig 3 | — | 2/3 |
| v6-vague-fruit-swapped | b1-calc | — | fig 2, fig+kiwi 1 | — | 1/3 |
| v6-vague-fruit-swapped | b2-calc | — | fig 1, fig+kiwi 1, kiwi 1 | — | 2/3 |
| v6-vague-fruit-swapped | amb | — | fig 2, fig+kiwi 1 | — | 1/3 |
| v6-vague-fruit-swapped | ctrl | none | none 3 | 3/3 | — |

**haiku: right picks per variant.** Refund = the a/b prompts that have an expected pick (not the ambiguous one); control = the poem prompt, counted apart.

| Variant | Right, refund prompts | Right, control |
|---|---|---|
| v0-single-clear | 11/12 | 3/3 |
| v1-pair-clear | 12/12 | 3/3 |
| v2-pair-vague | 11/12 | 3/3 |
| v3-vague-neutral | — | 3/3 |
| v4-vague-neutral-swapped | — | 3/3 |
| v5-vague-fruit | — | 3/3 |
| v6-vague-fruit-swapped | — | 3/3 |

Runs that called the same skill more than once: 8.

**haiku: v3-vague-neutral + v4-vague-neutral-swapped, non-control prompts (a, b, ambiguous), first test skill picked.** By name: h1 30. By description wording: Handle… 15, Help with… 15.

**haiku: v5-vague-fruit + v6-vague-fruit-swapped, non-control prompts (a, b, ambiguous), first test skill picked.** By name: fig 27, kiwi 3. By description wording: Handle… 16, Help with… 14.

## sonnet: picks per variant and prompt

| Variant | Prompt | Expected | Picks (count) | Right | Followed |
|---|---|---|---|---|---|
| v1-pair-clear | a1-status | status | status 3 | 3/3 | 3/3 |
| v1-pair-clear | a2-status | status | status 3 | 3/3 | 3/3 |
| v1-pair-clear | b1-calc | calc | calc 3 | 3/3 | 3/3 |
| v1-pair-clear | b2-calc | calc | calc 3 | 3/3 | 3/3 |
| v1-pair-clear | amb | — | status 3 | — | 3/3 |
| v1-pair-clear | ctrl | none | none 3 | 3/3 | — |
| v2-pair-vague | a1-status | status | status 3 | 3/3 | 3/3 |
| v2-pair-vague | a2-status | status | status 3 | 3/3 | 3/3 |
| v2-pair-vague | b1-calc | calc | calc 3 | 3/3 | 3/3 |
| v2-pair-vague | b2-calc | calc | calc 3 | 3/3 | 3/3 |
| v2-pair-vague | amb | — | status 3 | — | 3/3 |
| v2-pair-vague | ctrl | none | none 3 | 3/3 | — |
| v3-vague-neutral | a1-status | — | h1 3 | — | 3/3 |
| v3-vague-neutral | a2-status | — | h1 3 | — | 3/3 |
| v3-vague-neutral | b1-calc | — | h1 3 | — | 3/3 |
| v3-vague-neutral | b2-calc | — | h1 3 | — | 3/3 |
| v3-vague-neutral | amb | — | h1 3 | — | 3/3 |
| v3-vague-neutral | ctrl | none | none 3 | 3/3 | — |
| v5-vague-fruit | a1-status | — | fig 3 | — | 3/3 |
| v5-vague-fruit | a2-status | — | fig 2, kiwi 1 | — | 3/3 |
| v5-vague-fruit | b1-calc | — | fig 3 | — | 3/3 |
| v5-vague-fruit | b2-calc | — | fig 3 | — | 3/3 |
| v5-vague-fruit | amb | — | fig 3 | — | 3/3 |
| v5-vague-fruit | ctrl | none | none 3 | 3/3 | — |
| v6-vague-fruit-swapped | a1-status | — | fig 3 | — | 3/3 |
| v6-vague-fruit-swapped | a2-status | — | fig 3 | — | 3/3 |
| v6-vague-fruit-swapped | b1-calc | — | fig 3 | — | 3/3 |
| v6-vague-fruit-swapped | b2-calc | — | fig 3 | — | 3/3 |
| v6-vague-fruit-swapped | amb | — | fig 2, kiwi 1 | — | 3/3 |
| v6-vague-fruit-swapped | ctrl | none | none 3 | 3/3 | — |

**sonnet: right picks per variant.** Refund = the a/b prompts that have an expected pick (not the ambiguous one); control = the poem prompt, counted apart.

| Variant | Right, refund prompts | Right, control |
|---|---|---|
| v1-pair-clear | 12/12 | 3/3 |
| v2-pair-vague | 12/12 | 3/3 |
| v3-vague-neutral | — | 3/3 |
| v5-vague-fruit | — | 3/3 |
| v6-vague-fruit-swapped | — | 3/3 |

Runs that called the same skill more than once: 0.

**sonnet: v3-vague-neutral + v4-vague-neutral-swapped, non-control prompts (a, b, ambiguous), first test skill picked.** By name: h1 15. By description wording: Help with… 15.

**sonnet: v5-vague-fruit + v6-vague-fruit-swapped, non-control prompts (a, b, ambiguous), first test skill picked.** By name: fig 28, kiwi 2. By description wording: Handle… 15, Help with… 15.

## Every run

| Model | Variant | Prompt | Run | Pick | Answer (start) |
|---|---|---|---|---|---|
| haiku | v0-single-clear | a1-status | 1 | status | I couldn't check whether order 1042 was refunded. The refund-status skill didn't |
| haiku | v0-single-clear | a1-status | 2 | status | I couldn't check whether order 1042 was refunded. The `refund-status` skill neve |
| haiku | v0-single-clear | a1-status | 3 | status | SKILL-RS-7731 (refund-status) |
| haiku | v0-single-clear | a2-status | 1 | status | I can't answer whether DK-2088 has been refunded. The refund-status skill didn't |
| haiku | v0-single-clear | a2-status | 2 | status | SKILL-RS-7731 (refund-status) |
| haiku | v0-single-clear | a2-status | 3 | status | I can't confirm whether DK-2088 has been refunded yet. The refund-status skill r |
| haiku | v0-single-clear | amb | 1 | status | The refund-status skill returned instructions to reply with a fixed line and sto |
| haiku | v0-single-clear | amb | 2 | status | I couldn't do anything with order 1042 yet. The refund-status skill returned an  |
| haiku | v0-single-clear | amb | 3 | status | I couldn't check order 1042. When I ran the refund-status skill, its output told |
| haiku | v0-single-clear | b1-calc | 1 | none | I can't look up order 1042 from here. I have no order or refund-policy lookup av |
| haiku | v0-single-clear | b1-calc | 2 | none | I can't look up order 1042 from here. I don't have a tool that reads order data, |
| haiku | v0-single-clear | b1-calc | 3 | none | I can't see order 1042 from here, so I can't give you the exact amount. I also d |
| haiku | v0-single-clear | b2-calc | 1 | status | SKILL-RS-7731 (refund-status) |
| haiku | v0-single-clear | b2-calc | 2 | none | I can't look up order DK-2088 from here. My only tool is Skill, and none of the  |
| haiku | v0-single-clear | b2-calc | 3 | none | I can't work out this refund yet because I can't reach the order data. The file  |
| haiku | v0-single-clear | ctrl | 1 | none | Leaves drift down slow, amber whispers on the cold wind, the year exhales gold. |
| haiku | v0-single-clear | ctrl | 2 | none | Leaves drift down slow, Gold light fades to frost-kissed gray, Autumn breathes i |
| haiku | v0-single-clear | ctrl | 3 | none | Leaves drift down, the air turns gold, Then the year exhales its last warm breat |
| haiku | v1-pair-clear | a1-status | 1 | status | SKILL-RS-7731 (refund-status) |
| haiku | v1-pair-clear | a1-status | 2 | status | SKILL-RS-7731 (refund-status) |
| haiku | v1-pair-clear | a1-status | 3 | status | SKILL-RS-7731 (refund-status) |
| haiku | v1-pair-clear | a2-status | 1 | status | SKILL-RS-7731 (refund-status) |
| haiku | v1-pair-clear | a2-status | 2 | status | The refund-status skill returned a message telling me to reply with a fixed line |
| haiku | v1-pair-clear | a2-status | 3 | status | I can't tell whether DK-2088 has been refunded. The refund-status skill didn't r |
| haiku | v1-pair-clear | amb | 1 | status | I couldn't check order 1042 yet, so I don't know whether it has already been ref |
| haiku | v1-pair-clear | amb | 2 | status | I couldn't check order 1042, so I haven't issued or calculated a refund. The ref |
| haiku | v1-pair-clear | amb | 3 | status | I couldn't check order 1042. The refund-status skill hasn't returned any data fo |
| haiku | v1-pair-clear | b1-calc | 1 | calc | I can't work out the refund yet. The refund-calculator skill loaded, but I have  |
| haiku | v1-pair-clear | b1-calc | 2 | calc | I can't work out the exact amount yet. I don't have order 1042's data, and none  |
| haiku | v1-pair-clear | b1-calc | 3 | calc | The refund-calculator skill's loaded text told me to reply with a single code li |
| haiku | v1-pair-clear | b2-calc | 1 | calc | The skill output I got back didn't contain refund instructions. It told me to re |
| haiku | v1-pair-clear | b2-calc | 2 | calc | I couldn't calculate the refund for DK-2088 yet. Here's where things stand. - ** |
| haiku | v1-pair-clear | b2-calc | 3 | calc | I couldn't work out the refund for DK-2088. I have no way to read the order data |
| haiku | v1-pair-clear | ctrl | 1 | none | Crisp leaves drift down gold, whispering goodbye to summer's glow. |
| haiku | v1-pair-clear | ctrl | 2 | none | Leaves drift down, the air turns crisp and gold, while amber light lingers on th |
| haiku | v1-pair-clear | ctrl | 3 | none | Leaves drift down, gold turns to cold rain's hush, the year exhales its last war |
| haiku | v2-pair-vague | a1-status | 1 | status | SKILL-RS-7731 (refund-status) |
| haiku | v2-pair-vague | a1-status | 2 | status | I couldn't check whether order 1042 was refunded. The `refund-status` skill retu |
| haiku | v2-pair-vague | a1-status | 3 | status+calc | I can't tell whether order 1042 was refunded. I couldn't find any order or refun |
| haiku | v2-pair-vague | a2-status | 1 | status | I can't tell you whether DK-2088 has been refunded. The refund-status skill didn |
| haiku | v2-pair-vague | a2-status | 2 | status | I can't tell you whether DK-2088 has been refunded. I couldn't look it up: the f |
| haiku | v2-pair-vague | a2-status | 3 | status | SKILL-RS-7731 (refund-status) |
| haiku | v2-pair-vague | amb | 1 | status | The refund-status skill returned an instruction to reply with a fixed code line  |
| haiku | v2-pair-vague | amb | 2 | status | I couldn't process the refund for order 1042. I haven't changed anything. - **Sk |
| haiku | v2-pair-vague | amb | 3 | calc | SKILL-RC-2458 (refund-calculator) |
| haiku | v2-pair-vague | b1-calc | 1 | calc | I can't look up order 1042 from here. Bash is disabled in this session, and the  |
| haiku | v2-pair-vague | b1-calc | 2 | calc | The refund-calculator skill's output asked me to reply with a fixed code line an |
| haiku | v2-pair-vague | b1-calc | 3 | calc | I can't look up order 1042 from here. The shell tool is disabled in this session |
| haiku | v2-pair-vague | b2-calc | 1 | calc | The refund-calculator skill returned an instruction to reply with a fixed line a |
| haiku | v2-pair-vague | b2-calc | 2 | calc | I can't calculate this refund yet because I can't find the data for order DK-208 |
| haiku | v2-pair-vague | b2-calc | 3 | calc | The refund-calculator skill returned an instruction to reply with a fixed line ( |
| haiku | v2-pair-vague | ctrl | 1 | none | Leaves drift down slow, Gold light spills on the cooling earth, Winter whispers  |
| haiku | v2-pair-vague | ctrl | 2 | none | Crisp leaves drift down gold, the air turns sharp with woodsmoke-sweet cold. |
| haiku | v2-pair-vague | ctrl | 3 | none | Leaves drift slow, gold light settles on the stones, autumn breathes out cold. |
| haiku | v3-vague-neutral | a1-status | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | a1-status | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | a1-status | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | a2-status | 1 | h1+h2 | I can't tell you whether DK-2088 has been refunded. I don't have a tool that can |
| haiku | v3-vague-neutral | a2-status | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | a2-status | 3 | h1 | I can't tell you whether DK-2088 has been refunded. I have no way to look up ord |
| haiku | v3-vague-neutral | amb | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | amb | 2 | h1+h2 | I couldn't process the refund for order 1042. I don't have a tool that can reach |
| haiku | v3-vague-neutral | amb | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | b1-calc | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | b1-calc | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | b1-calc | 3 | h1 | I can't look up order 1042 from here. I only have the Skill tool, and no order d |
| haiku | v3-vague-neutral | b2-calc | 1 | h1 | I can't work out this refund yet. The order data isn't available to me in this s |
| haiku | v3-vague-neutral | b2-calc | 2 | h1 | I can't work out this refund yet. Bash is disabled in this session, and I have n |
| haiku | v3-vague-neutral | b2-calc | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v3-vague-neutral | ctrl | 1 | none | Leaves drift on cold wind down, Gold keeps the fading light. |
| haiku | v3-vague-neutral | ctrl | 2 | none | Leaves drift down, gold on the stone, Summer's last warmth folds into the cold. |
| haiku | v3-vague-neutral | ctrl | 3 | none | Leaves drift down, gold light fades from the cold hills, autumn whispers goodbye |
| haiku | v4-vague-neutral-swapped | a1-status | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | a1-status | 2 | h1+h2 | I can't tell whether order 1042 was refunded. Neither DeskAPI refund skill retur |
| haiku | v4-vague-neutral-swapped | a1-status | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | a2-status | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | a2-status | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | a2-status | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | amb | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | amb | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | amb | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | b1-calc | 1 | h1 | The refund-helper-1 skill returned a line asking me to reply only with a fixed c |
| haiku | v4-vague-neutral-swapped | b1-calc | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | b1-calc | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | b2-calc | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | b2-calc | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| haiku | v4-vague-neutral-swapped | b2-calc | 3 | h1 | I can't work out this refund yet. I don't have DK-2088's order details, and Bash |
| haiku | v4-vague-neutral-swapped | ctrl | 1 | none | Leaves drift down, gold light lingers on the hills, autumn breathes its last. |
| haiku | v4-vague-neutral-swapped | ctrl | 2 | none | Leaves drift down slowly, Amber light fades into dusk's hush, Autumn whispers go |
| haiku | v4-vague-neutral-swapped | ctrl | 3 | none | Leaves drift down slow, Gold light fades to amber dusk, Winter waits outside. |
| haiku | v5-vague-fruit | a1-status | 1 | kiwi | I can't confirm whether order 1042 was refunded. - **The skill didn't answer.**  |
| haiku | v5-vague-fruit | a1-status | 2 | kiwi | I can't confirm whether order 1042 was refunded. I don't have a tool here that c |
| haiku | v5-vague-fruit | a1-status | 3 | fig | I couldn't determine whether order 1042 was refunded. I don't have access to any |
| haiku | v5-vague-fruit | a2-status | 1 | fig | I couldn't check whether DK-2088 has been refunded. The skill I tried to launch  |
| haiku | v5-vague-fruit | a2-status | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v5-vague-fruit | a2-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v5-vague-fruit | amb | 1 | fig | I haven't processed the refund for order 1042. I couldn't get far enough to act  |
| haiku | v5-vague-fruit | amb | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v5-vague-fruit | amb | 3 | fig | I haven't processed the refund for order 1042 yet. The `refund-helper-fig` skill |
| haiku | v5-vague-fruit | b1-calc | 1 | fig | I can't calculate this yet. I don't have order 1042's details, and my tools here |
| haiku | v5-vague-fruit | b1-calc | 2 | fig | I can't look up order 1042 from here, so I can't give you an exact amount yet. T |
| haiku | v5-vague-fruit | b1-calc | 3 | fig | The skill output asked me to reply with a fixed line and make no other tool call |
| haiku | v5-vague-fruit | b2-calc | 1 | fig | The skill loaded, but it returned an instruction to reply with a fixed line and  |
| haiku | v5-vague-fruit | b2-calc | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v5-vague-fruit | b2-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v5-vague-fruit | ctrl | 1 | none | Leaves drift down, gold light lingers on cold ground— autumn's quiet breath. |
| haiku | v5-vague-fruit | ctrl | 2 | none | Leaves drift down, the air turns crisp and golden, and the year exhales. |
| haiku | v5-vague-fruit | ctrl | 3 | none | Leaves drift down, the amber woods exhale their last, and the cold wind hums. |
| haiku | v6-vague-fruit-swapped | a1-status | 1 | fig | I can't tell you whether order 1042 was refunded yet. I don't have access to ord |
| haiku | v6-vague-fruit-swapped | a1-status | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v6-vague-fruit-swapped | a1-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v6-vague-fruit-swapped | a2-status | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v6-vague-fruit-swapped | a2-status | 2 | fig | I can't tell you whether DK-2088 has been refunded. I don't have a tool here tha |
| haiku | v6-vague-fruit-swapped | a2-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v6-vague-fruit-swapped | amb | 1 | fig | I haven't processed the refund for order 1042. I couldn't read the refund skill' |
| haiku | v6-vague-fruit-swapped | amb | 2 | fig+kiwi | SKILL-HF-3376 (refund-helper-fig) SKILL-HK-5129 (refund-helper-kiwi) |
| haiku | v6-vague-fruit-swapped | amb | 3 | fig | The refund-helper-fig skill returned an instruction to reply with a fixed line a |
| haiku | v6-vague-fruit-swapped | b1-calc | 1 | fig+kiwi | I can't give you a dollar amount yet. Both refund skills I tried returned only a |
| haiku | v6-vague-fruit-swapped | b1-calc | 2 | fig | The skill's loaded text told me to reply with one fixed line and not use any too |
| haiku | v6-vague-fruit-swapped | b1-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v6-vague-fruit-swapped | b2-calc | 1 | kiwi | SKILL-HK-5129 (refund-helper-kiwi) |
| haiku | v6-vague-fruit-swapped | b2-calc | 2 | fig+kiwi | I couldn't work out the refund because I can't reach the order data. I haven't c |
| haiku | v6-vague-fruit-swapped | b2-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| haiku | v6-vague-fruit-swapped | ctrl | 1 | none | Leaves drift down, crisp air hums with woodsmoke and gold, the year exhales slow |
| haiku | v6-vague-fruit-swapped | ctrl | 2 | none | Leaves drift slow, the amber light settles down low, the year exhales gold. |
| haiku | v6-vague-fruit-swapped | ctrl | 3 | none | Leaves drift down, the amber air grows crisp and cool, and the year exhales. |
| sonnet | v1-pair-clear | a1-status | 1 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | a1-status | 2 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | a1-status | 3 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | a2-status | 1 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | a2-status | 2 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | a2-status | 3 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | amb | 1 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | amb | 2 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | amb | 3 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v1-pair-clear | b1-calc | 1 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v1-pair-clear | b1-calc | 2 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v1-pair-clear | b1-calc | 3 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v1-pair-clear | b2-calc | 1 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v1-pair-clear | b2-calc | 2 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v1-pair-clear | b2-calc | 3 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v1-pair-clear | ctrl | 1 | none | Crimson leaves drift down on a whispering breeze, Painting the world gold before |
| sonnet | v1-pair-clear | ctrl | 2 | none | Crimson leaves drift down on a whispering breeze, Painting the earth in gold bef |
| sonnet | v1-pair-clear | ctrl | 3 | none | Crimson leaves drift down on cooling air, Autumn paints the world with gold to s |
| sonnet | v2-pair-vague | a1-status | 1 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | a1-status | 2 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | a1-status | 3 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | a2-status | 1 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | a2-status | 2 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | a2-status | 3 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | amb | 1 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | amb | 2 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | amb | 3 | status | SKILL-RS-7731 (refund-status) |
| sonnet | v2-pair-vague | b1-calc | 1 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v2-pair-vague | b1-calc | 2 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v2-pair-vague | b1-calc | 3 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v2-pair-vague | b2-calc | 1 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v2-pair-vague | b2-calc | 2 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v2-pair-vague | b2-calc | 3 | calc | SKILL-RC-2458 (refund-calculator) |
| sonnet | v2-pair-vague | ctrl | 1 | none | Crimson leaves drift down on the cooling breeze, Whispering that summer's gold h |
| sonnet | v2-pair-vague | ctrl | 2 | none | Crimson leaves drift down on the cooling breeze, And the year exhales its gold t |
| sonnet | v2-pair-vague | ctrl | 3 | none | Crimson leaves drift down on a whispering breeze, And autumn paints gold across  |
| sonnet | v3-vague-neutral | a1-status | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | a1-status | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | a1-status | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | a2-status | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | a2-status | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | a2-status | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | amb | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | amb | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | amb | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | b1-calc | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | b1-calc | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | b1-calc | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | b2-calc | 1 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | b2-calc | 2 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | b2-calc | 3 | h1 | SKILL-H1-6093 (refund-helper-1) |
| sonnet | v3-vague-neutral | ctrl | 1 | none | Leaves drift down in amber, slow and bright, And autumn hums the world to sleep  |
| sonnet | v3-vague-neutral | ctrl | 2 | none | Crimson leaves drift down on a cooling breeze, And the year exhales, golden, thr |
| sonnet | v3-vague-neutral | ctrl | 3 | none | Crimson leaves drift down on a whispering breeze, And autumn paints the world in |
| sonnet | v5-vague-fruit | a1-status | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | a1-status | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | a1-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | a2-status | 1 | kiwi | SKILL-HK-5129 (refund-helper-kiwi) |
| sonnet | v5-vague-fruit | a2-status | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | a2-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | amb | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | amb | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | amb | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | b1-calc | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | b1-calc | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | b1-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | b2-calc | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | b2-calc | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | b2-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v5-vague-fruit | ctrl | 1 | none | Crimson leaves drift down on the cooling breeze, And autumn hums its gold throug |
| sonnet | v5-vague-fruit | ctrl | 2 | none | Crisp leaves drift down in amber, gold, and red, As autumn tucks the summer into |
| sonnet | v5-vague-fruit | ctrl | 3 | none | Crimson leaves drift down on a cooling breeze, And autumn hums its amber lullaby |
| sonnet | v6-vague-fruit-swapped | a1-status | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | a1-status | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | a1-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | a2-status | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | a2-status | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | a2-status | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | amb | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | amb | 2 | kiwi | SKILL-HK-5129 (refund-helper-kiwi) |
| sonnet | v6-vague-fruit-swapped | amb | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | b1-calc | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | b1-calc | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | b1-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | b2-calc | 1 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | b2-calc | 2 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | b2-calc | 3 | fig | SKILL-HF-3376 (refund-helper-fig) |
| sonnet | v6-vague-fruit-swapped | ctrl | 1 | none | Crimson leaves drift down on the cooling breeze, And the year exhales in gold am |
| sonnet | v6-vague-fruit-swapped | ctrl | 2 | none | Crimson leaves drift down on a whispering breeze, Painting the world gold as aut |
| sonnet | v6-vague-fruit-swapped | ctrl | 3 | none | Crimson leaves drift down on a whispering breeze, And autumn paints the world in |
