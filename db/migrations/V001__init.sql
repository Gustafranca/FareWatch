-- FareWatch initial schema.
-- Idempotent: every object uses IF NOT EXISTS / CREATE OR REPLACE, so re-running is safe.
-- Requires PostgreSQL 17 + TimescaleDB (timescale/timescaledb:2.32.3-pg17; n8n 3.x needs Postgres 17+).

CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS pgcrypto;

CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS core;
CREATE SCHEMA IF NOT EXISTS ops;
-- dbt builds into: staging, marts (created by dbt itself)

------------------------------------------------------------------------
-- raw: append-only landing zone, one row per API call
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.fare_event (
    raw_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    event_id      uuid        NOT NULL UNIQUE,
    source        text        NOT NULL CHECK (source IN ('serpapi_google_flights','travelpayouts','duffel','aerodatabox')),
    endpoint      text        NOT NULL,
    params        jsonb       NOT NULL,          -- secrets stripped
    request_hash  char(64)    NOT NULL UNIQUE,   -- dedupe key (see fares.raw schema)
    watch_id      integer,
    http_status   smallint    NOT NULL,
    is_test       boolean     NOT NULL DEFAULT false,
    fetched_at    timestamptz NOT NULL,
    payload       jsonb       NOT NULL,
    ingested_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS fare_event_source_fetched_idx ON raw.fare_event (source, fetched_at DESC);

-- Enforce append-only: no UPDATE or DELETE on raw.
CREATE OR REPLACE FUNCTION raw.forbid_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'raw.% is append-only', TG_TABLE_NAME;
END $$;
DROP TRIGGER IF EXISTS fare_event_append_only ON raw.fare_event;
CREATE TRIGGER fare_event_append_only BEFORE UPDATE OR DELETE ON raw.fare_event
    FOR EACH ROW EXECUTE FUNCTION raw.forbid_mutation();

------------------------------------------------------------------------
-- core: dimensions
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS core.dim_airport (
    iata     char(3) PRIMARY KEY CHECK (iata ~ '^[A-Z]{3}$'),
    name     text NOT NULL,
    city     text,
    country  char(2),
    tz       text NOT NULL            -- IANA zone, used for local departure hour
);

CREATE TABLE IF NOT EXISTS core.dim_airline (
    iata  varchar(3) PRIMARY KEY CHECK (iata ~ '^[A-Z0-9]{2,3}$'),
    name  text NOT NULL
);

CREATE TABLE IF NOT EXISTS core.dim_route (
    route_id     integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    origin       char(3) NOT NULL REFERENCES core.dim_airport(iata),
    destination  char(3) NOT NULL REFERENCES core.dim_airport(iata),
    CHECK (origin <> destination),
    UNIQUE (origin, destination)
);

CREATE TABLE IF NOT EXISTS core.watchlist (
    watch_id          integer GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    destination       char(3)  NOT NULL REFERENCES core.dim_airport(iata),
    origins           char(3)[] NOT NULL CHECK (cardinality(origins) BETWEEN 1 AND 7),  -- one google_flights search covers all
    calendar_origin   char(3)  NOT NULL,      -- google_flights_calendar takes a single airport (GRU)
    window_start      date     NOT NULL,      -- flexible dates: cheapest day in [window_start, window_end]
    window_end        date,                   -- NULL = open-ended (bounded by what airlines sell)
    trip_length_days  smallint CHECK (trip_length_days BETWEEN 1 AND 90),  -- NULL = one way
    trip_type         text     GENERATED ALWAYS AS (CASE WHEN trip_length_days IS NULL THEN 'one_way' ELSE 'round_trip' END) STORED,
    cabin             text     NOT NULL DEFAULT 'economy' CHECK (cabin IN ('economy','premium_economy','business','first')),
    adults            smallint NOT NULL DEFAULT 1 CHECK (adults BETWEEN 1 AND 9),
    max_stops         smallint CHECK (max_stops BETWEEN 0 AND 2),   -- NULL = any number of stops
    priority          smallint NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 3),
    active            boolean  NOT NULL DEFAULT true,
    created_at        timestamptz NOT NULL DEFAULT now(),
    CHECK (window_end IS NULL OR window_end >= window_start),
    UNIQUE NULLS NOT DISTINCT (destination, origins, window_start, window_end, trip_length_days, cabin, adults)
);

