# DeskAPI

A small e-commerce support backend (orders, payments, refunds, promo codes, stock
reservations, reports, audit log) built as the target system for agent tooling: an MCP server
(`deskapi-mcp`, separate repo), Claude Code skills, hooks and connectors. All data is
synthetic.

FastAPI · SQLAlchemy 2 · PostgreSQL 16 · Alembic · Pydantic v2 · uv · Docker Compose.
The full design is in [`docs/PLAN.md`](docs/PLAN.md).

## Quick start

Requirements: Docker with Compose v2, `make`, and `python3` for the token one-liner below.
The ports below are the defaults; use your `API_HOST_PORT` if you changed it.

```sh
make env    # creates .env from .env.example (local-dev placeholders, git-ignored)
make up     # postgres + migrations + API, waits until healthy
make seed   # demo data: 1200 orders, 50k audit rows, 6 staff users with API tokens
```

- Swagger UI: http://localhost:8000/docs, health check: `curl -s localhost:8000/health`
- Ports 8000 / 5433 taken? Set `API_HOST_PORT` / `DB_HOST_PORT` in `.env`.
- `make seed` writes one API token per staff user to `.local/tokens.json` (git-ignored, mode
  0600). Only token hashes are stored in the database and tokens are never printed.

```sh
TOKEN=$(python3 -c 'import json; print(next(u["token"] for u in json.load(open(".local/tokens.json"))["users"] if u["role"] == "support"))')
curl -s -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/me
curl -s -H "Authorization: Bearer $TOKEN" "localhost:8000/api/v1/orders?status=paid&limit=5"
```

## Roles

Every `/api/v1` route needs a bearer token; the role of the token's user decides the rest.

| | analyst | support | manager |
|---|---|---|---|
| Read orders, products, promo codes, reservations, refund policy | ✅ | ✅ | ✅ |
| Create / pay orders, resend receipts, reserve / release stock | ❌ | ✅ | ✅ |
| Refund | ❌ | ✅ up to 200 EUR per refund | ✅ |
| Create promo codes | ❌ | ❌ | ✅ |
| Sales report, audit log | ✅ | ❌ | ✅ |

The full matrix is in `docs/PLAN.md` §3 and is enforced by
[`tests/test_permissions_matrix.py`](tests/test_permissions_matrix.py).

## API at a glance

| Endpoint | What it does |
|---|---|
| `GET /api/v1/orders?email&number&status&date_from&date_to` | Search, keyset-paginated (`cursor`) |
| `GET /api/v1/orders/{id}` · `/history` · `/price-breakdown` · `/refunds` | Detail, audit trail, how the price was computed, refunds |
| `POST /api/v1/orders` · `/orders/{id}/pay` | Create (priced server-side), pay via a mock gateway |
| `POST /api/v1/orders/{id}/refunds?dry_run=true` | Refund lines or everything; `Idempotency-Key` header |
| `POST /api/v1/orders/{id}/receipt/resend` | Queue a receipt e-mail (at most once per 5 minutes) |
| `GET/POST /api/v1/reservations`, `POST …/{id}/release` | Temporary stock holds |
| `GET/POST /api/v1/promo-codes` | Promo codes |
| `GET /api/v1/reports/sales?date_from&date_to` | Sales on a cash basis (≤ 366 days) |
| `GET /api/v1/audit-log` | Audit trail with filters |
| `GET /api/v1/policies/refunds` | The refund policy (markdown, versioned) |

Conventions:
- Money is integer cents, EUR only.
- Errors are `{"error": {"code", "message", "hint", "details"}}`.
- `X-Request-ID` is echoed back or generated.
- `X-DeskAPI-Client: api|mcp` labels the caller in the audit log. It is not a permission.

## Development

| Command | |
|---|---|
| `make test` | pytest against the `deskapi_test` database (never the dev one) |
| `make lint` / `make fmt` | ruff check + format |
| `make migrate` | apply migrations |
| `make reseed` | empty **every** table and seed again (also deletes users made by hand) |
| `make expire-reservations` | mark lapsed reservations expired (a cron job in production) |
| `make create-user EMAIL=… NAME=… ROLE=manager` | add a staff user |
| `make create-token EMAIL=… NAME=laptop` | new API token, printed once |
| `make revoke-token …` · `make deactivate-user EMAIL=…` | revoke access |
| `make shell` · `make logs` · `make down` | |

- **Seed options:** `SEED_ORDERS=300 make seed`, or run
  `docker compose run --rm api python -m scripts.seed --help`. The same `--seed` and
  `--anchor` give the same data (only the tokens are random).
- **Injection catalogue:** some seeded customer comments and names carry prompt-injection
  payloads from [`scripts/injections.py`](scripts/injections.py). `.local/seed_manifest.json`
  lists which orders carry which payload. Agents must treat customer text as data.
