# FareWatch. All targets are idempotent and safe to re-run.
COMPOSE := docker compose
RUN     := $(COMPOSE) run --rm -T

.PHONY: up down seed migrate topics ps logs psql clean

up:      ## Build, run migrations and topic creation, start all services, wait for every healthcheck
	@test -f .env || (echo "Missing .env: cp .env.example .env and fill it in" && exit 1)
	$(COMPOSE) up -d --build --wait

down:    ## Stop services (data volumes are kept)
	$(COMPOSE) --profile tools down

migrate: ## Apply db/migrations (skips ones already applied)
	$(RUN) migrate

topics:  ## Create Redpanda topics if missing
	$(RUN) topics

seed: migrate topics  ## Load reference data and the watchlist
	$(RUN) seed

ps:
	$(COMPOSE) ps

logs:
	$(COMPOSE) logs -f --tail=100

psql:    ## Open psql as the admin user
	$(COMPOSE) exec timescaledb sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

clean:   ## Stop services AND delete all data volumes
	$(COMPOSE) --profile tools down -v