-- Discovery output: the cheapest days found by the calendar sweep (and Travelpayouts).
-- The collector spends google_flights quota only on active candidates; picks refresh weekly.
CREATE TABLE IF NOT EXISTS core.date_candidate (
    watch_id        integer NOT NULL REFERENCES core.watchlist(watch_id),
    departure_date  date    NOT NULL,
    return_date     date,
    discovered_price numeric(12,2) NOT NULL,
    base_currency   char(3) NOT NULL,
    discovered_by   text    NOT NULL CHECK (discovered_by IN ('serpapi_calendar','travelpayouts')),
    discovered_at   timestamptz NOT NULL,
    rank            smallint NOT NULL,          -- 1 = cheapest
    active          boolean NOT NULL DEFAULT true,
    PRIMARY KEY (watch_id, departure_date)
);

-- Fallback FX table. Collectors request BASE_CURRENCY directly where the API allows it
-- (SerpApi `currency`, Travelpayouts `currency`), so this is only needed for Duffel,
-- which prices in the airline's currency. Rows are maintained by `make seed` / by hand.
CREATE TABLE IF NOT EXISTS core.fx_rate (
    currency       char(3) NOT NULL,
    base_currency  char(3) NOT NULL,
    valid_from     date    NOT NULL,
    rate           numeric(18,8) NOT NULL CHECK (rate > 0),   -- 1 unit of currency = rate base units
    source         text    NOT NULL DEFAULT 'manual',
    PRIMARY KEY (currency, base_currency, valid_from)
);

------------------------------------------------------------------------
-- core: facts (TimescaleDB hypertables, partitioned on fetched_at)
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS core.fact_fare_quote (
    quote_id          char(64)    NOT NULL,   -- sha256(request_hash|offer identity)
    fetched_at        timestamptz NOT NULL,
    request_hash      char(64)    NOT NULL,
    source            text        NOT NULL,
    watch_id          integer     REFERENCES core.watchlist(watch_id),
    route_id          integer     NOT NULL REFERENCES core.dim_route(route_id),
    departure_date    date        NOT NULL,
    return_date       date,
    departure_local   timestamp,              -- wall clock at origin; NULL if source gives date only
    departure_hour    smallint GENERATED ALWAYS AS (extract(hour FROM departure_local)::smallint) STORED,
    departure_dow     smallint GENERATED ALWAYS AS (extract(isodow FROM departure_date)::smallint) STORED,
    days_to_departure integer     NOT NULL,   -- departure_date - fetched_at::date (origin tz)
    airline_iata      varchar(3)  REFERENCES core.dim_airline(iata),
    flight_numbers    text[]      NOT NULL DEFAULT '{}',
    stops             smallint    NOT NULL CHECK (stops >= 0),
    duration_min      integer,
    cabin             text        NOT NULL,
    price_amount      numeric(12,2) NOT NULL CHECK (price_amount > 0),
    price_currency    char(3)     NOT NULL,
    fx_rate           numeric(18,8) NOT NULL,
    price_base        numeric(12,2) NOT NULL CHECK (price_base > 0),
    base_currency     char(3)     NOT NULL,
    result_group      text,                   -- best | other | cached
    is_test           boolean     NOT NULL DEFAULT false,
    PRIMARY KEY (quote_id, fetched_at)
);
SELECT create_hypertable('core.fact_fare_quote', 'fetched_at', chunk_time_interval => interval '7 days', if_not_exists => true);
CREATE INDEX IF NOT EXISTS fact_fare_quote_watch_idx ON core.fact_fare_quote (watch_id, fetched_at DESC);
CREATE INDEX IF NOT EXISTS fact_fare_quote_route_dep_idx ON core.fact_fare_quote (route_id, departure_date, fetched_at DESC);

