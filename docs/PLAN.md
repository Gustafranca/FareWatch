# FareWatch: Phase 0 plan

Status: draft for review (Phase 0 checkpoint), 17 Dec 2026.
Companion files: `schemas/*.schema.json` (event contracts) and `sql/V001__init.sql` (Postgres DDL). Both move into the repo in Phase 1.

## 1. Repository tree

```
farewatch/
├── .env.example                  # variable NAMES only
├── .github/workflows/ci.yml      # Phase 6: lint, schema tests, dbt build on fixtures
├── Makefile                      # up / down / seed / test / replay / export-workflows
├── docker-compose.yml            # n8n, redpanda, redpanda-console, timescaledb, dashboard, dbt (job runner)
├── README.md                     # Phase 6
├── db/
│   ├── migrations/V001__init.sql # idempotent DDL (raw, core, ops)
│   └── seed/                     # airports, airlines, watchlist, fx_rate, quota_budget
├── redpanda/create-topics.sh     # idempotent `rpk topic create` for the 4 topics
├── schemas/                      # JSON Schema per topic + Advisor output contract
│   ├── fares.raw.schema.json
│   ├── fares.normalized.schema.json
│   ├── fares.dlq.schema.json
│   ├── insights.generated.schema.json
│   └── advisor_output.schema.json
├── n8n/
│   ├── workflows/                # exported JSON, one file per workflow
│   │   ├── 01_collector.json
│   │   ├── 02_normalizer.json
│   │   ├── 03_analyst.json
│   │   ├── 04_advisor.json
│   │   ├── 05_publisher.json
│   │   └── 99_error_handler.json
│   ├── credentials/              # credential TEMPLATES rendered from .env at seed time (gitignored output)
│   └── code/                     # source of the JS in Code nodes (tested by CI, inlined at export)
├── dbt/
│   ├── dbt_project.yml, profiles.yml (env-driven)
│   ├── models/sources.yml        # raw/core sources + freshness
│   ├── models/staging/           # stg_fare_quote, stg_price_insight, stg_price_history
│   └── models/marts/             # fare_daily_min, lead_time_curve, dow_and_time_of_day_effects,
│                                 # price_drop_events, below_typical_range
├── dashboard/
│   ├── Dockerfile, requirements.txt
│   ├── app.py
│   └── pages/ 1_Overview.py 2_Best_prices.py 3_Best_times.py 4_Trends.py 5_Pipeline_health.py
├── scripts/replay_fixtures.py    # publishes tests/fixtures/* to fares.raw (no live calls)
├── tests/
│   ├── fixtures/                 # recorded-shape JSON per source, incl. malformed_*.json
│   ├── test_schemas.py           # fixtures and sample events vs JSON Schemas
│   ├── test_normalizer.py        # Code-node JS logic via node, expected rows
│   └── test_e2e.sh               # make seed → replay → dbt build → assert rows
└── docs/
    ├── PLAN.md (this file), decisions.md
    └── screenshots/              # Phase 5
```

## 2. Data flow

```
watchlist ─► [1 Collector] ──quota guard──► SerpApi / Travelpayouts / (Duffel test) / (AeroDataBox)
                   │ raw event
                   ▼
              fares.raw ─► [2 Normalizer] ─► raw.fare_event + core.fact_* ─► fares.normalized
                                │ failures ─► fares.dlq
                                ▼
                         [3 Analyst] dbt build → SQL signals → core.fare_signal
                                ▼
                         [4 Advisor] Claude, signal rows only → strict JSON
                                ▼
                         [5 Publisher] validate + 24h dedupe → core.insights + insights.generated (+ weekly digest)
                                ▼
                         Streamlit (read-only: marts + core.insights + ops)
```

Kafka keys: `fares.raw` = request_hash, `fares.normalized` = record_id, `fares.dlq` = original key, `insights.generated` = dedupe_key. Topics: 3 partitions, replication 1 (single node), `fares.raw` retention 30 days (Postgres keeps the full history), `fares.dlq` retention 90 days.

