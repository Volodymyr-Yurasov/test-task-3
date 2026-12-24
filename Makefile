.PHONY: env up down logs test test-skills test-hooks check-money check-endpoints check-api api-snapshot lint fmt migrate shell create-user create-token revoke-token deactivate-user expire-reservations seed reseed

env:
	@test -f .env || (cp .env.example .env && echo "Created .env from .env.example")

up: env
	docker compose up -d --build --wait api

down:
	docker compose down

logs:
	docker compose logs -f

test: env
	docker compose run --rm api pytest

# Tests of the scripts shipped with .claude/skills (no database needed)
test-skills: env
	docker compose run --rm -T --no-deps api pytest -q -p no:cacheprovider .claude/skills

# Tests of the Claude Code guard hook (.claude/hooks); host python3, stdlib only
test-hooks:
	python3 -m unittest discover -s .claude/hooks -p 'test_*.py'

# No float / unsafe rounding in money code (deskapi-money skill)
check-money: env
	docker compose run --rm -T --no-deps api python .claude/skills/deskapi-money/scripts/check_money.py --all

# Every /api/v1 route vs the permission matrix (deskapi-new-endpoint skill)
check-endpoints: env
	docker compose run --rm -T --no-deps api python .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py

# HTTP contract vs docs/openapi.json (deskapi-api-contract skill)
# make check-api            the API matches the snapshot, no unrecorded breaking change
# make check-api BASE=main  also: every break since main is recorded in docs/API_CHANGES.md
check-api: env
	@base=""; rm -f .api-baseline.tmp .api-baseline-changes.tmp; \
	if [ -n "$(BASE)" ]; then \
	  git rev-parse -q --verify "$(BASE)^{commit}" >/dev/null || { echo "check-api: unknown git ref $(BASE)"; exit 2; }; \
	  if git show "$(BASE):docs/openapi.json" > .api-baseline.tmp 2>/dev/null; then \
	    git show "$(BASE):docs/API_CHANGES.md" > .api-baseline-changes.tmp 2>/dev/null || : > .api-baseline-changes.tmp; \
	    base="--baseline .api-baseline.tmp --baseline-changelog .api-baseline-changes.tmp"; \
	  else rm -f .api-baseline.tmp; echo "check-api: no docs/openapi.json at $(BASE), baseline skipped"; fi; \
	fi; \
	docker compose run --rm -T --no-deps api python .claude/skills/deskapi-api-contract/scripts/api_contract.py check $$base; \
	status=$$?; rm -f .api-baseline.tmp .api-baseline-changes.tmp; exit $$status

# make api-snapshot                      refresh docs/openapi.json (refused on breaking changes)
# make api-snapshot REASON="why"         refresh and record the breaks in docs/API_CHANGES.md
# (REASON reaches the script as an environment variable, so quotes are safe; make still
# expands `$`, write `$$` for a literal dollar sign)
api-snapshot: env
	docker compose run --rm -T --no-deps --user "$$(id -u):$$(id -g)" -e REASON api sh -c \
	  'python .claude/skills/deskapi-api-contract/scripts/api_contract.py snapshot $${REASON:+--accept-breaking "$$REASON"}'

lint: env
	docker compose run --rm --no-deps api sh -c "ruff check . && ruff format --check ."

fmt: env
	docker compose run --rm --no-deps api sh -c "ruff check --fix . && ruff format ."

migrate: env
	docker compose run --rm migrate

shell: env
	docker compose run --rm api bash

# make create-user EMAIL=a@b.c NAME="Ann Lee" ROLE=manager
create-user: env
	docker compose run --rm api python -m app.cli create-user --email "$(EMAIL)" --name "$(NAME)" --role "$(ROLE)"

# make create-token EMAIL=a@b.c NAME=laptop   (token is printed once)
create-token: env
	docker compose run --rm -T api python -m app.cli create-token --email "$(EMAIL)" --name "$(NAME)"

# make revoke-token EMAIL=a@b.c NAME=laptop   (or: make revoke-token ID=3)
revoke-token: env
	docker compose run --rm -T api python -m app.cli revoke-token $(if $(ID),--id "$(ID)",--email "$(EMAIL)" --name "$(NAME)")

# make deactivate-user EMAIL=a@b.c
deactivate-user: env
	docker compose run --rm -T api python -m app.cli deactivate-user --email "$(EMAIL)"

# make expire-reservations   (run from cron in production)
expire-reservations: env
	docker compose run --rm -T api python -m app.jobs expire-reservations

# make seed            (empty database only; SEED_ORDERS=N to change the order count)
# make reseed          (empties EVERY table first, incl. users/tokens from create-user)
seed: env
	docker compose run --rm -T -e SEED_ORDERS api python -m scripts.seed

reseed: env
	docker compose run --rm -T -e SEED_ORDERS api python -m scripts.seed --reset
