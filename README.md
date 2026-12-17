# FareWatch

**A flight-price monitoring system that tells you when to buy.**
FareWatch tracks one-way fares from São Paulo (GRU), Belo Horizonte (CNF) and Rio (GIG) to Lisbon, Madrid, Rome, Paris and Shanghai for any departure after 1 Aug 2027. It works out the cheapest day to fly and gives a **BUY / WAIT / WATCH** call. Every call is backed by numbers that SQL computed.

It runs on free API tiers and stays inside their monthly quotas. Without any API key, it also runs end to end on recorded fixtures.

![Overview page: KPIs and AI insight cards](docs/screenshots/01_overview.png)

| | |
|---|---|
| **Stack** | n8n · Redpanda (Kafka API) · TimescaleDB (Postgres 17) · dbt · Streamlit · Docker Compose |
| **AI** | n8n AI Agent with Gemini (free tier) by default, Claude as an option. The model writes the explanation, never the numbers |
| **Data** | SerpApi Google Flights + calendar, Travelpayouts. Duffel and AeroDataBox are optional and off by default |
| **Quality** | JSON Schema on every Kafka topic, dbt tests, a dead-letter queue, idempotent re-runs, a pipeline-run log, CI on every push |

---

## Architecture

```mermaid
flowchart LR
    API["Flight APIs<br/>SerpApi · Travelpayouts"] --> C["01 Collector<br/>quota-guarded"]
    C --> RAW[("fares.raw")]
    RAW --> N["02 Normalizer<br/>validate · to BRL"]
    N -- invalid --> DLQ[("fares.dlq")]
    N --> DB[("TimescaleDB<br/>raw · core · ops")]
    N --> NORM[("fares.normalized")]
    DB --> DBT["dbt marts"]
    DBT --> A["03 Analyst<br/>SQL signals"]
    A --> AD["04 Advisor<br/>LLM · strict JSON"]
    AD <--> LLM{{"Gemini or Claude"}}
    AD --> P["05 Publisher<br/>dedupe · digest"]
    P --> DB
    P --> INS[("insights.generated")]
    DB --> UI["Streamlit dashboard<br/>read-only"]

    classDef agent fill:#e8f0fe,stroke:#3b6fd8,color:#111;
    classDef topic fill:#fff4e0,stroke:#d98a00,color:#111;
    class C,N,A,AD,P agent;
    class RAW,DLQ,NORM,INS topic;
```

Blue boxes are the five n8n workflows. Orange cylinders are Redpanda topics.

**How a fare becomes a recommendation**

1. The **Collector** plans the hour's API calls by days to departure. Before each call it reserves quota in Postgres, so it can never go over a monthly limit. It then publishes each raw response to `fares.raw`.
2. The **Normalizer** validates every event against a JSON Schema and converts prices to BRL. It writes facts to TimescaleDB and sends anything malformed to `fares.dlq` with the reason attached.
3. The **Analyst** queues a `dbt build` in the dbt container and waits for it. It then computes signals in SQL: percentile against price history, distance from Google's typical range, 24 h and 7 d drops, and the best booking window.
4. The **Advisor** gives each signal to an LLM and asks for strict JSON. Each reply is parsed and schema-checked, and every number in it is compared with the SQL evidence. A reply that fails any check is stored in `ops.insight_rejects` and never shown.
5. The **Publisher** stores the insights with a 24 h dedupe key, emits `insights.generated` and updates the weekly digest. The dashboard reads it all from Postgres.

---

## The n8n workflows

Each agent is an n8n workflow, exported as JSON to [`n8n/workflows/`](n8n/workflows/). They are generated from [`scripts/build_workflows.py`](scripts/build_workflows.py), and their SQL and JS live as plain files under [`n8n/sql/`](n8n/sql/) and [`n8n/code/`](n8n/code/), so they can be reviewed and unit tested. Every workflow writes a row to `ops.pipeline_runs`. One error workflow catches failures from all of them.

**01 · Collector:** hourly or on demand. Plan calls, reserve quota, call the APIs (dry-run mode refunds instead), publish `fares.raw`, settle quota.
![n8n Collector workflow](docs/n8n/collector.png)

**02 · Normalizer:** Kafka trigger on `fares.raw`. Validate, convert currency, write to Postgres, and publish only new records to `fares.normalized`. Invalid events go to `fares.dlq`.
![n8n Normalizer workflow](docs/n8n/normalizer.png)

