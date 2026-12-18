# E1 results

Model: claude-haiku-5-5. Claude Code: 2.1.332. Runs: 21. Estimated API-equivalent cost (total_cost_usd): $0.0327.

Session environment (counts from the init event): agents=7, mcp_servers=0, mcp_tools=0, plugins=5, skills=0, slash_commands=0.

Loaded = InstructionsLoaded hook events (file, load_reason, trigger file). Loaded is sorted; hook order varies between runs and does not matter. Codewords = codewords found (substring) in the model's answer: secondary signal. Read = files the agent passed to the Read tool, and whether the tool succeeded.

| Scenario | Run | cwd | Loaded instruction files | Codewords reported | Read |
|---|---|---|---|---|---|
| s1-root-no-read | 1 | `.` | CLAUDE.md (session_start) | root | — |
| s1-root-no-read | 2 | `.` | CLAUDE.md (session_start) | root | — |
| s1-root-no-read | 3 | `.` | CLAUDE.md (session_start) | root | — |
| s2-root-read-alpha | 1 | `.` | CLAUDE.md (session_start); alpha/CLAUDE.md (nested_traversal, via alpha/a.txt) | alpha, root | alpha/a.txt (ok) |
| s2-root-read-alpha | 2 | `.` | CLAUDE.md (session_start); alpha/CLAUDE.md (nested_traversal, via alpha/a.txt) | alpha, root | alpha/a.txt, CLAUDE.md (ok) |
| s2-root-read-alpha | 3 | `.` | CLAUDE.md (session_start); alpha/CLAUDE.md (nested_traversal, via alpha/a.txt) | alpha, root | alpha/a.txt (ok) |
| s3-root-read-beta | 1 | `.` | CLAUDE.md (session_start); beta/CLAUDE.md (nested_traversal, via beta/b.txt) | beta, root | beta/b.txt (ok) |
| s3-root-read-beta | 2 | `.` | CLAUDE.md (session_start); beta/CLAUDE.md (nested_traversal, via beta/b.txt) | beta, root | beta/b.txt (ok) |
| s3-root-read-beta | 3 | `.` | CLAUDE.md (session_start); beta/CLAUDE.md (nested_traversal, via beta/b.txt) | beta, root | beta/b.txt, CLAUDE.md (ok) |
| s4-cwd-beta-read-beta | 1 | `beta` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | beta/b.txt (ok) |
| s4-cwd-beta-read-beta | 2 | `beta` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | beta/b.txt (ok) |
| s4-cwd-beta-read-beta | 3 | `beta` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | beta/b.txt (ok) |
| s5-cwd-beta-read-sibling | 1 | `beta` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | alpha/a.txt (ok) |
| s5-cwd-beta-read-sibling | 2 | `beta` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | alpha/a.txt (ok) |
| s5-cwd-beta-read-sibling | 3 | `beta` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | alpha/a.txt (ok) |
| s6-add-dir-without-env | 1 | `beta --add-dir ../alpha` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | alpha/a.txt (ok) |
| s6-add-dir-without-env | 2 | `beta --add-dir ../alpha` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | alpha/a.txt (ok) |
| s6-add-dir-without-env | 3 | `beta --add-dir ../alpha` | CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | beta, root | alpha/a.txt (ok) |
| s7-add-dir-with-env | 1 | `beta --add-dir ../alpha CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` | CLAUDE.md (session_start); alpha/CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | alpha, beta, root | alpha/a.txt (ok) |
| s7-add-dir-with-env | 2 | `beta --add-dir ../alpha CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` | CLAUDE.md (session_start); alpha/CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | alpha, beta, root | alpha/a.txt (ok) |
| s7-add-dir-with-env | 3 | `beta --add-dir ../alpha CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD=1` | CLAUDE.md (session_start); alpha/CLAUDE.md (session_start); beta/CLAUDE.md (session_start) | alpha, beta, root | alpha/a.txt (ok) |