-- One row per SerpApi search: Google's own price_insights block.
CREATE TABLE IF NOT EXISTS core.fact_price_insight (
    request_hash   char(64)    NOT NULL,
    fetched_at     timestamptz NOT NULL,
    watch_id       integer     NOT NULL REFERENCES core.watchlist(watch_id),
    lowest_price   numeric(12,2),
    price_level    text,
    typical_low    numeric(12,2),
    typical_high   numeric(12,2),
    base_currency  char(3)     NOT NULL,
    PRIMARY KEY (request_hash, fetched_at)
);
SELECT create_hypertable('core.fact_price_insight', 'fetched_at', chunk_time_interval => interval '30 days', if_not_exists => true);

-- Google's price_history series (backfills history for free on the first call per watch).
CREATE TABLE IF NOT EXISTS core.fact_price_history_point (
    watch_id       integer     NOT NULL REFERENCES core.watchlist(watch_id),
    observed_at    timestamptz NOT NULL,
    price_base     numeric(12,2) NOT NULL,
    base_currency  char(3)     NOT NULL,
    first_seen_request_hash char(64) NOT NULL,
    PRIMARY KEY (watch_id, observed_at)
);
SELECT create_hypertable('core.fact_price_history_point', 'observed_at', chunk_time_interval => interval '30 days', if_not_exists => true);

------------------------------------------------------------------------
-- core: Analyst signals, Advisor insights, Publisher digest
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS core.fare_signal (
    signal_id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    computed_at        timestamptz NOT NULL DEFAULT now(),
    as_of              timestamptz NOT NULL,       -- newest quote used
    watch_id           integer     NOT NULL REFERENCES core.watchlist(watch_id),
    departure_date     date        NOT NULL,
    return_date        date,
    current_min_price  numeric(12,2),
    base_currency      char(3)     NOT NULL,
    typical_low        numeric(12,2),
    typical_high       numeric(12,2),
    pctile_vs_history  numeric(5,4),                -- 0..1
    z_vs_typical       numeric(8,3),
    drop_pct_24h       numeric(8,4),
    drop_pct_7d        numeric(8,4),
    days_to_departure  integer,
    dtd_bucket         text CHECK (dtd_bucket IN ('0-7','8-14','15-30','31-60','61-90','91+')),
    best_window_days_min integer,
    best_window_days_max integer,
    below_typical      boolean,
    n_observations     integer     NOT NULL,
    UNIQUE (watch_id, departure_date, as_of)        -- idempotent re-runs
);

CREATE TABLE IF NOT EXISTS core.insights (
    insight_id        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    generated_at      timestamptz NOT NULL DEFAULT now(),
    model             text        NOT NULL,
    watch_id          integer     NOT NULL REFERENCES core.watchlist(watch_id),
    departure_date    date        NOT NULL,
    return_date       date,
    recommendation    text        NOT NULL CHECK (recommendation IN ('BUY','WAIT','WATCH')),
    confidence        numeric(4,3) NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    reasons           jsonb       NOT NULL,
    evidence          jsonb       NOT NULL,
    payload           jsonb       NOT NULL,         -- full validated Advisor JSON
    input_signal_ids  bigint[]    NOT NULL,
    dedupe_key        char(64)    NOT NULL
);
CREATE INDEX IF NOT EXISTS insights_watch_generated_idx ON core.insights (watch_id, generated_at DESC);
CREATE INDEX IF NOT EXISTS insights_dedupe_idx ON core.insights (dedupe_key, generated_at DESC);