**03 · Analyst:** hourly. Queue a dbt build, poll until it finishes, compute signals in SQL, and hand any new signals to the Advisor.
![n8n Analyst workflow](docs/n8n/analyst.png)

**04 · Advisor:** an AI Agent node with Gemini or Claude, chosen by `LLM_PROVIDER`. In fixture mode, recorded replies are used instead, so tests make no LLM calls. Every reply goes through *Parse & validate*. Invalid replies go to *Log reject*.
![n8n Advisor workflow](docs/n8n/advisor.png)

**05 · Publisher:** store each insight with its dedupe key, publish `insights.generated`, refresh the weekly digest.
![n8n Publisher workflow](docs/n8n/publisher.png)

---

## Data model

Three schemas: `raw` keeps every API response untouched and append-only, `core` holds the cleaned facts and the outputs, and `ops` holds the operational state. Fact tables are TimescaleDB hypertables.

```mermaid
erDiagram
    raw_fare_event {
        bigint raw_id PK
        uuid event_id
        text source
        char request_hash
        int watch_id
        jsonb payload
        timestamptz fetched_at
    }
    core_watchlist {
        int watch_id PK
        char destination
        char_array origins
        date window_start
        text trip_type
        int max_stops
    }
    core_dim_route {
        int route_id PK
        char origin
        char destination
    }
    core_date_candidate {
        int watch_id FK
        date departure_date
        numeric discovered_price
        text discovered_by
    }
    core_fact_fare_quote {
        char quote_id PK
        timestamptz fetched_at
        int watch_id FK
        int route_id FK
        date departure_date
        int stops
        numeric price_base
        text source
    }
    core_fact_price_history_point {
        int watch_id FK
        date departure_date
        timestamptz observed_at
        numeric price_base
    }
    core_fact_price_insight {
        char request_hash
        int watch_id FK
        date departure_date
        numeric typical_low
        numeric typical_high
    }
    core_fare_signal {
        bigint signal_id PK
        int watch_id FK
        date departure_date
        numeric current_min_price
        numeric pctile_vs_history
        numeric drop_pct_7d
        bool below_typical
    }
    core_insights {
        uuid insight_id PK
        int watch_id FK
        date departure_date
        text recommendation
        numeric confidence
        jsonb evidence
        char dedupe_key
    }
    ops_pipeline_runs {
        uuid run_id PK
        text agent
        text status
        int rows_in
        int rows_out
    }
    ops_quota_budget {
        text source PK
        date month PK
        int monthly_limit
        int used
    }

    core_watchlist ||--o{ core_date_candidate : "cheapest days"
    core_watchlist ||--o{ raw_fare_event : "requested for"
    core_watchlist ||--o{ core_fact_fare_quote : ""
    core_dim_route ||--o{ core_fact_fare_quote : ""
    core_watchlist ||--o{ core_fact_price_history_point : ""
    core_watchlist ||--o{ core_fact_price_insight : ""
    core_watchlist ||--o{ core_fare_signal : ""
    core_fare_signal }o--o{ core_insights : "input_signal_ids"
```

**dbt marts** (in [`dbt/models/marts/`](dbt/models/marts/)): `fare_daily_min`, `lead_time_curve`, `dow_and_time_of_day_effects`, `price_drop_events`, `below_typical_range`. They are built from staging views over `core`, and tested with `not_null`, `unique`, `accepted_values`, positive-price checks and source freshness.

---

## How to run

You need Docker with Compose v2, Python 3.12 and Node 22.

```bash
cp .env.example .env      # fill in values; leave API keys empty to stay on fixtures
make up                   # build, migrate, create topics, start everything, wait for healthchecks
make seed                 # watchlist + reference data, import n8n credentials and workflows
make replay               # publish the recorded fixtures to fares.raw (no API calls)
make test                 # JS + schema tests, fixtures only
```

| Service | URL |
|---|---|
| Dashboard | http://localhost:8501 |
| n8n | http://localhost:5678 |
| Redpanda Console | http://localhost:8080 |

After `make replay`, open n8n and run **03 · Analyst** with *Run now*, or wait for the hourly schedule. The insight cards then appear on the dashboard.

**Going live.** Put your keys in `.env`: `SERPAPI_API_KEY`, `TRAVELPAYOUTS_TOKEN`, and `GEMINI_API_KEY` (free at Google AI Studio) or `ANTHROPIC_API_KEY`. Then set `COLLECTOR_DRY_RUN=false` and `ADVISOR_MODE=live`. Secrets only ever come from `.env`, and `.env.example` lists the names only.

