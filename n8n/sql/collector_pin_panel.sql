-- Pin the purchase-timing study day: the cheapest calendar day of each watch that has no upcoming one.
-- Once pinned a day never changes until it has passed. Always returns exactly one row.
WITH today AS (SELECT (now() AT TIME ZONE 'America/Sao_Paulo')::date AS d),
ins AS (
  INSERT INTO core.study_panel (watch_id, departure_date, pinned_price)
  SELECT DISTINCT ON (c.watch_id) c.watch_id, c.departure_date, c.discovered_price
  FROM core.date_candidate c
  JOIN core.watchlist w ON w.watch_id = c.watch_id AND w.active
  CROSS JOIN today
  WHERE c.discovered_by = 'serpapi_calendar' AND c.discovered_at > now() - interval '14 days'
    AND c.departure_date > today.d
    AND NOT EXISTS (SELECT 1 FROM core.study_panel p WHERE p.watch_id = c.watch_id AND p.departure_date > today.d)
  ORDER BY c.watch_id, c.discovered_price, c.departure_date
  ON CONFLICT DO NOTHING
  RETURNING watch_id
)
SELECT count(*)::int AS pinned FROM ins;
