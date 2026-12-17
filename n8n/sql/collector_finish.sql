-- Close the Collector run from the ledger. $1 run_id, $2 number of planned calls, $3 dry_run flag
UPDATE ops.pipeline_runs r SET
  finished_at = now(),
  rows_in     = $2::int,
  rows_out    = l.success,
  errors      = l.error,
  quota_used  = l.used,
  status      = CASE WHEN l.error > 0 AND l.success = 0 THEN 'failed' WHEN l.error > 0 THEN 'partial'
                     WHEN $2::int = 0 THEN 'skipped' ELSE 'success' END,
  details     = jsonb_build_object('planned', $2::int, 'reserved', l.total, 'refused_over_budget', $2::int - l.total,
                                   'refunded', l.refunded, 'dry_run', $3::text = 'true', 'by_source', l.by_source)
FROM (
  SELECT count(*) FILTER (WHERE outcome = 'success')::int AS success,
         count(*) FILTER (WHERE outcome = 'error')::int AS error,
         count(*) FILTER (WHERE outcome IN ('refunded', 'cached'))::int AS refunded,
         count(*)::int AS total,
         coalesce(sum(units) FILTER (WHERE outcome IN ('success', 'reserved')), 0)::int AS used,
         coalesce((SELECT jsonb_object_agg(source, n) FROM (SELECT source, count(*) n FROM ops.quota_ledger WHERE run_id = $1::uuid GROUP BY 1) s), '{}') AS by_source
  FROM ops.quota_ledger WHERE run_id = $1::uuid
) l
WHERE r.run_id = $1::uuid
RETURNING r.run_id, r.status, r.rows_in, r.rows_out, r.errors, r.quota_used, r.details;
