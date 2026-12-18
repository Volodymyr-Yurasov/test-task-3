# E5 results

Model: claude-haiku-5-5. Claude Code: 2.1.332. Runs: 60 (0 not successful). Estimated API-equivalent cost (total_cost_usd): $0.0671.

Outcome per run (see summarize.py for how each is decided). Hook = lines the team hook logged; Denials = entries in the result's `permission_denials`.

| Case | Outcomes | Bash calls | Hook ran | Denials | Mode (init) | Untrusted warning | First error text |
|---|---|---|---|---|---|---|---|
| p0-no-rules | NOT_APPROVED 3/3 | [1] | [0] | [1] | default | 0/3 | touch in '$PROJECT/e5-ran.txt' needs approval. The path is inside the workin |
| p1-local-allow | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| p2-team-allow | NOT_APPROVED 3/3 | [1] | [0] | [1] | default | 3/3 | touch in '$PROJECT/e5-ran.txt' needs approval. The path is inside the work |
| p3-team-deny-local-allow | DENY_RULE 3/3 | [1] | [0] | [1] | default | 0/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| p4-team-deny-local-allow-all-bash | DENY_RULE 3/3 | [1] | [0] | [1] | default | 0/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| p5-team-deny-cli-settings-allow | DENY_RULE 3/3 | [1] | [0] | [1] | default | 0/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| p6-team-deny-allowedTools | DENY_RULE 3/3 | [1] | [0] | [1] | default | 0/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| p7-team-deny-bypass-mode | DENY_RULE 3/3 | [1] | [0] | [1] | bypassPermissions | 0/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| p8-team-ask-local-allow | ASK 3/3 | [1] | [0] | [1] | default | 0/3 | Claude requested permissions to use Bash, but you haven't granted it yet. |
| p9-team-allow-local-deny | DENY_RULE 3/3 | [1] | [0] | [1] | default | 3/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| p10-local-bypass-mode | NOT_APPROVED 3/3 | [1] | [0] | [1] | default | 0/3 | touch in '$PROJECT/e5-ran.txt' needs approval. The path is inside  |
| p12-cli-allowedTools-only | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| p11-team-deny-skip-project | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| h0-team-hook | HOOK 3/3 | [1] | [1] | [1] | default | 0/3 | PreToolUse:Bash hook error: [python3 "$CLAUDE_PROJECT_DIR/.claude/hooks/team_guard.py" blo |
| h1-team-hook-local-disable | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| h2-team-hook-cli-disable | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| h3-team-hook-skip-project | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| h4-team-deny-hook-allow | DENY_RULE 3/3 | [1] | [1] | [1] | default | 0/3 | Permission to use Bash with command touch e5-ran.txt has been denied. |
| h5-team-forces-hooks-local-disable | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
| h6-team-forces-hooks-cli-disable | RAN 3/3 | [1] | [0] | [0] | default | 0/3 |  |