## 3. Event schemas

Full JSON Schema (draft 2020-12) in `schemas/`. Summary:

| Topic | Shape | Key fields |
|---|---|---|
| `fares.raw` | one API call | source, endpoint, params (secrets stripped), request_hash, fetched_at, watch_id, http_status, is_test, payload (untouched) |
| `fares.normalized` | one typed record, `record_type` = fare_quote / price_insight / price_history_point | quote: route, dates, departure_local, airline, flight_numbers, stops, duration, price_amount+currency, price_base+base_currency, fx_rate |
| `fares.dlq` | one failure | stage (json_parse / schema_validation / payload_shape / currency / db_write), error_code, validation_errors[], original message + topic/partition/offset |
| `insights.generated` | one stored insight | insight_id, model, watch_id, input_signal_ids, dedupe_key, insight (= Advisor output) |

**request_hash** = sha256(source | endpoint | canonical params | poll_slot), where poll_slot is fetched_at truncated to the hour. Replaying an event dedupes; tomorrow's poll of the same route is a new row, so history is kept. The hour matches SerpApi's 1-hour free cache window.

**Advisor contract** (`advisor_output.schema.json`): `{route "GRU-LIS", dates{departure_date, return_date}, recommendation BUY|WAIT|WATCH, confidence 0..1, reasons[1..4], evidence{whitelisted signal names: number}}`. The Publisher adds a second check after the schema: every evidence value must equal the value in the signal row the model was given. A mismatch is logged to `ops.insight_rejects` and discarded.

## 4. Postgres DDL

See `sql/V001__init.sql`. Tables:

- `raw.fare_event`: append-only (trigger blocks UPDATE/DELETE), JSONB payload, unique request_hash.
- `core.dim_airport`, `core.dim_airline`, `core.dim_route`, `core.watchlist` (destination, origins[], flexible date window, trip length), `core.date_candidate` (cheapest days from discovery), `core.fx_rate`.
- V002 (approved 17 Dec): `departure_date` on `core.fact_price_insight` and `core.fact_price_history_point` (and in the history key), because a flexible-date watch tracks up to 2 days.
- V003 (approved 17 Dec): `core.study_panel`, one fixed departure day per watch for the purchase-timing study. `marts.purchase_timing_effects` compares weekday and time of day of the search on that day; `staging.stg_calendar_price` exposes every day of the calendar sweeps and feeds `marts.lead_time_curve`.
- V004 (17 Dec): `core.anac_traffic_monthly`, ANAC's 10-year traffic CSV (volumes, no prices; `make load-anac`). `marts.route_month_occupancy` shows which months fly emptiest.
- V005 (17 Dec): `core.anac_fare_sold`, ANAC's microdata of international fares sold (month of sale, USD, no flight date; `make load-anac-fares`). Feeds `marts.fare_by_purchase_month` and `marts.fare_paid_by_year`.
- Hypertables: `core.fact_fare_quote` (PK quote_id+fetched_at; generated departure_hour, departure_dow), `core.fact_price_insight` (Google's typical range per search), `core.fact_price_history_point` (Google's price_history series, gives free backfill on the first call per watch).
- `core.fare_signal` (Analyst output, unique per watch_id+as_of), `core.insights` + `core.insert_insight_dedup()` (24h dedupe under an advisory lock), `core.insight_digest` (one row per ISO week, upsert).
- `ops.dbt_job` (Analyst → dbt container job queue, at most one queued job).
- `ops.pipeline_runs`, `ops.quota_budget` + `ops.quota_ledger` + `ops.reserve_quota()` / `ops.settle_quota()`, `ops.insight_rejects`, `ops.alerts` (error workflow writes here; the dashboard shows it, nothing is sent anywhere).
- Role `farewatch_reader` (SELECT only) for the dashboard.

