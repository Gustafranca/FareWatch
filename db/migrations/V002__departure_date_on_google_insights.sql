-- V002: flexible-date watches track up to 2 candidate days, and Google's price_insights /
-- price_history are per departure day. Add departure_date to both tables and to the history key.
-- Approved schema change (Phase 2). Idempotent.

ALTER TABLE core.fact_price_insight       ADD COLUMN IF NOT EXISTS departure_date date;
ALTER TABLE core.fact_price_history_point ADD COLUMN IF NOT EXISTS departure_date date;

-- Backfill from the raw request that produced each row (SerpApi outbound_date).
UPDATE core.fact_price_insight i SET departure_date = (r.params->>'outbound_date')::date
  FROM raw.fare_event r WHERE r.request_hash = i.request_hash AND i.departure_date IS NULL;
UPDATE core.fact_price_history_point h SET departure_date = (r.params->>'outbound_date')::date
  FROM raw.fare_event r WHERE r.request_hash = h.first_seen_request_hash AND h.departure_date IS NULL;
DELETE FROM core.fact_price_insight       WHERE departure_date IS NULL;
DELETE FROM core.fact_price_history_point WHERE departure_date IS NULL;

ALTER TABLE core.fact_price_insight       ALTER COLUMN departure_date SET NOT NULL;
ALTER TABLE core.fact_price_history_point ALTER COLUMN departure_date SET NOT NULL;

DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'fact_price_history_point_pkey_v2') THEN
    ALTER TABLE core.fact_price_history_point DROP CONSTRAINT IF EXISTS fact_price_history_point_pkey;
    ALTER TABLE core.fact_price_history_point
      ADD CONSTRAINT fact_price_history_point_pkey_v2 PRIMARY KEY (watch_id, departure_date, observed_at);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS fact_price_insight_watch_dep_idx
  ON core.fact_price_insight (watch_id, departure_date, fetched_at DESC);
