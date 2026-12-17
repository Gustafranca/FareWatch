-- Normalizer write: one statement, all inserts idempotent (ON CONFLICT DO NOTHING).
-- $1 = {"raw": {...}, "messages": [...fares.normalized...], "candidates": [...]}
-- Returns the record_ids that were NEW, so only those are published to fares.normalized.
WITH input AS (SELECT $1::jsonb AS j),
msgs AS (SELECT m FROM input, jsonb_array_elements(j->'messages') m),
raw_ins AS (
  INSERT INTO raw.fare_event (event_id, source, endpoint, params, request_hash, watch_id, http_status, is_test, fetched_at, payload)
  SELECT (r->>'event_id')::uuid, r->>'source', r->>'endpoint', r->'params', r->>'request_hash',
         (r->>'watch_id')::int, (r->>'http_status')::int, (r->>'is_test')::boolean, (r->>'fetched_at')::timestamptz, r->'payload'
  FROM input, LATERAL (SELECT j->'raw' AS r) x
  ON CONFLICT DO NOTHING
  RETURNING request_hash
),
quotes AS (
  SELECT m->>'record_id' AS quote_id, (m->>'fetched_at')::timestamptz AS fetched_at, m->>'request_hash' AS request_hash,
         m->>'source' AS source, (m->>'is_test')::boolean AS is_test, m->'quote' AS q
  FROM msgs WHERE m->>'record_type' = 'fare_quote'
),
airlines AS (
  INSERT INTO core.dim_airline (iata, name)
  SELECT DISTINCT ON (q->>'airline_iata') q->>'airline_iata', coalesce(q->>'airline_name', q->>'airline_iata')
  FROM quotes WHERE q->>'airline_iata' IS NOT NULL
  ON CONFLICT (iata) DO NOTHING
  RETURNING iata
),
quote_ins AS (
  INSERT INTO core.fact_fare_quote (quote_id, fetched_at, request_hash, source, watch_id, route_id, departure_date, return_date,
         departure_local, days_to_departure, airline_iata, flight_numbers, stops, duration_min, cabin,
         price_amount, price_currency, fx_rate, price_base, base_currency, result_group, is_test)
  SELECT qt.quote_id, qt.fetched_at, qt.request_hash, qt.source, (qt.q->>'watch_id')::int, r.route_id,
         (qt.q->>'departure_date')::date, (qt.q->>'return_date')::date, (qt.q->>'departure_local')::timestamp,
         (qt.q->>'departure_date')::date - (qt.fetched_at AT TIME ZONE ap.tz)::date,
         qt.q->>'airline_iata', ARRAY(SELECT jsonb_array_elements_text(qt.q->'flight_numbers')),
         (qt.q->>'stops')::int, (qt.q->>'duration_min')::int, qt.q->>'cabin',
         (qt.q->>'price_amount')::numeric, qt.q->>'price_currency', (qt.q->>'fx_rate')::numeric,
         (qt.q->>'price_base')::numeric, qt.q->>'base_currency', qt.q->>'result_group', qt.is_test
  FROM quotes qt
  JOIN core.dim_route r ON r.origin = qt.q->>'origin' AND r.destination = qt.q->>'destination'
  JOIN core.dim_airport ap ON ap.iata = r.origin
  ON CONFLICT DO NOTHING
  RETURNING quote_id
),
insight_ins AS (
  INSERT INTO core.fact_price_insight (request_hash, fetched_at, watch_id, departure_date, lowest_price, price_level, typical_low, typical_high, base_currency)
  SELECT m->>'request_hash', (m->>'fetched_at')::timestamptz, (m->'insight'->>'watch_id')::int, (m->>'departure_date')::date,
         (m->'insight'->>'lowest_price')::numeric, m->'insight'->>'price_level',
         (m->'insight'->>'typical_low')::numeric, (m->'insight'->>'typical_high')::numeric, m->'insight'->>'base_currency'
  FROM msgs WHERE m->>'record_type' = 'price_insight'
  ON CONFLICT DO NOTHING
  RETURNING request_hash
),
history_ins AS (
  INSERT INTO core.fact_price_history_point (watch_id, departure_date, observed_at, price_base, base_currency, first_seen_request_hash)
  SELECT (m->'point'->>'watch_id')::int, (m->>'departure_date')::date, (m->'point'->>'observed_at')::timestamptz,
         (m->'point'->>'price_base')::numeric, m->'point'->>'base_currency', m->>'request_hash'
  FROM msgs WHERE m->>'record_type' = 'price_history_point'
  ON CONFLICT DO NOTHING
  RETURNING watch_id, departure_date, observed_at
),
cand_ins AS (
  INSERT INTO core.date_candidate (watch_id, departure_date, return_date, discovered_price, base_currency, discovered_by, discovered_at, rank, active)
  SELECT (c->>'watch_id')::int, (c->>'departure_date')::date, (c->>'return_date')::date, (c->>'discovered_price')::numeric,
         c->>'base_currency', c->>'discovered_by', (j->'raw'->>'fetched_at')::timestamptz, 0, true
  FROM input, jsonb_array_elements(j->'candidates') c
  ON CONFLICT (watch_id, departure_date) DO UPDATE
    SET discovered_price = EXCLUDED.discovered_price, discovered_by = EXCLUDED.discovered_by, discovered_at = EXCLUDED.discovered_at
    WHERE EXCLUDED.discovered_at > core.date_candidate.discovered_at
  RETURNING watch_id
)
SELECT
  (SELECT count(*) FROM raw_ins)::int                       AS raw_new,
  (SELECT count(*) FROM quotes)::int                        AS quotes_in,
  (SELECT count(*) FROM airlines)::int                      AS airlines_new,
  (SELECT count(*) FROM cand_ins)::int                      AS candidates_upserted,
  coalesce((SELECT jsonb_agg(quote_id) FROM quote_ins), '[]'::jsonb)
  || coalesce((SELECT jsonb_agg(m->>'record_id') FROM msgs, insight_ins i
               WHERE m->>'record_type' = 'price_insight' AND m->>'request_hash' = i.request_hash), '[]'::jsonb)
  || coalesce((SELECT jsonb_agg(m->>'record_id') FROM msgs, history_ins h
               WHERE m->>'record_type' = 'price_history_point' AND (m->'point'->>'watch_id')::int = h.watch_id
                 AND (m->>'departure_date')::date = h.departure_date
                 AND (m->'point'->>'observed_at')::timestamptz = h.observed_at), '[]'::jsonb) AS new_record_ids;
