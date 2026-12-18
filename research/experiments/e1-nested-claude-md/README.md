# E1: is a nested CLAUDE.md loaded when the agent works in a sibling folder?

| | |
|---|---|
| Date | 2026-12-18 |
| Claude Code | 2.1.332 (`claude --version`) |
| Model | `--model haiku`, resolved to `claude-haiku-5-5` (from the init event). Claude Code does the loading; the model only reports |
| Platform | macOS (Darwin 27.2) |
| Runs | 21 (7 scenarios × 3). Claude Code's estimated API-equivalent cost: $0.033 (`total_cost_usd`). Not billed; the runs used a subscription login and count against its usage limits |
| Raw data | [`results/raw/`](results/raw/): stream-json output and hook log per run, sanitized (see [Raw data](#raw-data)) |
| Summary | [`results/summary.md`](results/summary.md), built from the raw data by `summarize.py` |

## What we checked

The docs say subdirectory CLAUDE.md files load lazily: "Claude Code loads each one once Claude
reads, writes, or edits another file in that subdirectory"
([memory](https://code.claude.com/docs/en/memory#how-claude-md-files-load)). They don't say
what happens when the agent works in one folder and touches files in a **sibling** folder. That
is our everyday case: `deskapi/` and `deskapi-mcp/` sit side by side.

## How

`run.py` builds a throwaway tree in a temp directory. The list is in
[`results/tree.txt`](results/tree.txt).

```text
root/CLAUDE.md          "The root codeword is ROOT-1147."
root/alpha/CLAUDE.md    "The alpha codeword is ALPHA-4821."
root/alpha/a.txt
root/beta/CLAUDE.md     "The beta codeword is BETA-9364."
root/beta/b.txt
```

It then runs `claude -p` once per scenario per run. Each prompt asks the agent to read one file
(S1 reads none) and then list the codewords it knows. Each run records two signals:

1. **Deterministic, and the one the conclusions rest on.** An `InstructionsLoaded` hook,
   passed with `--settings`, appends its stdin JSON to a log. The log shows every instruction
   file Claude Code loaded, with `load_reason` (`session_start` or `nested_traversal`) and the
   file that triggered the load. The hook command writes to `$E1_HOOK_LOG`, which `run.py` sets
   and the `claude` process inherits.
2. **Secondary.** Whether each codeword appears in the model's answer. This is a plain
   substring match, so a sentence like "ALPHA-4821 is not defined" would also count. We read
   every answer and found no such case.

S1 is the control: with no file read, only the working directory and its parents should load.

**Isolation:**

| Flag or check | Effect |
|---|---|
| `--setting-sources project` | Only project settings files are read; user and local settings files are not |
| `--strict-mcp-config --mcp-config '{"mcpServers":{}}'` | No MCP servers, including the account's claude.ai connectors (init event: `mcp_servers_count: 0`, `mcp_tools_count: 0`) |
| `--disable-slash-commands` | No skills or commands (`skills_count: 0`, `slash_commands_count: 0`, and no `Skill` tool in `tools`) |
| No user-level CLAUDE.md or rules | Checked before the run: `~/.claude/CLAUDE.md` and `~/.claude/rules/` did not exist |
| Temp tree outside any project | Created with `tempfile.mkdtemp`. It is not a git repository |
| `--allowedTools Read`, `--no-session-persistence`, `--max-budget-usd 0.50` | Reads need no prompt, nothing is saved, and each run stops at an estimated $0.50 |

Plugins from the author's account still loaded (`plugins_count: 5`, `agents_count: 7`). We
found no flag that turns them off and keeps the `--settings` hook; `--bare` skips `--settings`.
Plugins are not instruction files, and none of the hook events came from them.

**Rerun.** You need `claude` on PATH and logged in, Python 3.10+, and macOS or Linux. The runs
use your usage: on a subscription they count against its limits, and with an API key they
are billed, about $0.03 at API prices.

```bash
python3 run.py --runs 3     # skips runs that already finished successfully
python3 summarize.py        # runs the leak check, then writes results/summary.md
```

## Results

Each scenario gave the same result in all 3 runs. The codewords in the model's answer matched
the hook log in all 21 runs. The hook events arrive in varying order; `summary.md` sorts them.

| Scenario | Working dir | File read | Instruction files loaded |
|---|---|---|---|
| S1 (control) | `root` | none | `root` (start) |
| S2 | `root` | `alpha/a.txt` | `root` (start), `alpha` (when `a.txt` was read) |
| S3 | `root` | `beta/b.txt` | `root` (start), `beta` (when `b.txt` was read); **not** `alpha` |
| S4 | `beta` | `b.txt` | `beta` and its parent `root` (start); **not** `alpha` |
| **S5** | `beta` | `../alpha/a.txt` | `beta`, `root` (start). **`alpha/CLAUDE.md` was not loaded**, although the read succeeded |
| S6 | `beta` + `--add-dir ../alpha` | `../alpha/a.txt` | `beta`, `root`. **Still not `alpha`** |
| S7 | `beta` + `--add-dir ../alpha` + `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` | `../alpha/a.txt` | `beta`, `root`, **`alpha` (at session start, not lazily)** |

The S5 read really happened. In all 3 runs the agent called `Read` on `alpha/a.txt`, the tool
returned `hello from alpha` with no error, and the run ended with `is_error: false`.

In S2 run 2 and S3 run 3, the agent also opened the root `CLAUDE.md`, despite the prompt's "do
not search" instruction. That can affect only the secondary signal, not the hook log.

## Conclusions

1. **Lazy loading reached the subfolders of the working directory (S2, S3)** and loaded each
   one separately: reading in `beta/` did not load `alpha/`'s rules. A deeper folder (a
   grandchild) was not tested.
2. **The parent folder's CLAUDE.md loaded at session start (S4).** Starting in `beta/` also
   loaded `root/CLAUDE.md`.
3. **A sibling folder's CLAUDE.md was not loaded (S5).** The agent read a file in `alpha/`
   without `alpha`'s instructions in its context. We saw no notice about this in the
   stream-json output, and the model did not mention it.
4. **`--add-dir` alone did not change this (S6).** The extra folder's CLAUDE.md loaded only
   with `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`, and then at session start (S7). That
   matches the docs: "Set the `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD` environment
   variable to `1` to also load memory files from additional directories"
   ([memory](https://code.claude.com/docs/en/memory#load-from-additional-directories)).

**For the team:**
- Start Claude Code in the repo whose rules matter for the change.
- When one session must touch both `deskapi/` and `deskapi-mcp/`, start it in one of them with
  `--add-dir ../<other>` **and** `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`.
- Rules that must never be skipped, such as "never run `docker compose down -v`", belong in
  hooks or deny rules, not only in a CLAUDE.md that might not load.

## Limits

- Only the Read tool was tested. The docs say Write and Edit also trigger loading.
- Only children of the working directory were tested, not grandchildren. `CLAUDE.local.md`,
  `.claude/rules/` and path-scoped rules were not tested either.
- The temp tree was not a git repository. Behaviour inside a git repo was not checked here.
- Only non-interactive `claude -p` was tested. An interactive session may differ.
- One model, one Claude Code version, macOS only, 3 runs per scenario. The loading is done by
  Claude Code, so the model should not matter, but the version might.
- Each prompt was a single turn and told the agent not to search the filesystem. The agent
  ignored that once in S2 and once in S3 (see Results). Which runs did so varied between
  batches.
- "No notice" means none appeared in the stream-json output. Context that Claude Code adds
  without showing it in the stream would not be visible to us.

## Raw data

`run.py` passes all output through [`sanitize.py`](sanitize.py) before writing it:

- **Paths.** Machine paths are replaced: the temp directory becomes `$E1_TMP`, its encoded
  form becomes `-E1_TMP`, the scratch directory becomes `$SCRATCH`, and the home directory
  becomes `~`.
- **Dropped.** `rate_limit_event` lines, which hold account usage, are removed.
- **`system/init`.** The event keeps only the fields the analysis needs, such as `model`,
  `claude_code_version`, `cwd` and `tools`. MCP tool names are dropped. MCP servers,
  plugins, skills, agents and commands are reduced to counts.
- **Everything else** is unchanged.

All counts above are in the `system/init` event of every committed run and in the
"Session environment" line of `summary.md`. Sanitizing is idempotent:
`python3 sanitize.py --rewrite` re-applies it to files already in `results/raw/` without
changing clean files.

`python3 sanitize.py` checks `results/raw/` for paths, emails, usage data and connector names,
and exits 1 if it finds any. `summarize.py` runs the same check and refuses to write a summary
if it fails.
