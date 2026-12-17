-- Quota guard, called before EVERY external call. ledger_id is NULL when over budget.
-- $1 source, $2 units, $3 watch_id, $4 run_id, $5 the planned call (echoed back)
SELECT ops.reserve_quota($1::text, $2::int, $3::int, $4::uuid) AS ledger_id, $5::jsonb AS call;
