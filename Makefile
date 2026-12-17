# FareWatch. All targets are idempotent and safe to re-run.
COMPOSE := docker compose
RUN     := $(COMPOSE) run --rm -T

.PHONY: up down seed migrate topics n8n-import workflows replay collect-dry-run dbt-build dbt-freshness test ps logs psql clean

up:      ## Build, run migrations and topic creation, start all services, wait for every healthcheck
	@test -f .env || (echo "Missing .env: cp .env.example .env and fill it in" && exit 1)
	$(COMPOSE) up -d --build --wait

down:    ## Stop services (data volumes are kept)
	$(COMPOSE) --profile tools down

migrate: ## Apply db/migrations (skips ones already applied)
	$(RUN) migrate

topics:  ## Create Redpanda topics if missing
	$(RUN) topics

seed: migrate topics  ## Load reference data and the watchlist, import n8n credentials + workflows
	$(RUN) seed
	$(MAKE) n8n-import

workflows: ## Regenerate n8n/workflows/*.json from n8n/code and n8n/sql
	python3 scripts/build_workflows.py

n8n-import: ## Import credentials (from .env) and workflows into n8n and activate them (running n8n picks it up)
	$(RUN) n8n-import

collect-dry-run: ## Run the Collector once: plan + reserve quota, then refund. No API is called
	$(COMPOSE) run --rm -T -e COLLECTOR_DRY_RUN=true --entrypoint n8n n8n-import execute --id=FwCollector00001

replay:  ## Publish every fixture to fares.raw, shifted so the newest fetch is today (no API calls)
	$(COMPOSE) exec -T timescaledb sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -q' < tests/seed/fx_test.sql
	python3 scripts/replay_fixtures.py --produce --rebase

dbt-build: ## Build and test all dbt models (inside the dbt container)
	$(COMPOSE) exec -T dbt dbt build

dbt-freshness: ## Check source freshness
	$(COMPOSE) exec -T dbt dbt source freshness

test:    ## Unit + schema tests (fixtures only, never calls an API)
	node --test tests/js/*.test.js
	python3 -m pytest -q tests/

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

psql:    ## Open psql as the admin user
	$(COMPOSE) exec timescaledb sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

clean:   ## Stop services AND delete all data volumes
	$(COMPOSE) --profile tools down -v
