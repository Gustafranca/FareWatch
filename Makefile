# FareWatch. All targets are idempotent and safe to re-run.
COMPOSE := docker compose
RUN     := $(COMPOSE) run --rm -T

.PHONY: up down seed migrate topics n8n-import workflows replay collect-dry-run dbt-build dbt-freshness test validate test-integration test-live load-anac load-anac-fares ps logs psql clean prod-up prod-down prod-ps prod-logs prod-seed backup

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

validate: ## Run every validation skill against the running stack (make up && make seed first); summary in validation/
	python3 .claude/skills/validate-all/check.py --json validation/results.json --summary validation/summary.md

test-integration: ## pytest tests/integration against the running stack; leaves DB and topics as found
	python3 -m pytest -m integration tests/integration

test-live: ## Opt-in: tests/live calls real APIs and spends quota. Requires CONFIRM=yes. Never run in CI
	@test "$(CONFIRM)" = "yes" || (echo "tests/live spends API quota. Re-run with: make test-live CONFIRM=yes" && exit 1)
	FW_LIVE_CONFIRM=yes python3 -m pytest -m live tests/live

load-anac: ## Load ANAC's monthly traffic CSV (FILE=data/Base_10_anos.csv) into core.anac_traffic_monthly
	scripts/load_anac.sh $(or $(FILE),data/Base_10_anos.csv)

load-anac-fares: ## Load ANAC's international fare files (FILES="data/*.zip") into core.anac_fare_sold
	python3 scripts/load_anac_fares.py $(or $(FILES),data/*.zip)

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

psql:    ## Open psql as the admin user
	$(COMPOSE) exec timescaledb sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

clean:   ## Stop services AND delete all data volumes
	$(COMPOSE) --profile tools down -v

# ---- production (one public server, docs/DEPLOY.md) ----
PROD := docker compose -f docker-compose.yml -f docker-compose.prod.yml

prod-up: ## Production: start everything plus Caddy (HTTPS for the dashboard only); needs FAREWATCH_DOMAIN in .env
	@test -f .env || (echo "Missing .env: cp .env.example .env and fill it in" && exit 1)
	$(PROD) up -d --build --wait

prod-seed: ## Production: load reference data + watchlist, import n8n credentials and workflows
	$(PROD) run --rm -T migrate
	$(PROD) run --rm -T topics
	$(PROD) run --rm -T seed
	$(PROD) run --rm -T n8n-import

prod-down: ## Production: stop services (data volumes and certificates are kept)
	$(PROD) --profile tools down

prod-ps:
	$(PROD) ps

prod-logs:
	$(PROD) logs -f --tail=100

backup:  ## Production: pg_dump both databases to ~/farewatch-backups (kept 14 days)
	bash deploy/backup.sh

# ---- browser scraper (scraper/README.md) ----
.PHONY: scrape-run scrape-status scrape-test

scrape-run: ## Search the flight sites once and store the fares (ARGS="--headed --max-searches 3")
	python3 -m scraper run $(ARGS)

scrape-status: ## Last scraper runs, rows per site and last errors
	python3 -m scraper status

scrape-test: ## Scraper tests; the database ones are skipped when the stack is down
	python3 -m pytest -q scraper/tests