Checked: the DDL ran twice on PostgreSQL 16 with TimescaleDB stubbed (Phase 0), then on the real timescaledb 2.32.3-pg17 image (Phase 1). Postgres is 17 because n8n 3.x warns that 16 is outside its supported range. Quota guard test: with limit 250, reserve 25 and used 224, the first reserve succeeded, the second was refused, and settling a cached call refunded it (used back to 224). An UPDATE on raw.fare_event was rejected with "raw.fare_event is append-only".

## 5. Monthly quota budget (free tiers)

Routes (from gustavo, 17 Dec): origins São Paulo GRU, Belo Horizonte CNF, Rio GIG to Lisbon LIS, Madrid MAD, Rome FCO, Paris CDG, Shanghai PVG. Connections allowed (stops = any). That is 15 origin-destination pairs, grouped into 5 destination watches.

**Flexible dates (approved 17 Dec):** one-way trips, any departure from 1 Aug 2027 (window open-ended), the system finds the cheapest day. Seed: 5 watches with origins {GRU,CNF,GIG}, calendar_origin GRU, window_start 2027-08-01, window_end NULL, trip_length_days NULL (one way), max_stops NULL (any). Two steps:
1. *Discovery*, weekly per destination: one SerpApi `google_flights_calendar` call from GRU prices every day in the window (doc: https://serpapi.com/google-flights-calendar-api; single departure airport only). Travelpayouts `grouped_prices` adds per-day cheapest prices for all 15 pairs for free. The cheapest 1–2 days go to `core.date_candidate`.
2. *Tracking*: the collector spends `google_flights` searches only on active candidates (all 3 origins in one search). Both engines share the one SerpApi budget.

**Key trick:** SerpApi's `departure_id` accepts several airports separated by commas (doc: "You can specify multiple departure airports by separating them with a comma."). So one search `GRU,CNF,GIG → LIS` returns fares from all three origins, and each fare keeps its own departure airport. Adding CNF and GIG costs no extra SerpApi quota. One caveat: Google's `price_insights` (typical range, price history) then describes the combined search, not each origin separately. Per-origin comparisons come from our own stored fares and from Travelpayouts.

| Source | Provider limit (doc) | Our monthly budget | Per watch / month | Schedule |
|---|---|---|---|---|
| SerpApi (both engines) | 250 searches/mo, 50/hour. Cached (1 h), errored and failed searches are not counted; empty answers are (seen 17 Dec). The month starts on the signup day | 225 (25 held in reserve), at most 8 a day: ≈150 study panel + ≈22 calendar (5 destinations × weekly, empty answers retried next day) + ≈50 tracking | ≈30 panel + ≈10 tracking google_flights per destination | Panel: the same departure day once a day, at 8h/12h/17h/21h in rotation. Tracking of other candidate days with what is left. By days to departure: >60 d every 3 days (≈10), 21–60 d every 2 days (≈15), <21 d daily (≈30). The planner caps the day's calls at remaining ÷ days left in month, highest priority first |
| Travelpayouts Data API | No monthly cap. 600 req/min on `prices_for_dates` and `grouped_prices`, 300/min on `get_latest_prices`. Data is cached up to 48 h | 3,000 (self-imposed) | ≈180 per origin-destination pair | Per pair: `grouped_prices` for each month in the window (Aug–Nov 2027 = 4) every 2 days (60) + `prices_for_dates` for the best candidate's month every 6 h (120). 15 pairs ≈ 2,700 |
| Duffel (flag `ENABLE_DUFFEL=false`) | Test mode is free and returns synthetic offers | 150 test calls | 30 | Daily per destination watch, only when the flag is on. Rows are `is_test=true` and excluded from marts |
| AeroDataBox (flag `ENABLE_AERODATABOX=false`) | Basic plan: 400 units, hard limit. Status = 2 units, delay stats = 6 units | 300 units (100 reserve) | 60 units | Monthly flight-delay stats for the top 2 flight numbers per destination (5×2×6 = 60 units), plus status checks in the final week before departure |

Schema impact (still Phase 0, so no approval needed): `core.watchlist` gets `origins char(3)[]` so one watch can hold GRU,CNF,GIG; `fact_fare_quote` already stores the real origin via `route_id`.

## 6. Findings that change the brief (need your call)

1. **n8n can't run dbt out of the box** (Execute Command is excluded by default in n8n v3.7.0, and the image has no Python). **Decided 17 Dec:** dbt runs in its own container (official dbt-postgres image). The Analyst inserts a row into `ops.dbt_job`, the dbt container claims it, runs `dbt build` and writes the result back, and the Analyst waits for `success` before computing signals.
2. **n8n blocks `$env` in expressions by default** (`N8N_BLOCK_ENV_ACCESS_IN_NODE` is not "false"). Plan: API keys never go through `$env`. `make seed` creates n8n credentials from `.env` with `n8n import:credentials`, and only non-secret settings (LLM_MODEL, BASE_CURRENCY, feature flags) go into the n8n container's environment with env access allowed. The Anthropic Chat Model node (v1.4+) takes a model ID, so `={{ $env.LLM_MODEL }}` works.
3. **No JSON Schema validator node in n8n.** The Normalizer validates in a Code node with a hand-written validator generated from the schemas. CI validates fixtures against the real JSON Schemas in Python.
4. **Currency:** none of the sources provides FX rates. SerpApi and Travelpayouts both accept a `currency` parameter, so we request BASE_CURRENCY directly (fx_rate = 1). Duffel prices in the airline's currency, so it uses `core.fx_rate`, which you maintain. A missing rate sends the message to the DLQ.
5. **Duffel test mode returns synthetic airlines and prices.** It is useful to prove the integration, but it can't feed real insights, so those rows are flagged `is_test` and excluded from marts.
6. **AeroDataBox Basic is 400 units with a hard limit.** The provider page mentions a 7-day trial, and the marketplace plan doesn't state a duration. I'll check again before Phase 2.
7. **"Alerts"** from the error workflow go to `ops.alerts` and the Pipeline health page, because you ruled out messaging channels.

## 7. Dependencies to approve

Named in your brief: n8n, Redpanda, Redpanda Console, TimescaleDB, dbt-core + dbt-postgres, Streamlit, Claude.
Not named, needed: `psycopg[binary]`, `pandas`, `plotly` (dashboard charts and heatmap), `streamlit-autorefresh` or a plain `st.rerun` timer (I'll use the timer, no package), `pytest`, `jsonschema`, `ruff`, `sqlfluff` (lint), `kafka` client for the replay script (`confluent-kafka`), and Docker's `postgres:16`-compatible client tools in CI.

## 8. Doc sources checked (cited again in each client's code)

- SerpApi Google Flights: https://serpapi.com/google-flights-api, calendar: https://serpapi.com/google-flights-calendar-api and price insights https://serpapi.com/google-flights-price-insights. Pricing/quota: https://serpapi.com/pricing
- Travelpayouts Data API: https://support.travelpayouts.com/hc/en-us/articles/203956163 and rate limits https://support.travelpayouts.com/hc/en-us/articles/4402565416594
- Duffel offer requests: https://duffel.com/docs/api/offer-requests (`Duffel-Version: v2`)
- AeroDataBox (API.market): https://api.market/blog/aedbx/aerodatabox/aerodatabox-flight-data-api-tutorial
- n8n source: https://github.com/n8n-io/n8n (Kafka + Kafka Trigger v2, Postgres, Schedule, Error Trigger, AI Agent, Anthropic Chat Model v1.6, Structured Output Parser)

No contradiction with your brief was found in the provider docs. Quota used so far: 0 calls on every source.