Other useful targets: `make collect-dry-run`, `make dbt-build`, `make validate` (full validation suite against the running stack), `make down`.

---

## Design decisions and trade-offs

**Polling, then streaming.** No flight API offers push, so the Collector has to poll. It polls on a schedule set by days to departure: every 3 days when the flight is more than 60 days away, every 2 days at 21 to 60 days, and daily in the last 3 weeks. Everything after the poll is a stream through Redpanda. That decouples slow, quota-limited fetching from processing, lets the Normalizer be replayed from the topic, and gives bad data a home in `fares.dlq` instead of a crash. The cost is one more service to run, which is why there is a single-node Redpanda rather than a Kafka cluster.

**The LLM never does math.** Percentiles, drops, typical ranges and booking windows are all SQL in dbt and the Analyst. The model only receives those numbers and turns them into a recommendation with reasons. Its reply must be strict JSON that matches a schema, and every number it quotes must match the SQL evidence. Otherwise the reply is discarded and logged to `ops.insight_rejects`. To prove the guard works, each fixture run also sends one deliberately wrong reply, the *guard probe*, and the run fails if that reply gets through. This keeps insights reproducible and auditable, and it means a small free model like Gemini Flash is good enough.

**Quota strategy.** SerpApi's free tier is 250 searches a month, so every one counts:
- Quota is reserved in Postgres *before* each call, with a row lock, and settled or refunded after. Concurrent runs can't overspend, and 25 searches are held back as a reserve.
- One search covers all three origins, because SerpApi accepts `departure_id=GRU,CNF,GIG`. That gives 15 airport pairs for the price of 5.
- A weekly calendar search finds the cheapest 1 or 2 days per destination, and daily tracking searches are spent only on those days.
- Travelpayouts (no monthly cap, cached data) fills in the per-day price picture for free.
- The planner caps each day at the remaining budget divided by the days left in the month.

| Source | Provider limit | FareWatch budget |
|---|---|---|
| SerpApi | 250 / month | 225 + 25 reserve (≈22 calendar, ≈200 tracking) |
| Travelpayouts | rate-limited only | 3,000 / month (self-imposed) |
| Duffel (off) | test mode free | 150 test calls, rows flagged `is_test` |
| AeroDataBox (off) | 400 units | 300 + 100 reserve |

**Other choices**
- **dbt in its own container.** The Analyst inserts a row into `ops.dbt_job`, and the dbt container picks it up. n8n never runs shell commands, and a unique index allows only one queued build at a time.
- **Idempotent everywhere.** Migrations skip what's already applied, raw events dedupe on `event_id`, quotes on a content hash, and insights on `(watch, date, recommendation)` within 24 h. Re-running any step changes nothing.
- **Read-only dashboard.** Streamlit connects with a reader role that has `SELECT` only, so the UI can't change data.

---

## Results

These are on the recorded fixtures: 30 days of history, 225 API responses across 5 destinations and 3 origins.

- **Ingestion:** 221 events normalized, and the 4 deliberately malformed ones landed in `fares.dlq`, each with its original key and reason.
- **Modeling:** `dbt build` passes with 47 models and tests.
- **Insights:** 4 BUY (Lisbon, Madrid, Rome, Paris) and 1 WAIT (Shanghai). The guard probe was rejected as expected. A second run stored 0 new insights and skipped 5 duplicates.
- **Tests:** `make test` runs 9 JS and 15 Python tests. CI starts the whole stack, seeds it, and runs the validation suite and the integration tests on every push.
- **Quota:** 0 live API calls during development and CI.

| Best prices | Best times to book and fly |
|---|---|
| ![Best prices](docs/screenshots/02_best_prices.png) | ![Weekday × hour heatmap and lead-time curve](docs/screenshots/03_best_times.png) |
| **Trends** | **Pipeline health** |
| ![Price trends](docs/screenshots/04_trends.png) | ![Runs, quota and rejects](docs/screenshots/05_pipeline_health.png) |

---

## Repository layout

```
db/migrations/      SQL migrations (raw, core, ops schemas)
schemas/            JSON Schemas for every Kafka topic
n8n/workflows/      exported workflows · n8n/sql, n8n/code: their SQL and JS
scripts/            workflow builder, fixture generator and replayer
dbt/                staging, intermediate and mart models with tests
dashboard/          Streamlit app (6 pages)
tests/              fixtures, JS unit tests, schema tests, integration tests
validation/, .claude/skills/   end-to-end validation suite used by CI
docs/               plan, screenshots, n8n canvases
```