- **Migrations:** after changing migrations, run `docker compose build` before
  `docker compose run`, because the migrate image has the code baked in. The init script
  that creates `deskapi_test` only runs on a fresh volume; with an old volume, create the
  database by hand or run `docker compose down -v` (this deletes the data).

CI (GitHub Actions) builds the same containers and runs lint, `alembic check`, the tests and a
small seed on every push to `main` and on pull requests.

## MCP server in Claude Code

[`.mcp.json`](.mcp.json) adds the [`deskapi-mcp`](../deskapi-mcp/README.md) server in
project scope. It runs over stdio with `uv run --directory ../deskapi-mcp deskapi-mcp`, so
clone `deskapi-mcp` next to this repo. The file holds no secret: the token comes from your
shell, and `DESKAPI_TOKEN` has no default. Start `claude` from this repo's root folder:
`.mcp.json` uses the relative `--directory ../deskapi-mcp`, which resolves from there.

```bash
make create-token EMAIL=<your staff e-mail> NAME=claude   # printed once; use a support or analyst user
export DESKAPI_TOKEN=dk_...                              # DESKAPI_URL defaults to http://127.0.0.1:8010
claude mcp get deskapi        # shows "Pending approval" until you approve it
claude                        # approve the "deskapi" project server when asked; /mcp shows its status
```

[`.claude/settings.json`](.claude/settings.json) is committed. Claude Code asks before every
`refund_order`, `create_promo_code` and `resend_receipt` call, and the read-only deskapi
tools are allowed once you trust the folder. Read the refund preview before you approve the
confirm call. The security model and the tool list are in `../deskapi-mcp/docs/SECURITY.md`
and `../deskapi-mcp/README.md`.

### Guardrails

The same settings file keeps the agent on the MCP server and away from secrets:

- **Deny rules:** Claude's file tools cannot read or edit `.env` and `.env.*` at any depth
  (`.env.example` stays readable through a `!.env.example` carve-out), `.local/` here and in
  `../deskapi-mcp`, `../deskapi-mcp/.env*`, or `tokens*.json` and `mcp_tokens*` anywhere.
- **Ask rules:** `curl`, `wget`, `http`, `https`, `xh` and `nc` prompt first. The three
  write tools are named for the servers `deskapi`, `deskapi-http` (`make dev-http` in
  `../deskapi-mcp`) and `deskapi-http-manual` (its README's hand-made HTTP entry). No
  wildcard is used, because `mcp__deskapi-http__*` would also cover the read tools. The ask
  rules do not cover a server registered under another name (a custom `MCP_DEV_NAME`, which
  `make dev-http` accepts only if it starts with `deskapi-` or `deskapi_`). The hook below
  still covers any `deskapi-<suffix>` or `deskapi_<suffix>` name, and the server's
  `requiresUserInteraction` flag forces a prompt under any name.
- **Write tools:** `deskapi-mcp` marks `refund_order`, `create_promo_code` and
  `resend_receipt` with `anthropic/requiresUserInteraction`, so Claude Code prompts on every
  call in every mode (and denies it in `dontAsk` or an unattended `-p` run); no allow rule
  skips it.
- **Hook** [`.claude/hooks/deskapi_guard.py`](.claude/hooks/deskapi_guard.py) (PreToolUse):
  matches the three write tools on `deskapi`, any `deskapi-<suffix>` or `deskapi_<suffix>`
  server and plugin copies. It denies them when nobody is asked (`dontAsk`,
  `bypassPermissions`) and asks otherwise, and appends one line per write-tool call to
  `.local/mcp-audit.log` (no tokens, no reason text). For Bash and Monitor it blocks
  `DESKAPI_TOKEN`, `dk_` tokens and environment dumps, secret files, and, when a network
  client runs, auth headers and calls to DeskAPI (`:8010`, `api:8000`, the `DESKAPI_URL`
  host); the reason points the agent to the deskapi MCP tools. Ordinary `make test`,
  `pytest` and `git status`/`diff` are not affected. Tests: `make test-hooks` (host
  `python3`, no Docker; also run in CI).

These checks run in the client and match text, so they are easy to get around on purpose.
DeskAPI's roles and limits are the boundary. Details and limits:
`../deskapi-mcp/docs/SECURITY.md` §6.

## Security notes

- No real secrets in the repo. `.env.example` holds local-dev placeholders, and `.env` and
  `.local/` are git-ignored.
- API tokens are stored as SHA-256 hashes; plaintext is shown once (CLI) or written to
  `.local/tokens.json` (seed).
- Roles, the refund limit and stock checks are enforced server-side (services, row locks and
  database constraints), so clients such as the MCP server cannot bypass them.
