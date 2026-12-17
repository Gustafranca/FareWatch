-- Deterministic buy/wait signals per watch and tracked departure day. All numbers come from SQL;
-- the LLM only reads them. Idempotent: one row per (watch, departure day, as_of).
-- Inputs: dbt models staging.int_watch_daily_min, staging.stg_price_insight, staging.stg_price_history,
--         marts.lead_time_curve. $1 = Analyst run_id (for logging only).
WITH latest AS (
  -- newest daily minimum per watch and departure day, seen in the last 3 days
  SELECT DISTINCT ON (watch_id, departure_date) *
  FROM staging.int_watch_daily_min
  WHERE fetched_date >= (now() AT TIME ZONE 'America/Sao_Paulo')::date - 3
    AND departure_date > (now() AT TIME ZONE 'America/Sao_Paulo')::date
  ORDER BY watch_id, departure_date, fetched_date DESC
),
as_of AS (
  SELECT watch_id, departure_date, max(fetched_at) AS as_of
  FROM staging.stg_fare_quote WHERE source = 'serpapi_google_flights'
  GROUP BY 1, 2
),
history AS (
  -- every price we know for this watch/day: our daily minimums + Google's price_history
  SELECT watch_id, departure_date, min_price AS price FROM staging.int_watch_daily_min
  UNION ALL
  SELECT watch_id, departure_date, price_base FROM staging.stg_price_history
),
pctile AS (
  SELECT l.watch_id, l.departure_date,
         round((count(*) FILTER (WHERE h.price < l.min_price))::numeric / nullif(count(*), 0), 4) AS pctile_vs_history,
         count(*)::int AS n_observations
  FROM latest l JOIN history h USING (watch_id, departure_date)
  GROUP BY 1, 2
),
typical AS (
  SELECT DISTINCT ON (watch_id, departure_date) watch_id, departure_date, typical_low, typical_high
  FROM staging.stg_price_insight
  ORDER BY watch_id, departure_date, fetched_at DESC
),
prev AS (
  SELECT l.watch_id, l.departure_date,
         (SELECT d.min_price FROM staging.int_watch_daily_min d
           WHERE d.watch_id = l.watch_id AND d.departure_date = l.departure_date AND d.fetched_date = l.fetched_date - 1) AS price_24h,
         (SELECT d.min_price FROM staging.int_watch_daily_min d
           WHERE d.watch_id = l.watch_id AND d.departure_date = l.departure_date
             AND d.fetched_date BETWEEN l.fetched_date - 8 AND l.fetched_date - 6
           ORDER BY abs((l.fetched_date - 7) - d.fetched_date), d.fetched_date LIMIT 1) AS price_7d
  FROM latest l
),
window_ AS (
  SELECT DISTINCT watch_id, best_window_days_min, best_window_days_max FROM marts.lead_time_curve
),
ins AS (
  INSERT INTO core.fare_signal (as_of, watch_id, departure_date, return_date, current_min_price, base_currency,
         typical_low, typical_high, pctile_vs_history, z_vs_typical, drop_pct_24h, drop_pct_7d,
         days_to_departure, dtd_bucket, best_window_days_min, best_window_days_max, below_typical, n_observations)
  SELECT a.as_of, l.watch_id, l.departure_date, NULL, l.min_price, l.base_currency,
         t.typical_low, t.typical_high, p.pctile_vs_history,
         -- z vs typical range: treat Google's typical range as mean ± 1 standard deviation
         round(((l.min_price - (t.typical_low + t.typical_high) / 2) / nullif((t.typical_high - t.typical_low) / 2, 0))::numeric, 3),
         round(((l.min_price - pv.price_24h) / nullif(pv.price_24h, 0))::numeric, 4),
         round(((l.min_price - pv.price_7d) / nullif(pv.price_7d, 0))::numeric, 4),
         l.departure_date - (now() AT TIME ZONE 'America/Sao_Paulo')::date,
         CASE WHEN l.departure_date - (now() AT TIME ZONE 'America/Sao_Paulo')::date <= 7 THEN '0-7'
              WHEN l.departure_date - (now() AT TIME ZONE 'America/Sao_Paulo')::date <= 14 THEN '8-14'
              WHEN l.departure_date - (now() AT TIME ZONE 'America/Sao_Paulo')::date <= 30 THEN '15-30'
              WHEN l.departure_date - (now() AT TIME ZONE 'America/Sao_Paulo')::date <= 60 THEN '31-60'
              WHEN l.departure_date - (now() AT TIME ZONE 'America/Sao_Paulo')::date <= 90 THEN '61-90'
              ELSE '91+' END,
         w.best_window_days_min, w.best_window_days_max,
         (l.min_price < t.typical_low), p.n_observations
  FROM latest l
  JOIN as_of a USING (watch_id, departure_date)
  JOIN pctile p USING (watch_id, departure_date)
  LEFT JOIN typical t USING (watch_id, departure_date)
  LEFT JOIN prev pv USING (watch_id, departure_date)
  LEFT JOIN window_ w USING (watch_id)
  ON CONFLICT (watch_id, departure_date, as_of) DO NOTHING
  RETURNING *
)
SELECT ins.signal_id, ins.watch_id, l.cheapest_origin || '-' || w.destination AS route,
       w.destination, array_to_string(w.origins, ',') AS origins, l.cheapest_origin, l.cheapest_airline,
       ins.departure_date::text AS departure_date, ins.return_date, ins.as_of,
       ins.current_min_price::float8 AS current_min_price, ins.base_currency,
       ins.typical_low::float8 AS typical_low, ins.typical_high::float8 AS typical_high,
       ins.pctile_vs_history::float8 AS pctile_vs_history, ins.z_vs_typical::float8 AS z_vs_typical,
       ins.drop_pct_24h::float8 AS drop_pct_24h, ins.drop_pct_7d::float8 AS drop_pct_7d,
       ins.days_to_departure, ins.dtd_bucket, ins.best_window_days_min, ins.best_window_days_max,
       ins.below_typical, ins.n_observations
FROM ins JOIN core.watchlist w USING (watch_id)
JOIN latest l ON l.watch_id = ins.watch_id AND l.departure_date = ins.departure_date
ORDER BY ins.watch_id, ins.departure_date;
