.PHONY: up down migrate seed reseed test lint logs local-api local-worker local-web eval-mock eval-bedrock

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

# Reference scenarios (eval/). The runner rebuilds the target database, whose name must end in _eval.
EVAL_DATABASE_URL ?= postgresql+psycopg://localhost/qa_eval
BEDROCK_REGION ?= ap-south-1
PROMPT_VERSION ?= 2
BENCHMARK ?= r1

eval-mock:     ## Reference scenarios on the mock models (no credentials)
	cd backend && DATABASE_URL=$(EVAL_DATABASE_URL) EMBEDDING_PROVIDER=mock \
	  uv run python ../eval/run_eval.py --revision $(BENCHMARK) --configs mock-strict,mock-cheap-lenient \
	  --baseline mock-strict --candidate mock-cheap-lenient --name mock-strict-vs-lenient$(if $(filter-out r1,$(BENCHMARK)),-$(BENCHMARK))

eval-bedrock:  ## Real Bedrock, Nova Pro vs Nova Micro: make eval-bedrock AWS_PROFILE_BEDROCK=qa-bedrock
	test -n "$(AWS_PROFILE_BEDROCK)" || (echo "set AWS_PROFILE_BEDROCK" && false)
	cd backend && DATABASE_URL=$(EVAL_DATABASE_URL) EMBEDDING_PROVIDER=bedrock \
	  BEDROCK_AWS_PROFILE=$(AWS_PROFILE_BEDROCK) BEDROCK_REGION=$(BEDROCK_REGION) AWS_REGION=$(BEDROCK_REGION) \
	  uv run python ../eval/run_eval.py --revision $(BENCHMARK) --configs bedrock-nova-pro,bedrock-nova-micro \
	  --baseline bedrock-nova-pro --candidate bedrock-nova-micro --prompt-version $(PROMPT_VERSION) \
	  --name bedrock-nova-pro-vs-nova-micro-prompt-v$(PROMPT_VERSION)$(if $(filter-out r1,$(BENCHMARK)),-$(BENCHMARK))
