.PHONY: up down migrate seed reseed test lint logs local-api local-worker local-web

up:            ## Build and start every service
	docker compose up -d --build

down:          ## Stop services (keeps data)
	docker compose down

migrate:       ## Apply database migrations
	docker compose run --rm api alembic upgrade head

seed:          ## Create demo orgs, users, policies, conversations and evaluations
	docker compose run --rm api python -m app.seed.main

reseed:        ## Wipe all data and seed again
	docker compose run --rm api python -m app.seed.main --reset

logs:
	docker compose logs -f api worker

test:          ## Backend tests (needs a Postgres with pgvector; see README)
	cd backend && uv run pytest -q

lint:
	cd backend && uv run ruff check app tests
	cd frontend && npm run lint

# Without Docker: local Postgres + `uv run moto_server -p 4566`, backend/.env pointing at localhost
local-api:
	cd backend && uv run uvicorn app.main:app --reload --port 8000

local-worker:
	cd backend && uv run python -m app.workers.main

local-web:
	cd frontend && npm run dev
