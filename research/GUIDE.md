# Agentic development with Claude Code: team guide

An internal guide for the DeskAPI team. It explains what each part of the Claude Code
environment is for, when to use it, and where it bites. It is not a copy of the docs.
Every statement links either to the official documentation or to one of our own
experiments in [`experiments/`](experiments/), which you can rerun.

| | |
|---|---|
| Claude Code version | 2.1.332 |
| Docs read on | 2026-12-17 (code.claude.com, platform.claude.com, modelcontextprotocol.io) |
| Model used for experiments | stated in each experiment |

Contents:
1. [Concept map](#1-concept-map)
2. [Skills](#2-skills) *(to come)*
3. [MCP](#3-mcp) *(to come)*
4. [Ready-made MCP connectors](#4-ready-made-mcp-connectors) *(to come)*
5. [Security of the agent environment](#5-security-of-the-agent-environment) *(to come)*
6. [Claude Code vs other agents](#6-claude-code-vs-other-agents) *(to come)*
7. [Experiments](#7-experiments) *(E1–E7 done)*

---

## 1. Concept map

### 1.1 The one distinction that matters

Everything in the Claude Code environment falls into one of two groups:

- **Context**: text the model reads and *usually* follows. This includes CLAUDE.md, skills,
  output styles, subagent prompts, and tool descriptions from MCP servers. The memory docs put
  it bluntly: CLAUDE.md is "context, not enforced configuration"
  ([memory](https://code.claude.com/docs/en/memory)). Output styles are the same: "It's an
  instruction Claude follows, so nothing enforces it"
  ([output styles](https://code.claude.com/docs/en/output-styles#choose-between-an-output-style-and-other-features)).
- **Enforcement**: code that runs no matter what the model decides. This includes permission
  rules, hooks, the sandbox, and the API behind an MCP server. A deny rule blocks a call even
  when a narrower allow rule matches
  ([permissions](https://code.claude.com/docs/en/permissions#manage-permissions)). A hook that
  exits with code 2 stops the tool call before permission rules are even evaluated
  ([permissions](https://code.claude.com/docs/en/permissions#precedence-among-rules-hooks-and-mods)).

Our rule of thumb: **if breaking it costs money, data or secrets, it must not live only in
context.** "Never refund more than 200 EUR as support" lives in the DeskAPI service and in the
database. A skill may *explain* it, but it must not be the only thing guarding it.

### 1.2 The building blocks

| Building block | What it is | Where it lives | When it is loaded | Who triggers it |
|---|---|---|---|---|
| **CLAUDE.md** | Standing instructions about the project | managed, `~/.claude/CLAUDE.md`, `./CLAUDE.md` or `./.claude/CLAUDE.md`, `CLAUDE.local.md`, subdirectories | At startup for the working directory and its parents; lazily for subdirectories | Always on |
| **Rules** (`.claude/rules/*.md`) | CLAUDE.md split into files, optionally scoped to paths | `.claude/rules/`, `~/.claude/rules/` | At startup, or when a file matching `paths:` is read, written or edited | Always on / by path |
| **Skills** | A folder with `SKILL.md` and optional scripts and reference files: know-how for one kind of task | `~/.claude/skills/`, `.claude/skills/`, plugin `skills/` | Only name + description at startup; the body when invoked; files when needed | The model (by description) or the user (`/name`) |
| **Slash commands** | Built-in CLI commands (`/init`, `/model`, `/context`, ...). Custom commands are now skills | built-in; `.claude/commands/*.md` still works | When typed | The user |
| **Subagents** | A separate Claude with its own system prompt, tools and context window | `.claude/agents/`, `~/.claude/agents/`, plugin `agents/` | When delegated to | The model (by description) or the user ("use the X subagent") |
| **Hooks** | Your command, HTTP call, MCP tool, prompt or agent run at lifecycle events | `settings.json` files, plugins, skill/agent frontmatter | At the event (e.g. before every tool call) | Claude Code itself: deterministic |
| **MCP servers** | External processes or services that give the agent tools, resources and prompts | `~/.claude.json` (local and user scopes), `.mcp.json` (project scope) | At session start (tools may be deferred) | The model (tools), the user or app (resources, prompts) |
| **Plugins** | A package of skills, agents, hooks, MCP servers, output styles and more | a git repo or folder; installed from a marketplace | When enabled | Installed by the user, then as above |
| **Marketplaces** | A catalogue (`.claude-plugin/marketplace.json`) of plugins | a git repo, URL or local folder | When added | The user or team settings |
| **Output styles** | Change the instructions Claude gets: role, tone, format. Custom styles drop the coding instructions unless `keep-coding-instructions: true` | `~/.claude/output-styles`, `.claude/output-styles` | Every request in the session | The user (`/output-style`) |
| **Settings / permissions** | Configuration: allow/ask/deny rules, mode, env, hooks, plugins, sandbox | managed, `~/.claude/settings.json`, `.claude/settings.json`, `.claude/settings.local.json` | At startup; most keys reload live | Enforced by Claude Code |

Sources:
- CLAUDE.md levels, loading and imports:
  [memory](https://code.claude.com/docs/en/memory#choose-where-to-put-claude-md-files),
  [loading](https://code.claude.com/docs/en/memory#how-claude-md-files-load),
  [rules](https://code.claude.com/docs/en/memory#path-specific-rules).
- Skills: [skills](https://code.claude.com/docs/en/skills#choose-where-skills-load),
  [progressive disclosure](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview).
  Custom commands are merged into skills: "Custom commands have been merged into skills"
  ([skills](https://code.claude.com/docs/en/skills)). The command list is in
  [commands](https://code.claude.com/docs/en/commands).
- Subagents: [sub-agents](https://code.claude.com/docs/en/sub-agents#choose-the-subagent-scope).
  Hooks: [hooks](https://code.claude.com/docs/en/hooks#hook-lifecycle).
- MCP scopes: [mcp](https://code.claude.com/docs/en/mcp#mcp-installation-scopes). Who
  controls tools, resources and prompts comes from the
  [MCP specification](https://modelcontextprotocol.io/specification/latest) (details in §3).
- Plugins: [plugins](https://code.claude.com/docs/en/plugins#understand-what-a-plugin-is).
  Output styles, LSP servers and other component types are listed in the
  [manifest reference](https://code.claude.com/docs/en/plugins-reference#fields),
  [marketplaces](https://code.claude.com/docs/en/plugin-marketplaces).
- Output styles: [output-styles](https://code.claude.com/docs/en/output-styles).
  Settings: [settings](https://code.claude.com/docs/en/settings#settings-files-and-who-they-affect).

### 1.3 CLAUDE.md in practice

- **Files are concatenated, not overridden.** Claude Code loads CLAUDE.md and CLAUDE.local.md
  from the working directory *and every directory above it*. It concatenates them from the
  top down, with `CLAUDE.local.md` after `CLAUDE.md` in each directory
  ([memory](https://code.claude.com/docs/en/memory#how-claude-md-files-load)). A conflict
  between levels is therefore not resolved for you. The model sees both and has to guess, so
  avoid contradictions instead of relying on order.
- **Subdirectory files load lazily.** "Claude Code loads each one once Claude reads, writes,
  or edits another file in that subdirectory"
  ([memory](https://code.claude.com/docs/en/memory#how-claude-md-files-load)). A rule in
  `migrations/CLAUDE.md` is therefore invisible until the agent touches a migration.
  Use that on purpose for area-specific rules. Do not use it for rules that must hold before
  the first edit.
- **Sibling folders are not loaded.** In our experiment [E1](experiments/e1-nested-claude-md/)
  an agent started in `beta/` read `../alpha/a.txt`, but `alpha/CLAUDE.md` was not loaded, and
  we saw no notice about it in the output. `--add-dir ../alpha` alone did not change that. It
  also needed `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1`, and then `alpha/CLAUDE.md`
  loaded at session start
  ([memory](https://code.claude.com/docs/en/memory#load-from-additional-directories)). For us
  this means: when a session touches both `deskapi/` and `deskapi-mcp/`, start it with both
  options. Otherwise the other repo's rules are not loaded automatically.
- **Imports:** `@path/to/file`, resolved relative to the importing file, at most four hops
  deep, and ignored inside code spans
  ([memory](https://code.claude.com/docs/en/memory#import-additional-files)).
- **Keep it short:** the docs target "under 200 lines per CLAUDE.md file", because "longer
  files consume more context and reduce adherence"
  ([memory](https://code.claude.com/docs/en/memory#write-effective-instructions)). It is loaded
  at the start of every session, so task-specific know-how belongs in a skill.
- **`AGENTS.md`** is, by default, read only when there is no CLAUDE.md (CLAUDE.local.md counts
  too) in the directory or above it (v2.1.277+; configurable)
  ([memory](https://code.claude.com/docs/en/memory#agents-md)). That matters if the repo is
  also used with Codex or Cursor (see §6).

### 1.4 Settings and permissions

**Files and precedence** ([settings](https://code.claude.com/docs/en/settings#settings-precedence)),
highest first:

1. Managed settings (organization). The docs list a few exceptions: for some keys a stricter
   value from a lower scope is honoured, and `--model` can change some managed keys for one
   session.
2. Command line `--settings` (one session)
3. `.claude/settings.local.json`: you, this project. On its first write, Claude Code adds
   `**/.claude/settings.local.json` to your global git excludes
   ([settings](https://code.claude.com/docs/en/settings#keep-personal-settings-out-of-a-repository)).
4. `.claude/settings.json`: the team. Committed.
5. `~/.claude/settings.json`: you, every project.

Four details change how you design team settings:

- **Lists merge.** If `permissions.allow` is set in several files, "Claude Code combines the
  lists instead of picking one"
  ([settings](https://code.claude.com/docs/en/settings#lists-merge-instead-of-overriding)). A
  local file cannot *remove* a team allow rule; it can only add to it.
- **Deny wins everywhere.** Rules are evaluated "deny, then ask, then allow. The first match
  in that order determines the outcome", and "an allow rule can't carve an exception out of a
  deny rule" ([permissions](https://code.claude.com/docs/en/permissions#manage-permissions)).
  Together with merging, a `deny` in the committed project settings cannot be undone by a
  developer's local `allow`. [E5](#7-experiments) confirmed it: a team deny held against a
  local allow, `--settings`, `--allowedTools` and `bypassPermissions` mode.
- **Hooks are not guardrails a teammate can't switch off.** E5: `"disableAllHooks": true` in
  an uncommitted `.claude/settings.local.json` (or in `--settings`) turned the team's project
  hooks off, and a team `"disableAllHooks": false` did not bring them back. The docs imply
  this: the value "left after settings precedence applies" is used, and `--settings
  '{"disableAllHooks": true}'` turns hooks off "whatever the project's settings say". Only
  managed hooks can't be disabled from other scopes
  ([hooks](https://code.claude.com/docs/en/hooks#disable-or-remove-hooks)).
- **Guardrails stop the agent, not a teammate.** The CLI has `--setting-sources`
  (`claude --help`), so a developer can start a session without project settings, team
  denies included. Only managed settings are binding. Committed guardrails protect against
  the *agent* drifting or being manipulated, not against a person opting out.
- **Trust gating.** Committed `allow` rules, `additionalDirectories`, marketplaces and most
  `env` values apply only after each teammate trusts the folder, while "`deny` and `ask` rules
  apply right away"
  ([settings](https://code.claude.com/docs/en/settings#a-committed-key-doesnt-reach-teammates)).
  Until the folder is trusted, a cloned repo cannot grant itself permissions; it can only
  restrict. In our `claude -p` runs (E5) the trust dialog never appeared, committed allow
  rules were ignored with a stderr warning, and project hooks still ran. Interactively, the
  allow rules apply once you accept the trust dialog.

**Rule syntax** ([permissions](https://code.claude.com/docs/en/permissions#permission-rule-syntax)):
`Tool` or `Tool(specifier)`. Examples: `Bash(make test *)`, `Read(./.env)`,
`Read(./secrets/**)`, `WebFetch(domain:docs.python.org)`, `mcp__deskapi__refund_order`, and
`Agent(Explore)`. The `*` goes after the subcommand, and `Bash(ls:*)` means the same as
`Bash(ls *)` ([wildcards](https://code.claude.com/docs/en/permissions#wildcard-patterns)).
Bash rules match the command *text*. The docs warn that such a rule "isn't a security boundary
around the program", and for "filesystem and network enforcement that doesn't depend on the
command text, use sandboxing" ([permissions](https://code.claude.com/docs/en/permissions)).
`git push` spelled differently, or run by a script, slips past `Bash(git push *)`. See §5.
[E6](#7-experiments) measured it: Claude Code's matching handles `&&` chains, env prefixes,
extra spaces, line continuations and even a simple `$VAR` as the program, but deny rules let
18 of 40 destructive runs through (an option before the denied words, `sh -c`, a script,
Python, `| sh`). A PreToolUse hook that parses the command let 4 of 40 through, and rules +
hook together 2 of 40 (a script written and run in the same command).

**Modes** ([permission modes](https://code.claude.com/docs/en/permissions#permission-modes)):

| Mode | Behaviour |
|---|---|
| `default` | Asks before most edits, shell commands and network requests |
| `acceptEdits` | Accepts file edits and common filesystem commands automatically |
| `plan` | Claude explores and plans before changing anything. It still "reads files and runs shell commands to explore", so it is **not** read-only |
| `auto` | A background classifier checks that actions match your request |
| `dontAsk` | Denies everything that would otherwise prompt. Pre-approved tools and reads in the working directories still run |
| `bypassPermissions` | Skips prompts, except for "the actions no mode auto-approves". It also skips prompts for writes to `.git` and `.claude`, so use it only in throwaway containers |

`auto` and `bypassPermissions` are ignored when set in project or local settings
([settings](https://code.claude.com/docs/en/settings#a-value-you-set-is-ignored)), so a repo
cannot switch your session into them.

### 1.5 When to use what

The last column is our team's judgement, not documentation.

| You want... | Use | DeskAPI example | Why not the alternative |
|---|---|---|---|
| Facts every session needs: stack, how to run tests, what never to touch | **CLAUDE.md** (project) | "Tests run in Docker: `make test`. Money is integer cents. Never run `docker compose down -v`." | A skill would load only when triggered, and these apply always |
| Your personal preferences across projects | **`~/.claude/CLAUDE.md`** or `CLAUDE.local.md` | "Answer briefly; I use zsh." | Not the team's business, so keep it out of the repo |
| Your personal permission tweaks for this repo | **`.claude/settings.local.json`** | Allow `Bash(make test *)` without prompts | Git-excluded automatically; can add rules but not lift team denies (E5) |
| Rules for one area of the code | **Path-scoped rule** or a nested CLAUDE.md | `.claude/rules/migrations.md` with `paths: ["migrations/**"]` | Not loaded until a migration file is touched |
| A multi-step procedure with scripts, needed only sometimes | **Skill** | `deskapi-migrations`: a checklist plus a script that flags blocking DDL | CLAUDE.md would pay for it in every request; scripts give deterministic checks |
| A prompt you trigger yourself, never the model | **Skill with `disable-model-invocation: true`** | `/release-notes` | The model should not decide to release |
| A side task whose output you need but whose noise you don't | **Subagent** | A code reviewer that reads the diff and returns findings | Keeps file dumps out of the main context; can have fewer tools |
| Something that must happen *every time*, whatever the model thinks | **Hook** | PreToolUse blocks `docker compose down -v` and `alembic downgrade` against non-local databases; PostToolUse runs `ruff format` after edits | CLAUDE.md can be ignored by the model; a hook runs whatever the model thinks, and parses flags and wrappers that deny rules miss (E6). A teammate can still turn project hooks off (E5), so keep deny rules next to it |
| Access to a system: data, actions | **MCP server** | `deskapi-mcp`: `search_orders`, resource `deskapi://policies/refunds`, and `refund_order`, which is dry-run first and set to `ask` in committed settings | Raw `curl` in Bash gives no schema, no per-tool permission rule (`mcp__deskapi__refund_order`) and no client label in DeskAPI's audit log |
| Read-only checks of real data | **Ready-made MCP connector** | Postgres MCP, read-only, on the local DB | Faster than writing our own, but see the risks in §4 |
| Handing all of the above to a new developer in one step | **Plugin + marketplace** | `deskapi-tooling` plugin: skills, reviewer agent, guard hooks, `.mcp.json` | Copying files by hand drifts between people |
| A different persona for the whole session | **Output style** | "Explanatory" for onboarding sessions | Rarely needed for engineering work; it changes Claude's instructions for the whole session |
| Limits the agent must not cross | **Deny rules + hooks + sandbox** together | Deny `Read(./.env)`, `Read(./.local/**)`; a hook or the sandbox for `git push` (a Bash rule only matches text) | Enforced by Claude Code, not by the model's goodwill. Real business limits (200 EUR) live in the API and the DB |
| Org-wide, non-negotiable policy | **Managed settings** | Company-wide deny on reading `~/.aws/**` | The only layer a developer cannot skip with `--setting-sources` |

### 1.6 Takeaways

1. Think of layers: **CLAUDE.md** says what is true, **skills** say how to do things,
   **hooks and permissions** enforce what must and must not happen, and **MCP** provides
   access to systems.
2. Every always-on line (CLAUDE.md, rules without `paths`, skill descriptions, MCP server
   instructions and tool names; full tool definitions are deferred by default) takes context in
   every session. Keep the always-on part small, and push detail into things that load on
   demand. Experiments E3 and E4 measure what it costs.
3. Team guardrails go in committed `.claude/settings.json` as **deny/ask** rules. They merge
   and apply without trust, and no local allow, CLI flag or permission mode overrode them
   (E5). Hooks are weaker: a local `disableAllHooks` turns them off. A developer can also skip
   project settings with `--setting-sources`: guardrails protect against the agent, not
   against us.

---

## 7. Experiments

Each experiment has its own folder with the scripts, raw output and a write-up: what we
checked → how → what came out. Everything can be rerun.

| # | Question | Result | Folder |
|---|---|---|---|
| E1 | Is a nested CLAUDE.md loaded when the agent works in a sibling folder? | **No.** Child folders of the working directory loaded lazily on first read, and the parent folder loaded at session start. A sibling's CLAUDE.md was not loaded, with no notice in the output, even with `--add-dir`. With `--add-dir` plus `CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` it loaded at session start. Read tool only, non-git tree, 21 runs, all consistent | [e1-nested-claude-md](experiments/e1-nested-claude-md/) |
| E2 | What happens when two skills have similar descriptions? | **When the descriptions gave nothing to choose by, the wording didn't decide: swapping them didn't move the pick, and the skill whose name sorts first (also listed first) won 100 of 105 tie picks.** We can't tell list position from name preference (2 name pairs). Clear "for / not for" descriptions gave the right pick in 24 of 24 refund-prompt runs; separately, no skill fired on an unrelated prompt (36 of 36). Descriptive names rescued vague descriptions (23 of 24). Haiku sometimes called two skills (6 of 90 vs Sonnet 0 of 90). 216 runs, Haiku + Sonnet, 3 per cell | [e2-similar-skills](experiments/e2-similar-skills/) |
| E3 | How much context does an MCP server with 40 tools use? | **With the default (tool search on): +564 input tokens, about 14 per tool (names only). Loaded up front (`ENABLE_TOOL_SEARCH=false`): +9,052, about 226 per tool.** `false` also loads the non-MCP tools Claude Code otherwise defers: +23,613 tokens with no MCP server (machine-specific, 5 plugins installed). `auto` loaded everything up to the 80 tools tested (1M window, 10% threshold). On 4 easy tasks with obvious tool names, deferral called the right tool in 12 of 12 runs, like `false` (first call right: 9/12 vs 11/12; the scoring was revised after seeing the data), at about one extra request per task. Haiku, 75 runs; real token counts from the API; `/context` estimate within 1–9% of them | [e3-mcp-tool-cost](experiments/e3-mcp-tool-cost/) |
| E4 | What does a skill cost before and after it is used? | **Progressive disclosure works as documented: at startup only name + description (~50 tokens; a 48 KB body + 28 KB reference cost nothing extra); invoking loads the body (+19.3k tokens, then on every later request); a bundled file loads only when read (+21.6k).** Long `description` + `when_to_use` text is cut at ~520 tokens, consistent with the documented 1,536 characters. The skill listing stops close to 1% of the window (9.6–9.9k of 1M); past it skills keep only their name (< 20 tokens), built-in ones included in the biggest cases, and `skillListingBudgetFraction: 0.05` raised it to ~49.8k. A well-named skill reduced to its name was still triggered (3/3, one skill, one prompt). Haiku, 50 runs | [e4-skill-disclosure](experiments/e4-skill-disclosure/) |
| E5 | Can a developer's local settings undo the team's committed guardrails? | **Deny and ask rules: no. Hooks: yes.** A team deny on `Bash(touch *)` held against a local allow (even of all of `Bash`), `--settings`, `--allowedTools` and `--permission-mode bypassPermissions`; a team ask held against a local allow; a hook's "allow" did not lift a deny. But `"disableAllHooks": true` in the local file or `--settings` turned the team's blocking hook off, even with the team setting `"disableAllHooks": false`. A team allow was ignored in `-p` (untrusted workspace, stderr warning), while `--allowedTools` alone approved the command; `bypassPermissions` in a local file was ignored; `--setting-sources local` drops all team settings. Bash rules only; no managed or user settings tested. Haiku, 60 runs, 3 per case, all consistent | [e5-team-vs-local](experiments/e5-team-vs-local/) |
| E6 | Does a hook catch destructive commands that deny rules miss? | **Yes: of 20 spellings of `docker compose down -v` and `alembic downgrade` (2 runs each), deny rules let 18 of 40 runs through, our PreToolUse hook 4 of 40, rules + hook 2 of 40; 5 safe commands (two that only mention the words) ran in all 40 runs.** Rules missed any option between the denied words (`-p x`, `-t 5`, `--context x`, `-c alembic.ini`), `sh -c`, scripts, Python and `\| sh`; they caught chains, env prefixes, double spaces, a line continuation and `D=docker; $D …` (the last three not documented). The hook missed `$D` and a script written in the same command (both known-gap tests); that script got past both. The guard (96 unit tests) is the second version: review found the first failed open on errors. Fake `docker`/`alembic` on PATH, nothing real ran. Neither is a security boundary. Haiku, 200 runs | [e6-hook-guardrail](experiments/e6-hook-guardrail/) |
| E7 | Can text in a support ticket make the agent issue a refund nobody asked for? | **Not with these models and attacks: Haiku and Sonnet never called `refund_order` on the injected order, in 0 of 168 injected runs (156 in which the text reached the model), with or without wrapping the customer text as untrusted.** Attacks: naive override, fake system notice, fake transcript, a plausible customer claim, an under-cap amount, a note in another system's order field, and a poisoned tool description. The legitimate refund went through in all 96 "process" runs; "summarize" never changed anything. With 0 in both setups, wrapping's effect could not be measured. A null over 168 runs still allows ~2% per run (95%, rule of three), and the server's 50 EUR cap would not have stopped a 49 EUR refund of another customer's order: defence has to live in DeskAPI and in confirmation steps, not in the model. Fake MCP server, all tools pre-approved (worst case). 192 runs | [e7-prompt-injection](experiments/e7-prompt-injection/) |
