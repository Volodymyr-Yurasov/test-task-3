.PHONY: env up down logs test test-skills check-money check-endpoints lint fmt migrate shell create-user create-token revoke-token deactivate-user expire-reservations seed reseed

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

# No float / unsafe rounding in money code (deskapi-money skill)
check-money: env
	docker compose run --rm -T --no-deps api python .claude/skills/deskapi-money/scripts/check_money.py --all

# Every /api/v1 route vs the permission matrix (deskapi-new-endpoint skill)
check-endpoints: env
	docker compose run --rm -T --no-deps api python .claude/skills/deskapi-new-endpoint/scripts/check_endpoints.py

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
