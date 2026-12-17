-- Weekly digest row for the current ISO week (upsert, so re-runs just refresh it).
-- best_deal = the BUY with the lowest pctile_vs_history this week (deterministic, from the evidence).
WITH wk AS (SELECT date_trunc('week', now() AT TIME ZONE 'America/Sao_Paulo')::date AS week_start),
week_insights AS (
  SELECT i.* FROM core.insights i, wk
  WHERE (i.generated_at AT TIME ZONE 'America/Sao_Paulo')::date >= wk.week_start
    AND (i.generated_at AT TIME ZONE 'America/Sao_Paulo')::date <  wk.week_start + 7
),
best AS (
  SELECT jsonb_build_object('insight_id', i.insight_id, 'watch_id', i.watch_id, 'route', i.payload->>'route',
                            'departure_date', i.departure_date, 'evidence', i.evidence) AS best_deal
  FROM week_insights i WHERE i.recommendation = 'BUY'
  ORDER BY (i.evidence->>'pctile_vs_history')::numeric NULLS LAST, (i.evidence->>'current_min_price')::numeric
  LIMIT 1
)
INSERT INTO core.insight_digest (week_start, generated_at, n_insights, n_buy, n_wait, n_watch, best_deal, insight_ids)
SELECT wk.week_start, now(), count(i.insight_id),
       count(*) FILTER (WHERE i.recommendation = 'BUY'), count(*) FILTER (WHERE i.recommendation = 'WAIT'),
       count(*) FILTER (WHERE i.recommendation = 'WATCH'), (SELECT best_deal FROM best),
       coalesce(array_agg(i.insight_id) FILTER (WHERE i.insight_id IS NOT NULL), '{}')
FROM wk LEFT JOIN week_insights i ON true
GROUP BY wk.week_start
ON CONFLICT (week_start) DO UPDATE SET generated_at = EXCLUDED.generated_at, n_insights = EXCLUDED.n_insights,
  n_buy = EXCLUDED.n_buy, n_wait = EXCLUDED.n_wait, n_watch = EXCLUDED.n_watch,
  best_deal = EXCLUDED.best_deal, insight_ids = EXCLUDED.insight_ids
RETURNING week_start, n_insights, n_buy, n_wait, n_watch;
