-- V006: FareWatch Scraper (scraper/). A separate schema: nothing here touches raw, core, ops or the dbt marts.
-- Idempotent: every object uses IF NOT EXISTS / CREATE OR REPLACE, so re-running is safe.

CREATE SCHEMA IF NOT EXISTS scrape;

------------------------------------------------------------------------
-- One row per execution of `python -m scraper run`
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scrape.run (
    run_id             uuid PRIMARY KEY,
    started_at         timestamptz NOT NULL DEFAULT now(),
    finished_at        timestamptz,
    host               text        NOT NULL,
    headed             boolean     NOT NULL DEFAULT false,
    sites_attempted    text[]      NOT NULL DEFAULT '{}',
    searches_done      integer     NOT NULL DEFAULT 0,
    observations_saved integer     NOT NULL DEFAULT 0,   -- new rows only, duplicates are not counted
    status             text        NOT NULL DEFAULT 'running'
                       CHECK (status IN ('running','success','partial','failed')),
    site_notes         jsonb       NOT NULL DEFAULT '{}'  -- per site: CAPTCHA, block, errors
);
CREATE INDEX IF NOT EXISTS run_started_idx ON scrape.run (started_at DESC);

------------------------------------------------------------------------
-- One row per search page opened
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scrape.search (
    search_id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id           uuid        NOT NULL REFERENCES scrape.run(run_id),
    site             text        NOT NULL,
    origin           char(3)     NOT NULL,
    destination      char(3)     NOT NULL,
    country          char(2)     NOT NULL,
    search_month     date        NOT NULL CHECK (extract(day FROM search_month) = 1),  -- month asked for; one page may carry the whole year
    url              text        NOT NULL,
    http_status      smallint,
    outcome          text        NOT NULL CHECK (outcome IN ('ok','empty','captcha','blocked','parse_error')),
    detail           text,
    observed_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS search_run_idx ON scrape.search (run_id);
CREATE INDEX IF NOT EXISTS search_site_observed_idx ON scrape.search (site, observed_at DESC);

------------------------------------------------------------------------
-- Fares. observed_at is the START OF THE HOUR of the observation, captured_at the exact instant.
-- A unique key on a hypertable must contain its partitioning column, so the hour slot is the
-- partitioning column itself: that lets the database refuse a second row for the same hour.
------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS scrape.fare_observation (
    observed_at         timestamptz NOT NULL CHECK (observed_at = date_trunc('hour', observed_at, 'UTC')),
    captured_at         timestamptz NOT NULL DEFAULT now(),
    quoted_at           timestamptz,            -- when the site itself last saw this price, if it says so
    run_id              uuid        NOT NULL REFERENCES scrape.run(run_id),
    site                text        NOT NULL,
    origin_iata         char(3)     NOT NULL,
    destination_iata    char(3)     NOT NULL,
    destination_country char(2)     NOT NULL,
    departure_date      date        NOT NULL,
    price_amount        numeric(12,2) NOT NULL CHECK (price_amount > 0),
    currency            char(3)     NOT NULL,
    airline             text,
    stops               smallint    CHECK (stops >= 0),
    duration_min        integer     CHECK (duration_min > 0),
    is_calendar_min     boolean     NOT NULL,   -- true = read from a calendar / month view
    observed_dow        smallint GENERATED ALWAYS AS
                        (extract(isodow FROM observed_at AT TIME ZONE 'America/Sao_Paulo')::smallint) STORED,  -- 1 = Monday
    observed_hour       smallint GENERATED ALWAYS AS
                        (extract(hour FROM observed_at AT TIME ZONE 'America/Sao_Paulo')::smallint) STORED,
    lead_time_days      integer  GENERATED ALWAYS AS
                        (departure_date - (observed_at AT TIME ZONE 'America/Sao_Paulo')::date) STORED,
    UNIQUE (site, origin_iata, destination_iata, departure_date, observed_at, is_calendar_min)
);
SELECT create_hypertable('scrape.fare_observation', 'observed_at', chunk_time_interval => interval '30 days', if_not_exists => true);
CREATE INDEX IF NOT EXISTS fare_observation_route_idx
    ON scrape.fare_observation (origin_iata, destination_iata, departure_date, observed_at DESC);
CREATE INDEX IF NOT EXISTS fare_observation_country_idx
    ON scrape.fare_observation (destination_country, departure_date, price_amount);

------------------------------------------------------------------------
-- Analysis views (BRL only)
------------------------------------------------------------------------
-- Latest price of each site, route and departure date that has not left yet.
CREATE OR REPLACE VIEW scrape.v_latest_fare AS
SELECT DISTINCT ON (site, origin_iata, destination_iata, departure_date)
       site, origin_iata, destination_iata, destination_country, departure_date,
       price_amount, currency, airline, stops, duration_min, is_calendar_min, lead_time_days, captured_at
  FROM scrape.fare_observation
 WHERE currency = 'BRL'
   AND departure_date >= (now() AT TIME ZONE 'America/Sao_Paulo')::date
 ORDER BY site, origin_iata, destination_iata, departure_date, observed_at DESC, price_amount;

-- Cheapest city of each country on each departure date.
CREATE OR REPLACE VIEW scrape.v_cheapest_city_per_country AS
SELECT DISTINCT ON (destination_country, departure_date)
       destination_country, departure_date, destination_iata, origin_iata, price_amount, currency, site, captured_at
  FROM scrape.v_latest_fare
 ORDER BY destination_country, departure_date, price_amount, destination_iata, origin_iata;

-- One row per distinct quote, placed at the moment the price was really seen. Both sites serve prices
-- their users found hours or days ago (quoted_at), so reading the same old quote in five runs must not
-- count as five observations, nor count for the hour of the run.
CREATE OR REPLACE VIEW scrape.v_quote AS
SELECT DISTINCT ON (site, origin_iata, destination_iata, departure_date, is_calendar_min, purchase_at, price_amount)
       site, origin_iata, destination_iata, destination_country, departure_date, is_calendar_min, price_amount,
       purchase_at,
       extract(isodow FROM purchase_at AT TIME ZONE 'America/Sao_Paulo')::smallint AS purchase_dow,   -- 1 = Monday
       extract(hour   FROM purchase_at AT TIME ZONE 'America/Sao_Paulo')::smallint AS purchase_hour,
       departure_date - (purchase_at AT TIME ZONE 'America/Sao_Paulo')::date       AS lead_time_days
  FROM (SELECT *, coalesce(quoted_at, captured_at) AS purchase_at
          FROM scrape.fare_observation WHERE currency = 'BRL') o
 ORDER BY site, origin_iata, destination_iata, departure_date, is_calendar_min, purchase_at, price_amount;

-- Each quote against the mean of the SAME site, route, departure date and view type. The raw minimum
-- depends on which routes happened to be searched; price_index (1.0 = usual) does not.
-- Only series with 2+ quotes say anything about when to buy.
CREATE OR REPLACE VIEW scrape.v_indexed_quote AS
SELECT q.*,
       price_amount / avg(price_amount) OVER w AS price_index,
       count(*) OVER w                         AS series_quotes
  FROM scrape.v_quote q
WINDOW w AS (PARTITION BY site, origin_iata, destination_iata, departure_date, is_calendar_min);

CREATE OR REPLACE VIEW scrape.v_price_by_purchase_weekday AS
SELECT destination_country, purchase_dow,
       min(price_amount) AS min_price,
       round(avg(price_index) FILTER (WHERE series_quotes > 1), 4) AS avg_price_index,
       count(*) AS quotes
  FROM scrape.v_indexed_quote
 GROUP BY destination_country, purchase_dow;

CREATE OR REPLACE VIEW scrape.v_price_by_purchase_hour AS
SELECT destination_country, purchase_hour,
       min(price_amount) AS min_price,
       round(avg(price_index) FILTER (WHERE series_quotes > 1), 4) AS avg_price_index,
       count(*) AS quotes
  FROM scrape.v_indexed_quote
 GROUP BY destination_country, purchase_hour;

-- Price by how far ahead the ticket is bought, in 30-day buckets (0 = 0 to 29 days).
CREATE OR REPLACE VIEW scrape.v_price_by_lead_time AS
SELECT destination_country, (lead_time_days / 30) * 30 AS lead_time_from_days,
       min(price_amount) AS min_price,
       round((percentile_cont(0.5) WITHIN GROUP (ORDER BY price_amount))::numeric, 2) AS median_price,
       count(*) AS quotes
  FROM scrape.v_quote
 WHERE lead_time_days >= 0
 GROUP BY destination_country, (lead_time_days / 30) * 30;

-- Cheapest origin-destination pairs, with the date that gives the price.
CREATE OR REPLACE VIEW scrape.v_cheapest_pairs AS
SELECT DISTINCT ON (origin_iata, destination_iata)
       origin_iata, destination_iata, destination_country, price_amount, currency, departure_date, site, captured_at
  FROM scrape.v_latest_fare
 ORDER BY origin_iata, destination_iata, price_amount, departure_date;

------------------------------------------------------------------------
-- Read access for the existing dashboard role
------------------------------------------------------------------------
GRANT USAGE ON SCHEMA scrape TO farewatch_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA scrape TO farewatch_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA scrape GRANT SELECT ON TABLES TO farewatch_reader;
