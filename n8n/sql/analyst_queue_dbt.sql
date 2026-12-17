-- Queue a dbt build for the dbt container (at most one queued job; reuse it if one is waiting).
-- $1 = Analyst run_id
WITH ins AS (
  INSERT INTO ops.dbt_job (requested_by, command) VALUES ($1::uuid, 'build')
  ON CONFLICT DO NOTHING
  RETURNING job_id
)
SELECT coalesce((SELECT job_id FROM ins),
                (SELECT job_id FROM ops.dbt_job WHERE status = 'queued' ORDER BY requested_at LIMIT 1)) AS job_id;
