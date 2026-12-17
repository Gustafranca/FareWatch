-- $1 = job_id. done = finished (success or failed) or timed out after 15 minutes.
SELECT job_id, status, exit_code,
       status IN ('success', 'failed') OR requested_at < now() - interval '15 minutes' AS done,
       summary->'counts' AS counts
FROM ops.dbt_job WHERE job_id = $1::bigint;
