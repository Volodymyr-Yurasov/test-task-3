# E3: how much context does an MCP server with 40 tools use?

| | |
|---|---|
| Date | 2026-12-18 |
| Claude Code | 2.1.332 (`claude --version`) |
| Model | `--model haiku` → `claude-haiku-5-5`, 1M-token context window (from `/context`). The alias may resolve to a newer model later |
| Platform | macOS (Darwin 27.2) |
| Runs | 75, all ended successfully: 24 `/context` (free), 27 single calls, 24 tasks |
| Cost | Claude Code's estimated API-equivalent cost (`total_cost_usd`): $0.15. Not billed: the runs used a subscription login and count against its usage limits |
| Raw data | [`results/raw/{context,call,task}/`](results/raw/): stream-json output per run, sanitized (see [Raw data](#raw-data)) |
| Summary | [`results/summary.md`](results/summary.md), built from the raw data by `summarize.py` |

## What we checked

The docs describe MCP tool search as on by default: "Tool search is enabled by default: MCP
tools are deferred and discovered on demand", and "Only tool names and server instructions load
at session start" ([mcp](https://code.claude.com/docs/en/mcp#scale-with-mcp-tool-search),
[configure](https://code.claude.com/docs/en/mcp#configure-tool-search)).

`ENABLE_TOOL_SEARCH` changes this ([configure](https://code.claude.com/docs/en/mcp#configure-tool-search)):
- `false`: "All MCP tools loaded upfront, no deferral".
- `auto`: tools load up front "while their definitions total under 10% of the context window".

The docs give no numbers for what tool definitions cost or what deferral saves. Our
`deskapi-mcp` (Part C) will expose a few dozen tools, so we measured it.

## How

[`fake_server.py`](fake_server.py) is a minimal MCP server: stdio, JSON-RPC 2.0, no
dependencies.
- **Tools:** up to 80 DeskAPI-style tools (10 entities × 8 actions such as `get_refund`,
  `list_reservation`, `update_order`), each with a realistic description and a typed JSON
  Schema. `E3_TOOLS=N` serves the first N.
- **Results:** fixed synthetic records. It never touches DeskAPI.
- **Why no SDK:** the tool definitions are what we measure, so we wanted exactly these bytes
  on the wire. With the official SDK, its generated schemas would be part of the measurement.
- **Size:** the `tools/list` reply for 40 tools is 23.7 KB pretty-printed (22.4 KB compact).

`run.py` connects `claude -p` to it with `--strict-mcp-config` and records three measures. All
runs use the three `ENABLE_TOOL_SEARCH` modes `unset` (the default), `false` and `auto`, except
C, which compares `unset` and `false`.

| Measure | What it records | Tools | Runs per cell |
|---|---|---|---|
| A. `/context` | Claude Code's own estimate per category. Headless `/context` makes no model call: cost $0 | 0, 10, 40, 80 | 2 |
| B. call | "Reply with the single word OK.": the input tokens of that one real request as the API counted them (input + cache creation + cache read), so caching doesn't hide anything | 0, 40, 80 | 3 |
| C. task | four requests that each need one specific tool: was the right tool called, how many requests, how many tokens | 40 | 3 |

**Isolation.**
- **Flags:** `--setting-sources project` (only project settings; `claude --help` describes it as a "Comma-separated list of setting sources" to load), `--strict-mcp-config` (only the fake server; init `mcp_servers_count: 1`), `--allowedTools mcp__deskapi`, `--no-session-persistence`, and an estimated $0.50 cap per run.
- **Environment:** `run.py` removes any inherited `ENABLE_TOOL_SEARCH` before setting the mode, and refuses to run if `CLAUDE_CODE_DISABLE_EXPERIMENTAL_BETAS` is set, because that "keeps tool search off" ([configure](https://code.claude.com/docs/en/mcp#configure-tool-search)). Other variables, including other `CLAUDE_*` ones, pass through unchanged: the committed runs were recorded that way, so the script keeps matching the data.
- **Working directory:** an empty temp folder.
- **Still loaded:** the plugins installed on the test machine (`plugins_count: 5`, `agents_count: 7`), 26 non-MCP tools (the same list in every mode, plus `ToolSearch` when search is on) and 22 skills. Some of those tools may come from the plugins. They are the same in every run, so they cancel out in the "Δ vs 0 tools" columns. **The absolute baselines (31,194 etc.) are machine-specific; only the deltas carry over.**

**Rerun.** You need `claude` on PATH and logged in, Python 3.10+, and macOS or Linux.
`python3 run.py && python3 summarize.py`. Delete `results/raw/` to start from scratch. `run.py`
stops if a finished run was recorded with a different Claude Code version than the installed one.

## Results

**A and B: what the tools cost before anything is called**

| `ENABLE_TOOL_SEARCH` | 0 tools (real input tokens) | 40 tools | 80 tools | Cost per MCP tool | `/context` says for 40 tools |
|---|---|---|---|---|---|
| unset (default) | 31,194 | 31,758 (+564) | 32,340 (+1,146) | **≈14 tokens** (its name) | 8.8k, "(deferred)" |
| `false` | 54,807 | 63,859 (+9,052) | 71,808 (+17,001) | **≈213–226 tokens** | 8.8k, loaded |
| `auto` | 55,057 | 64,675 (+9,618) | 73,201 (+18,144) | ≈227–240 tokens | 8.8k, loaded |

- **A and B repeat almost exactly.** In B, the real input tokens varied by at most 4 between runs of the same cell. In A, the `/context` estimate was identical in both runs of every cell. (C is not deterministic; see below.)
- **The `/context` estimate is close.** For loaded MCP tools it was 1–9% below the real difference: 8.8k vs 9,052 (`false`, 40 tools), 16.8k vs 17,001 (`false`, 80), 8.8k vs 9,618 (`auto`, 40), 16.8k vs 18,144 (`auto`, 80). Its categories are rounded and don't add up exactly (20.6k + 21.3k ≠ 44.8k), but its totals track the real tokens (28.8k → 52.8k is +24.0k; real +23.6k).

**`false` also loads the non-MCP tools that Claude Code otherwise defers.** With 0 MCP tools,
`false` costs 23,613 more input tokens than the default (54,807 vs 31,194). `/context` shows
why: "System tools (deferred) 21.3k" disappears and "System tools" grows from 20.6k to 44.8k. On
this machine that is more than 2.5 times what our 40 MCP tools cost when loaded. The size is
machine-specific: some of the deferred tools may come from the 5 installed plugins, and a fresh
install may see less.

**`auto` behaved almost like `false` for us.** The docs' threshold is 10% of the context
window, and `/context` shows a 1M window ("29.3k / 1m"), so 10% is 100k tokens. Even 80 tools
(about 18k) stay far below that, so everything loaded up front. Two differences we did not
investigate:
- `auto` keeps a `ToolSearch` tool, and costs 250 more tokens at 0 tools (55,057 vs 54,807).
- Its per-tool cost was a little higher (+566 at 40 tools, +1,143 at 80).

**C: does deferral make the agent pick the wrong tool?** 4 easy tasks with obvious tool names × 3 runs per mode, 40 tools. Unlike A and B, C varies between runs (for example 130,592–162,990 input tokens for one task, and 4–5 requests).

| `ENABLE_TOOL_SEARCH` | Right tool | First MCP call was it | Used ToolSearch | Requests per task | Input tokens per task | Cost, 12 runs |
|---|---|---|---|---|---|---|
| unset (default) | 12/12 | 9/12 | 12/12 | 3.6 | 116,107 | $0.0362 |
| `false` | 12/12 | 11/12 | 0/12 | 2.4 | 154,978 | $0.0360 |

- **What "right" means, and a change we made after seeing the data.** Our first definition of "right" was "the first MCP tool called is the expected one". By that definition, the update task (`t4`) scored 0/3 with tool search on. The raw runs showed the agent reading the order (`get_order`) and then calling `update_order` with `dry_run: true`. That is a reasonable way to do the task, so we redefined "right":
  - the expected tool was called;
  - in `t4`, every `update_order` call had `dry_run: true`, because the prompt says "dry run only". It always did.

  The old metric is still reported as "First". **12/12 vs 12/12 holds under the new definition; under "First" it is 9/12 vs 11/12.** The whole gap is `t4` (0/3 vs 2/3). With tool search on, the agent loaded `get_order` and `update_order` together and then used both. That could be a real effect of deferral, but with 3 runs we can't separate it from noise.
- **How the agent found tools.** With tool search on, it loaded tools by name, for example `{"query": "select:mcp__deskapi__get_refund"}`, before calling them. That costs one extra request per task.
- **Tokens against cost.** "Input tokens per task" adds up the input of every request in the run, so the shared prefix is counted once per request; it is not the context size. Deferral used 25% fewer of them even with the extra request, but the estimated cost came out the same. Our hypothesis is caching: 95% of all task input tokens were cache reads, which are billed at a lower rate than fresh input ([pricing](https://platform.claude.com/docs/en/about-claude/pricing), not re-checked here). The extra request also adds cost of its own.

## Conclusions

1. **With the default (tool search on), our 40 tools cost about 560 tokens, about 14 per tool.**
   Only the names load. Loaded up front, the same 40 tools cost about 9,000 tokens (about 225
   per tool, with our description and schema style). That is 16 times more.
2. **Don't set `ENABLE_TOOL_SEARCH=false` to "see all tools".** It also loads the non-MCP
   tools Claude Code otherwise defers. On this machine (with 5 plugins installed) they cost
   about 23,600 tokens before any MCP server is involved. With our 40
   tools, `false` sent about 32,100 more input tokens than the default (63,859 vs 31,758), on
   every request.
3. **`auto` loaded everything on this 1M-token model, up to the 80 tools we tested.** By the
   docs' 10% rule it should keep doing so until the tools pass about 100k tokens, roughly 440
   tools of this size. That part is a prediction from the docs, not tested here.
4. **Deferral didn't hurt tool choice on these easy tasks with obvious tool names (12/12 vs
   12/12, 12 runs per mode).** "First" was 9/12 vs 11/12, see Results. Deferral cost about one
   extra request per task (ToolSearch) and still saved input tokens. In estimated cost the two
   modes were even, probably because of caching.
5. **With deferral, the tool *name* is what the agent sees first.** The docs say only names and
   server instructions load at session start. All 13 ToolSearch calls were `select:` by exact
   tool name. The agent guessed names such as `mcp__deskapi__search_customer` from the task,
   sometimes picking two candidates (`list_reservation,search_reservation`).

**For the team (Part C, `deskapi-mcp`):**
- Keep the default.
- Give tools self-explanatory names (`get_refund`, not `refund_op_1`).
- Write the server instructions so the agent knows which tools to look for.
- Descriptions still matter once a tool is loaded. Under deferral their size is not a
  start-up cost.

## Limits

- **One model (Haiku, 1M-token window) and one Claude Code version.** On a model with a smaller
  window, `auto` switches to deferral sooner (10% of the window). On older models the docs say
  "Claude Code loads all MCP tools upfront", for anything earlier than "Claude Opus 4, Claude
  Sonnet 4, Claude Haiku 4.5, and later models"
  ([configure](https://code.claude.com/docs/en/mcp#configure-tool-search)). Not tested here.
- **Machine-specific baselines.** Installed plugins add tools and skills to every run. Only
  the differences between modes and tool counts are meant to carry over to other machines.
- **One tool style.** About 225 tokens per tool with our descriptions and schemas. Bigger
  schemas cost more per tool.
- **One server, up to 80 tools.** Several servers, and server instructions, were not tested.
- **The tasks were easy, with obvious names**, and each needed one tool, run 3 times. With
  vaguer names or similar tools, a name-only search may pick worse. E2 shows that kind of risk
  for skills.
- **Cost is an estimate, and it depends on caching.** Runs started minutes apart reused cached
  prompts. The token counts don't depend on caching; the cost does.
- **Only non-interactive `claude -p`, on macOS.**

## Raw data

[`sanitize.py`](sanitize.py) is adapted from E2's. It applies the following before anything is
written:

- **Paths.** Machine paths become `$E3_TMP`, `$SCRATCH`, `~`, and the server path becomes
  `$E3_SERVER`.
- **Account data.** `rate_limit_event` lines are dropped.
- **Init event.** It keeps the fake server's tools (`mcp__deskapi__*`) and drops any other MCP
  tool name. Skills, plugins, agents and commands are reduced to counts.

Sanitizing is idempotent. `python3 sanitize.py` exits 1 on any leak, and `summarize.py` refuses
to run if that check fails.
