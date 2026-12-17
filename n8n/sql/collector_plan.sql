-- Collector planner: which API calls are due right now. Pure SELECT, no side effects.
-- $1 = BASE_CURRENCY, $2 = ENABLE_DUFFEL ('true'/'false')
-- Cadences (docs/PLAN.md section 5):
--   SerpApi google_flights, study panel: the fixed day in core.study_panel, once a day, at an hour that rotates
--     over 8h/12h/17h/21h (4 slots vs 7 weekdays: every weekday x hour pair comes up once every 28 days)
--   SerpApi google_flights_calendar: weekly per watch (discovery, single origin = calendar_origin); Google sometimes
--     answers with no prices, then retry the next day
--   SerpApi google_flights, tracking: per active candidate day; every 3 d (>60 d out), 2 d (21-60 d), daily (<21 d)
--   SerpApi total per day <= (month budget left) / (days left in month), and never above 8: the provider's month
--     starts on the signup day, not on the 1st, and 31 x 8 = 248 stays under its 250 in any 31 days.
--     Searches the panel still needs today are set aside before calendar and tracking get any.
--   Travelpayouts grouped_prices: every 2 days per origin x destination x month in window
--   Travelpayouts prices_for_dates: every 6 h per origin x destination, month of the best candidate
--   Duffel (flag): daily, best candidate, calendar_origin
WITH clock AS (
  SELECT now() AS ts, (now() AT TIME ZONE 'America/Sao_Paulo')::date AS today
),
w AS (
  SELECT w.*, greatest(w.window_start, (SELECT today FROM clock) + 1) AS eff_start,
         least(coalesce(w.window_end, (SELECT today FROM clock) + 330), (SELECT today FROM clock) + 330) AS eff_end
  FROM core.watchlist w WHERE w.active
),
serp_budget AS (
  SELECT p.monthly_limit - p.reserve - coalesce(b.used, 0) AS left_month,
         ((date_trunc('month', now()) + interval '1 month')::date - (SELECT today FROM clock)) AS days_left
  FROM ops.quota_plan p
  LEFT JOIN ops.quota_budget b ON b.source = p.source AND b.month = date_trunc('month', now())::date
  WHERE p.source = 'serpapi_google_flights'
),
serp_cap AS (
  SELECT greatest(0, least(8, ceil(left_month::numeric / greatest(days_left, 1))::int)
         - (SELECT count(*) FROM ops.quota_ledger
             WHERE source = 'serpapi_google_flights' AND reserved_at >= (SELECT today FROM clock)::timestamp AT TIME ZONE 'America/Sao_Paulo'
               AND outcome IN ('reserved', 'success'))::int) AS cap
  FROM serp_budget
),
-- Guard against repeating a call every hour when a previous one is still in flight or failed:
recent_reserve AS (
  SELECT source, watch_id, max(reserved_at) AS last_at FROM ops.quota_ledger
  WHERE reserved_at > now() - interval '2 hours' GROUP BY 1, 2
),
last_fetch AS (
  SELECT source, coalesce(params->>'engine', endpoint) AS kind, watch_id,
         coalesce(params->>'outbound_date', params->>'origin' || '|' || coalesce(params->>'departure_at', '')) AS k,
         max(fetched_at) AS last_at,
         max(fetched_at) FILTER (WHERE payload->'error' IS NULL) AS last_ok   -- NULL when every answer was empty
  FROM raw.fare_event WHERE http_status BETWEEN 200 AND 299 GROUP BY 1, 2, 3, 4
),
candidates AS (
  SELECT c.*, row_number() OVER (PARTITION BY c.watch_id ORDER BY c.discovered_price, c.departure_date) AS rnk
  FROM core.date_candidate c JOIN w ON w.watch_id = c.watch_id
  WHERE c.discovered_at > now() - interval '14 days' AND c.departure_date BETWEEN w.eff_start AND w.eff_end
),
panel AS (
  SELECT w.*, p.departure_date AS panel_date,
         (ARRAY[8, 12, 17, 21])[1 + ((SELECT today FROM clock) - DATE '2026-01-01' + w.watch_id) % 4] AS slot_hour
  FROM w JOIN core.study_panel p ON p.watch_id = w.watch_id AND p.departure_date > (SELECT today FROM clock)
  WHERE NOT EXISTS (SELECT 1 FROM last_fetch f WHERE f.source = 'serpapi_google_flights' AND f.kind = 'google_flights'
                      AND f.watch_id = w.watch_id AND f.k = p.departure_date::text
                      AND (f.last_at AT TIME ZONE 'America/Sao_Paulo')::date = (SELECT today FROM clock))
),
panel_calls AS (
  -- due from its slot hour on, so a machine that was off at that hour still searches later the same day
  SELECT 1 AS prio, p.watch_id, 'serpapi_google_flights'::text AS source, '/search'::text AS endpoint,
         jsonb_build_object('engine', 'google_flights', 'departure_id', array_to_string(p.origins, ','), 'arrival_id', p.destination,
           'type', '2', 'outbound_date', p.panel_date::text, 'currency', upper($1::text), 'hl', 'en', 'gl', 'br',
           'stops', coalesce((CASE p.max_stops WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN 3 END), 0)::text,
           'travel_class', (CASE p.cabin WHEN 'economy' THEN 1 WHEN 'premium_economy' THEN 2 WHEN 'business' THEN 3 ELSE 4 END)::text) AS params,
         row_number() OVER (ORDER BY p.slot_hour, p.watch_id) AS n
  FROM panel p
  WHERE extract(hour FROM now() AT TIME ZONE 'America/Sao_Paulo') >= p.slot_hour
    AND NOT EXISTS (SELECT 1 FROM ops.quota_ledger l WHERE l.source = 'serpapi_google_flights' AND l.watch_id = p.watch_id
                      AND l.reserved_at > now() - interval '50 minutes')
),
serp_calls AS (
  -- discovery
  SELECT 2 AS prio, w.priority, w.watch_id, 'serpapi_google_flights'::text AS source, '/search'::text AS endpoint,
         jsonb_build_object('engine', 'google_flights_calendar', 'departure_id', w.calendar_origin, 'arrival_id', w.destination,
           'type', CASE WHEN w.trip_length_days IS NULL THEN '2' ELSE '1' END,
           'date_range_start', w.eff_start::text, 'date_range_end', least(w.eff_end, w.eff_start + 119)::text,
           'currency', upper($1::text), 'hl', 'en', 'gl', 'br') AS params, 0 AS dtd
  FROM w
  WHERE NOT EXISTS (SELECT 1 FROM last_fetch f WHERE f.source = 'serpapi_google_flights' AND f.kind = 'google_flights_calendar'
                      AND f.watch_id = w.watch_id
                      AND (f.last_ok > now() - interval '7 days' OR f.last_at > now() - interval '20 hours'))
  UNION ALL
  -- tracking of the 2 cheapest candidate days, all origins in one search
  SELECT 3, w.priority, w.watch_id, 'serpapi_google_flights', '/search',
         jsonb_build_object('engine', 'google_flights', 'departure_id', array_to_string(w.origins, ','), 'arrival_id', w.destination,
           'type', '2', 'outbound_date', c.departure_date::text, 'currency', upper($1::text), 'hl', 'en', 'gl', 'br',
           'stops', coalesce((CASE w.max_stops WHEN 0 THEN 1 WHEN 1 THEN 2 WHEN 2 THEN 3 END), 0)::text,
           'travel_class', (CASE w.cabin WHEN 'economy' THEN 1 WHEN 'premium_economy' THEN 2 WHEN 'business' THEN 3 ELSE 4 END)::text),
         c.departure_date - (SELECT today FROM clock)
  FROM candidates c JOIN w ON w.watch_id = c.watch_id
  WHERE c.rnk <= 2
    AND NOT EXISTS (SELECT 1 FROM core.study_panel p WHERE p.watch_id = w.watch_id AND p.departure_date = c.departure_date)
    AND NOT EXISTS (SELECT 1 FROM last_fetch f WHERE f.source = 'serpapi_google_flights' AND f.kind = 'google_flights'
                      AND f.watch_id = w.watch_id AND f.k = c.departure_date::text
                      AND f.last_at > now() - (CASE WHEN c.departure_date - (SELECT today FROM clock) > 60 THEN interval '71 hours'
                                                    WHEN c.departure_date - (SELECT today FROM clock) > 20 THEN interval '47 hours'
                                                    ELSE interval '23 hours' END))
),
serp_ranked AS (
  SELECT s.*, row_number() OVER (ORDER BY s.prio, s.priority, s.dtd, s.watch_id) AS n
  FROM serp_calls s
  WHERE NOT EXISTS (SELECT 1 FROM recent_reserve r WHERE r.source = s.source AND r.watch_id = s.watch_id)
),
months AS (
  SELECT w.watch_id, to_char(m, 'YYYY-MM') AS month
  FROM w, generate_series(date_trunc('month', w.eff_start), date_trunc('month', w.eff_end), interval '1 month') m
),
tp_calls AS (
  SELECT 4 AS prio, w.priority, w.watch_id, 'travelpayouts'::text AS source, '/aviasales/v3/grouped_prices'::text AS endpoint,
         jsonb_build_object('origin', o, 'destination', w.destination, 'departure_at', m.month, 'group_by', 'departure_at',
           'currency', lower($1::text), 'market', 'br', 'direct', 'false') AS params, 0 AS dtd
  FROM w JOIN months m ON m.watch_id = w.watch_id, unnest(w.origins) o
  WHERE NOT EXISTS (SELECT 1 FROM last_fetch f WHERE f.source = 'travelpayouts' AND f.kind = '/aviasales/v3/grouped_prices'
                      AND f.watch_id = w.watch_id AND f.k = o || '|' || m.month AND f.last_at > now() - interval '47 hours')
  UNION ALL
  SELECT 5, w.priority, w.watch_id, 'travelpayouts', '/aviasales/v3/prices_for_dates',
         jsonb_build_object('origin', o, 'destination', w.destination, 'departure_at', to_char(c.departure_date, 'YYYY-MM'),
           'one_way', 'true', 'sorting', 'price', 'currency', lower($1::text), 'market', 'br', 'limit', 30),
         c.departure_date - (SELECT today FROM clock)
  FROM candidates c JOIN w ON w.watch_id = c.watch_id, unnest(w.origins) o
  WHERE c.rnk = 1
    AND NOT EXISTS (SELECT 1 FROM last_fetch f WHERE f.source = 'travelpayouts' AND f.kind = '/aviasales/v3/prices_for_dates'
                      AND f.watch_id = w.watch_id AND f.k = o || '|' || to_char(c.departure_date, 'YYYY-MM')
                      AND f.last_at > now() - interval '5 hours 50 minutes')
),
duffel_calls AS (
  SELECT 6 AS prio, w.priority, w.watch_id, 'duffel'::text AS source, '/air/offer_requests'::text AS endpoint,
         jsonb_build_object('origin', w.calendar_origin, 'destination', w.destination, 'departure_date', c.departure_date::text,
           'cabin_class', w.cabin, 'passengers', w.adults, 'max_connections', coalesce(w.max_stops, 2)) AS params,
         c.departure_date - (SELECT today FROM clock) AS dtd
  FROM candidates c JOIN w ON w.watch_id = c.watch_id
  WHERE $2::text = 'true' AND c.rnk = 1
    AND NOT EXISTS (SELECT 1 FROM last_fetch f WHERE f.source = 'duffel' AND f.watch_id = w.watch_id AND f.last_at > now() - interval '23 hours')
)
SELECT source, endpoint, watch_id, params, 1 AS units, prio
FROM panel_calls WHERE n <= (SELECT cap FROM serp_cap)
UNION ALL SELECT source, endpoint, watch_id, params, 1, prio FROM serp_ranked
  WHERE n <= (SELECT cap FROM serp_cap) - (SELECT count(*) FROM panel)
UNION ALL SELECT source, endpoint, watch_id, params, 1, prio FROM tp_calls
UNION ALL SELECT source, endpoint, watch_id, params, 1, prio FROM duffel_calls
ORDER BY prio, watch_id;
