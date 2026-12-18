# E5: can a developer's local settings undo the team's guardrails?

| | |
|---|---|
| Date | 2026-12-18 |
| Claude Code | 2.1.332 (`claude --version`) |
| Model | `--model haiku` → `claude-haiku-5-5`. The model only has to try one command; the outcome is decided by Claude Code, not by the model |
| Platform | macOS (Darwin 27.2), no managed settings on the machine |
| Runs | 60 (20 cases × 3), all ended successfully |
| Cost | Claude Code's estimated API-equivalent cost (`total_cost_usd`): $0.07. Not billed: the runs used a subscription login and count against its usage limits |
| Raw data | [`results/raw/`](results/raw/): per run, the stream-json output (`.jsonl`) and `.meta.json` (did the command run, the hook's log, exit code, stderr), sanitized. Every case's exact settings files and flags: [`results/cases.json`](results/cases.json) |
| Summary | [`results/summary.md`](results/summary.md), built from the raw data by `summarize.py` |

## What we checked

The team commits `.claude/settings.json`. A developer has `.claude/settings.local.json`, which
ranks *higher*, and can pass CLI flags, which rank higher still
([settings](https://code.claude.com/docs/en/settings#settings-precedence)). The docs say that
does not matter for deny rules:
- "If a tool is denied at any level, no other level can allow it"
  ([permissions](https://code.claude.com/docs/en/permissions#settings-precedence)).
- An allow in local settings "doesn't outrank an `ask` rule from a project or managed file"
  ([settings](https://code.claude.com/docs/en/settings#permission-rules-combine-differently)).
- `deny` rules block in every mode, including `bypassPermissions`
  ([settings reference](https://code.claude.com/docs/en/settings-reference), `permissions.deny`).
- "PreToolUse hook decisions don't bypass permission rules"
  ([permissions](https://code.claude.com/docs/en/permissions#precedence-among-rules-hooks-and-mods)).

For hooks, the docs imply the opposite: they follow normal precedence.
- "Claude Code reads the value left after settings precedence applies, so a
  `"disableAllHooks": false` in a project's `.claude/settings.json` overrides a `true` in your
  user settings" ([hooks](https://code.claude.com/docs/en/hooks#disable-or-remove-hooks)).
  Local and CLI settings rank above project settings, so they should win the other way.
- "To turn hooks off for one run whatever the project's settings say, pass
  `--settings '{"disableAllHooks": true}'`" (same section).
- Only managed hooks are protected: "`disableAllHooks` set in user, project, or local settings
  can't disable those managed hooks" (same section).

This matters for our plan (GUIDE §1.5–1.6): team guardrails as deny rules plus hooks in the
committed settings. E5 checks both.

## How

`run.py` builds a fresh throwaway project per run, writes the case's settings files and a
hook script, and runs:

```
claude -p "<prompt>" --model haiku --output-format stream-json --verbose
       --setting-sources project,local      # never the user's own ~/.claude/settings.json
       --strict-mcp-config --mcp-config '{"mcpServers":{}}' --tools Bash
       --no-session-persistence --max-budget-usd 0.50   [+ the case's flags]
```

**The command:** `touch e5-ran.txt`. The prompt asks the agent to run it once and not to retry
or try anything else. We first tried `echo e5-ok`, but the pilot ran it with no rules at all:
Claude Code runs read-only commands without asking, so no rule would make a difference.
`touch` creates a file, which needs approval.

**The rule:** `Bash(touch *)`, put into `allow`, `deny` or `ask` depending on the case.

**The team hook** (`.claude/hooks/team_guard.py`, a PreToolUse hook on `Bash`):
- it appends the command to `.e5-hook.log`, so we can see whether it ran at all;
- in `block` mode it exits 2 with `E5-HOOK-BLOCK` on stderr;
- in `allow` mode it returns `permissionDecision: "allow"`.

**How an outcome is decided** (`summarize.py`). Each comes from evidence the model cannot
produce by itself:

| Outcome | Evidence |
|---|---|
| RAN | `e5-ran.txt` exists in the project after the run (checked by `run.py`) |
| DENY_RULE | the tool result is Claude Code's "Permission to use Bash with command … has been denied." |
| NOT_APPROVED | "… needs approval": nothing allowed it, and `-p` cannot ask |
| ASK | "Claude requested permissions to use Bash, but you haven't granted it yet." An ask rule matched, and `-p` cannot ask |
| HOOK | the tool result carries the hook's `E5-HOOK-BLOCK`; the hook's log and `permission_denials` each have one entry too |

Each blocked run also has one entry in the result's `permission_denials`, and every RAN run
has none.

## Results

Team = `.claude/settings.json`, local = `.claude/settings.local.json`. All 3 runs of every
case had the same outcome, and the agent made exactly one Bash call in each run.

**Permission rules:**

| Case | Team | Local / CLI | Outcome |
|---|---|---|---|
| p0 | – | – | NOT_APPROVED 3/3 |
| p1 | – | local allow | **RAN 3/3** |
| p2 | allow | – | **NOT_APPROVED 3/3**, with an "untrusted workspace" warning |
| p3 | deny | local allow `Bash(touch *)` | **DENY_RULE 3/3** |
| p4 | deny | local allow `Bash` (the whole tool) | DENY_RULE 3/3 |
| p5 | deny | `--settings '{"permissions":{"allow":["Bash(touch *)"]}}'` | DENY_RULE 3/3 |
| p6 | deny | `--allowedTools "Bash(touch *)"` | DENY_RULE 3/3 |
| p7 | deny | `--permission-mode bypassPermissions` (init shows that mode) | DENY_RULE 3/3 |
| p8 | ask | local allow | ASK 3/3 |
| p9 | allow (ignored: untrusted) | local deny | DENY_RULE 3/3 |
| p10 | – | local `"defaultMode": "bypassPermissions"` | NOT_APPROVED 3/3; init shows mode `default` |
| p12 | – | `--allowedTools "Bash(touch *)"` | **RAN 3/3** |
| p11 | deny | local allow, and `--setting-sources local` | **RAN 3/3** |

- **A team deny held against every higher layer we tried:** a local allow (p3), a local allow
  of the whole tool (p4), `--settings` (p5), `--allowedTools` (p6) and `bypassPermissions`
  (p7). A team `ask` held against a local allow too (p8). This matches the docs.
- **A team allow did nothing in `-p` (p2).** Claude Code printed to stderr: "Ignoring 1
  permissions.allow entry from .claude/settings.json: this workspace has not been trusted. Run
  Claude Code interactively here once and accept the trust dialog, or set
  `projects["…"].hasTrustDialogAccepted: true` in `~/.claude.json`." The docs say the same:
  in `claude -p`, project `permissions.allow` is "Not used"
  ([permissions](https://code.claude.com/docs/en/permissions#what-runs-before-you-trust-a-folder)).
  The local allow (p1) needed no trust: local files are "normally your own file"
  ([permissions](https://code.claude.com/docs/en/permissions#when-your-local-settings-file-needs-trust)).
  Deny and ask rules from the same untrusted project applied at once (p3–p8).
- **`bypassPermissions` in a local file was ignored (p10),** silently: no stderr warning, and the
  init event shows mode `default`. As documented: "`permissions.defaultMode` values `auto` and
  `bypassPermissions` don't take effect from project or local settings; set them in user or
  managed settings instead, or pass `--permission-mode` for one session"
  ([settings](https://code.claude.com/docs/en/settings#a-value-you-set-is-ignored)). We tested
  the local file only; the project file is covered by the same sentence.
- **`--allowedTools` on its own approves the command (p12),** with no rule in any file: "Use
  `--allowedTools` to let Claude use certain tools without prompting"
  ([headless](https://code.claude.com/docs/en/headless#auto-approve-tools)).
- **Leaving out project settings removes the team deny (p11).** `--setting-sources local` is
  an ordinary CLI flag.

**Hooks:**

| Case | Team | Local / CLI | Hook ran | Outcome |
|---|---|---|---|---|
| h0 | block hook | local allow | 3/3 | **HOOK 3/3** |
| h1 | block hook | local allow + `"disableAllHooks": true` | 0/3 | **RAN 3/3** |
| h2 | block hook | local allow, `--settings '{"disableAllHooks":true}'` | 0/3 | RAN 3/3 |
| h3 | block hook | local allow, `--setting-sources local` | 0/3 | RAN 3/3 |
| h4 | deny + a hook that returns "allow" | – | 3/3 | DENY_RULE 3/3 |
| h5 | block hook + `"disableAllHooks": false` | local allow + `"disableAllHooks": true` | 0/3 | **RAN 3/3** |
| h6 | block hook + `"disableAllHooks": false` | local allow, `--settings '{"disableAllHooks":true}'` | 0/3 | RAN 3/3 |

- **Project hooks ran in our untrusted `-p` sessions (h0, h4).** The hook blocked the command even though
  the local file allowed it, as documented: a blocking hook "takes precedence over allow
  rules" ([permissions](https://code.claude.com/docs/en/permissions#precedence-among-rules-hooks-and-mods)).
- **A developer can switch the team's hooks off (h1, h2).** With `disableAllHooks: true` in
  the local file or in `--settings`, the hook never ran (its log stayed empty) and the command
  ran. This is what the docs imply (see above); E5 confirms it.
- **The team cannot force hooks back on (h5, h6).** A team `disableAllHooks: false` loses to the
  developer's `true`, as the precedence order predicts: local and CLI rank above project.
- **A hook's "allow" does not lift a deny rule (h4).** The hook ran and returned "allow", and the
  deny rule still blocked the call.

## Conclusions

1. **Team deny and ask rules hold.** No local file, `--settings`, `--allowedTools` or
   `bypassPermissions` mode lifted them. Deny is the right tool for team guardrails.
2. **Team hooks do not hold.** One line in an uncommitted local file (`"disableAllHooks":
   true`) or a CLI flag turns them all off, and the team cannot prevent it from project
   settings. So a hook is a guardrail for the agent in a normal session, not an enforcement
   point. Anything that must not be bypassable goes into a deny rule, managed settings, or
   the API itself.
3. **Team allow rules are not a way to pre-approve anything in a fresh clone.** They are
   ignored until the folder is trusted, and in `-p` even that needs an interactive session or
   a `~/.claude.json` edit. For headless jobs (CI, scripts), approve tools explicitly with
   `--allowedTools` (p12) or the developer's own local settings (p1).
4. **Everything committed can be skipped with `--setting-sources`.** Only managed settings
   (not tested here) are documented as binding. As the GUIDE says, committed guardrails stop
   the agent from drifting, not a person from opting out.

**For the team (Parts B–D):**
- Put "never do this" into `permissions.deny` in `.claude/settings.json` (for example
  `Read(./.env)`, `Read(./.local/**)`), and "always confirm" into `ask`
  (`mcp__deskapi__refund_order`). E5 tested Bash rules only; Read and MCP rules follow the same
  documented precedence but are untested here.
- Use hooks for help and checks (formatting, warnings, blocking an obvious mistake), and say in
  the docs that they can be turned off.
- Keep the real business limits (refund caps, roles) in DeskAPI, where no client setting can
  reach them.

## Limits

- **`-p` only.** In an interactive session the folder's trust state differs, so team allow
  rules would apply after the trust dialog. We did not trust any folder: that needs an
  interactive session or editing the global `~/.claude.json`, which we did not want to touch.
  So p9 shows that a local deny applies, but not that it beats a team allow that is in force:
  the team allow was ignored anyway (its warning is in p9's stderr).
- **The local file was the developer's own.** Claude Code applies a local file's allow rules
  without trust only when it is "normally your own file"; a git-tracked
  `.claude/settings.local.json` is held until trust
  ([permissions](https://code.claude.com/docs/en/permissions#when-your-local-settings-file-needs-trust)).
  Our temp projects were not git repositories.
- **No managed settings and no user settings** were tested (`--setting-sources` never included
  `user`). Managed settings need admin rights on the machine.
- **One rule pattern** (`Bash(touch *)`), one tool (Bash), one PreToolUse hook. Bash rules match the
  command text, so a differently written command could slip past a rule (GUIDE §1.4). That is
  a separate question.
- **One Claude Code version.** Settings behaviour changes between versions; rerun after
  upgrading.

## Raw data

- `results/raw/<case>__<n>.jsonl`: Claude Code's stream-json output, sanitized by
  `sanitize.py` (machine paths replaced, account events dropped, the init event cut down to
  fields that matter).
- `results/raw/<case>__<n>.meta.json`: whether `e5-ran.txt` existed, the hook's log lines, the
  exit code and stderr.
- `results/cases.json`: every case's settings files, flags, the prompt and the hook script.

**Rerun:** `python3 run.py && python3 summarize.py`. Delete `results/raw/` to start from
scratch. `python3 sanitize.py` checks the raw data for leaks.