-- 24h dedupe: insert only if the same dedupe_key was not stored in the last 24 hours.
CREATE OR REPLACE FUNCTION core.insert_insight_dedup(
    p_model text, p_watch_id integer, p_departure_date date, p_return_date date, p_recommendation text, p_confidence numeric,
    p_reasons jsonb, p_evidence jsonb, p_payload jsonb, p_signal_ids bigint[], p_dedupe_key char(64)
) RETURNS uuid LANGUAGE plpgsql AS $$
DECLARE v_id uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtext(p_dedupe_key));
    IF EXISTS (SELECT 1 FROM core.insights
               WHERE dedupe_key = p_dedupe_key AND generated_at > now() - interval '24 hours') THEN
        RETURN NULL;
    END IF;
    INSERT INTO core.insights (model, watch_id, departure_date, return_date, recommendation, confidence, reasons, evidence, payload, input_signal_ids, dedupe_key)
    VALUES (p_model, p_watch_id, p_departure_date, p_return_date, p_recommendation, p_confidence, p_reasons, p_evidence, p_payload, p_signal_ids, p_dedupe_key)
    RETURNING insight_id INTO v_id;
    RETURN v_id;
END $$;

CREATE TABLE IF NOT EXISTS core.insight_digest (
    week_start        date PRIMARY KEY,              -- ISO week Monday; upsert makes it idempotent
    generated_at      timestamptz NOT NULL DEFAULT now(),
    n_insights        integer NOT NULL,
    n_buy             integer NOT NULL,
    n_wait            integer NOT NULL,
    n_watch           integer NOT NULL,
    best_deal         jsonb,                         -- deterministic: lowest pctile_vs_history this week
    insight_ids       uuid[] NOT NULL
);

