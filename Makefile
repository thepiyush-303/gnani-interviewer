# Run `make help` for the list. pnpm comes from corepack, so nothing is installed globally.
SHELL := /bin/bash
PNPM := corepack pnpm

SCHEMA    := packages/py-common/schema/interview-plan.v1.schema.json
OPENAPI   := packages/ts-client/openapi.json
TS_SCHEMA := packages/ts-client/src/schema.ts
GEN_CHECK := $(CURDIR)/.gen-check

.PHONY: help setup env db-setup migrate dev-api dev-web voice-server dev-agent synthetic demo-seed eval-check vision-model purge gen check-gen lint test check

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

setup: ## Install Python and Node dependencies
	uv sync
	$(PNPM) install
	./scripts/vision-model.sh

vision-model: ## Download the face model for the attention checks into apps/web/public/mediapipe/
	./scripts/vision-model.sh

env: ## Create .env with fresh local secrets, or add new settings to it (never changes a line)
	uv run python scripts/init_env.py

db-setup: ## Create the runtime DB role and the database (needs a CREATEDB+CREATEROLE owner)
	uv run python scripts/db_setup.py

migrate: ## Apply database migrations as the owner role
	uv run alembic -c services/api/alembic.ini upgrade head

dev-api: ## Run the API on :8000 with reload
	uv run uvicorn interviewer_api.main:app --reload --port 8000 \
		--reload-dir services/api/src --reload-dir packages/py-common/src

dev-web: ## Run the web app on :3000
	$(PNPM) --filter web dev

voice-server: ## Run a local LiveKit server on :7880 (downloads it once into tools/)
	uv run python scripts/livekit_server.py

purge: ## Delete recordings and transcripts past their retention period, and close stuck attempts (the API also does this in the background)
	uv run python -m interviewer_api.housekeeping all

dev-agent: ## Run the voice worker (needs the API and the LiveKit server)
	uv run python -m interviewer_agent.worker dev

synthetic: ## Run the synthetic candidate against the running API, LiveKit server and worker (Phase 4)
	uv run python -m interviewer_agent.synthetic

demo-seed: ## Add three finished, evaluated interviews to the demo company (needs the API running)
	uv run python -m interviewer_api.demo_seed

eval-check: ## Score the golden set: agreement with people, cheating cases, bias swaps
	uv run python -m interviewer_common.evaluation.quality

gen: ## Regenerate JSON Schema, OpenAPI and TypeScript types from the Python models
	uv run python -m interviewer_common.schema_export $(SCHEMA)
	uv run python -m interviewer_api.export_openapi $(OPENAPI)
	$(PNPM) --filter @interviewer/ts-client gen

# Regenerates into .gen-check/ (git-ignored, overwritten each run) and compares.
check-gen: ## Fail if generated files are stale (run `make gen` to fix)
	@mkdir -p $(GEN_CHECK)
	@uv run python -m interviewer_common.schema_export $(GEN_CHECK)/schema.json
	@uv run python -m interviewer_api.export_openapi $(GEN_CHECK)/openapi.json
	@$(PNPM) --silent --filter @interviewer/ts-client exec \
		openapi-typescript $(GEN_CHECK)/openapi.json -o $(GEN_CHECK)/schema.ts >/dev/null
	@diff -u $(SCHEMA) $(GEN_CHECK)/schema.json
	@diff -u $(OPENAPI) $(GEN_CHECK)/openapi.json
	@diff -u $(TS_SCHEMA) $(GEN_CHECK)/schema.ts
	@echo "generated files are up to date"

lint: ## Ruff, mypy, ESLint and TypeScript checks
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	uv run mypy scripts
	$(PNPM) -r --if-present lint
	$(PNPM) -r --if-present typecheck

test: ## Python tests (starts a throwaway Postgres; needs the server binaries installed)
	uv run pytest

check: lint test check-gen ## Everything CI runs, except the web build