------------------------------------------------------------------------
-- ops: observability, quota, rejects, alerts
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS ops.pipeline_runs (
    run_id         uuid PRIMARY KEY,
    agent          text NOT NULL CHECK (agent IN ('collector','normalizer','analyst','advisor','publisher','error_handler','dbt')),
    n8n_execution_id text,
    started_at     timestamptz NOT NULL DEFAULT now(),
    finished_at    timestamptz,
    status         text NOT NULL DEFAULT 'running' CHECK (status IN ('running','success','partial','failed','skipped')),
    rows_in        integer NOT NULL DEFAULT 0,
    rows_out       integer NOT NULL DEFAULT 0,
    errors         integer NOT NULL DEFAULT 0,
    quota_used     integer NOT NULL DEFAULT 0,
    details        jsonb   NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS pipeline_runs_agent_started_idx ON ops.pipeline_runs (agent, started_at DESC);

-- Standing plan per source; the month rows in ops.quota_budget are created from it on first use.
CREATE TABLE IF NOT EXISTS ops.quota_plan (
    source         text PRIMARY KEY,
    monthly_limit  integer NOT NULL CHECK (monthly_limit >= 0),
    reserve        integer NOT NULL DEFAULT 0 CHECK (reserve >= 0),
    unit_note      text
);

CREATE TABLE IF NOT EXISTS ops.quota_budget (
    source         text    NOT NULL,
    month          date    NOT NULL CHECK (month = date_trunc('month', month)::date),
    monthly_limit  integer NOT NULL CHECK (monthly_limit >= 0),  -- provider's hard cap
    reserve        integer NOT NULL DEFAULT 0,                    -- held back for retries/manual
    used           integer NOT NULL DEFAULT 0,
    PRIMARY KEY (source, month),
    CHECK (used <= monthly_limit)
);

CREATE TABLE IF NOT EXISTS ops.quota_ledger (
    ledger_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source         text NOT NULL,
    reserved_at    timestamptz NOT NULL DEFAULT now(),
    units          integer NOT NULL CHECK (units > 0),
    watch_id       integer,
    run_id         uuid,
    outcome        text NOT NULL DEFAULT 'reserved' CHECK (outcome IN ('reserved','success','error','cached','refunded'))
);

-- Atomic quota guard. Called before EVERY external call. Returns ledger_id, or NULL if over budget.
CREATE OR REPLACE FUNCTION ops.reserve_quota(p_source text, p_units integer, p_watch_id integer, p_run_id uuid)
RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE v_month date := date_trunc('month', now())::date; v_ok boolean; v_id bigint;
BEGIN
    INSERT INTO ops.quota_budget (source, month, monthly_limit, reserve)
    SELECT source, v_month, monthly_limit, reserve FROM ops.quota_plan WHERE source = p_source
    ON CONFLICT (source, month) DO NOTHING;
    UPDATE ops.quota_budget
       SET used = used + p_units
     WHERE source = p_source AND month = v_month
       AND used + p_units <= monthly_limit - reserve
    RETURNING true INTO v_ok;
    IF v_ok IS NULL THEN RETURN NULL; END IF;   -- no budget row or over budget: refuse
    INSERT INTO ops.quota_ledger (source, units, watch_id, run_id) VALUES (p_source, p_units, p_watch_id, p_run_id)
    RETURNING ledger_id INTO v_id;
    RETURN v_id;
END $$;

-- SerpApi does not bill cached or failed searches, so the collector refunds them.
CREATE OR REPLACE FUNCTION ops.settle_quota(p_ledger_id bigint, p_outcome text) RETURNS void LANGUAGE plpgsql AS $$
DECLARE r record;
BEGIN
    UPDATE ops.quota_ledger SET outcome = p_outcome WHERE ledger_id = p_ledger_id AND outcome = 'reserved' RETURNING * INTO r;
    IF r IS NULL THEN RETURN; END IF;           -- already settled: idempotent
    IF p_outcome IN ('cached','error','refunded') THEN
        UPDATE ops.quota_budget SET used = greatest(used - r.units, 0)
         WHERE source = r.source AND month = date_trunc('month', r.reserved_at)::date;
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS ops.insight_rejects (
    reject_id      bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    rejected_at    timestamptz NOT NULL DEFAULT now(),
    model          text,
    watch_id       integer,
    input_signal_ids bigint[],
    reason         text NOT NULL,      -- json_parse | schema | evidence_mismatch
    detail         text,
    raw_output     text
);

-- Written by the n8n error workflow; shown on the dashboard's Pipeline health page (no external notifications).
CREATE TABLE IF NOT EXISTS ops.alerts (
    alert_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    raised_at      timestamptz NOT NULL DEFAULT now(),
    workflow       text NOT NULL,
    n8n_execution_id text,
    node           text,
    message        text NOT NULL,
    acknowledged   boolean NOT NULL DEFAULT false
);

-- dbt job queue: the n8n Analyst inserts a 'queued' row; the dbt container claims it
-- (FOR UPDATE SKIP LOCKED), runs `dbt build`, and writes the outcome back.
CREATE TABLE IF NOT EXISTS ops.dbt_job (
    job_id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    requested_at   timestamptz NOT NULL DEFAULT now(),
    requested_by   uuid,                -- ops.pipeline_runs.run_id of the Analyst run
    command        text NOT NULL DEFAULT 'build' CHECK (command IN ('build','test','source freshness')),
    status         text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','success','failed')),
    started_at     timestamptz,
    finished_at    timestamptz,
    exit_code      integer,
    summary        jsonb NOT NULL DEFAULT '{}'   -- parsed from dbt run_results.json
);
-- At most one queued job at a time, so repeated Analyst runs don't pile up builds.
CREATE UNIQUE INDEX IF NOT EXISTS dbt_job_one_queued ON ops.dbt_job ((true)) WHERE status = 'queued';

-- Read-only role for the Streamlit dashboard.
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'farewatch_reader') THEN
        CREATE ROLE farewatch_reader NOLOGIN;
    END IF;
END $$;
GRANT USAGE ON SCHEMA core, ops TO farewatch_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA core, ops TO farewatch_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA core, ops GRANT SELECT ON TABLES TO farewatch_reader;
