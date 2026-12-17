---
name: validate-db
description: Use to check the FareWatch Postgres/TimescaleDB contract — logins, applied migrations, tables, hypertables, functions, reader grants, append-only raw, quota guard and insight dedupe.
---

# validate-db

Run from the repository root after `make up && make seed`:

```bash
python3 .claude/skills/validate-db/check.py               # add --json out.json to save results
```

Expected objects are parsed from `db/migrations/V*.sql` (the source of truth), so new migrations are picked up automatically.

Checks:

- `db.connect_app` / `db.connect_reader`: log in as `POSTGRES_USER` and as the `dashboard` login, which must be a member of `farewatch_reader`.
- `db.migration.<V>`: every migration file is recorded in `ops.schema_migrations` with the file's md5.
- `db.tables`, `db.hypertables`, `db.functions`: every `CREATE TABLE`, `create_hypertable` and `CREATE FUNCTION` in the migrations exists.
- `db.reader_grants`: `farewatch_reader` has SELECT on every `core`/`ops` table and no write privilege.
- `db.seed.<table>`: every table the seed files insert into has rows.
- `db.raw_append_only.{update,delete}`: both are rejected with "append-only".
- `db.reader_cannot_write.*`: INSERT, UPDATE, DELETE and CREATE as the reader fail with 42501.
- `db.quota.*`: `ops.reserve_quota()` grants within the limit, refuses past it (synthetic source and the real SerpApi row pushed to its limit), `ops.settle_quota(…,'cached')` refunds once.
- `db.insight_dedup.*`: `core.insert_insight_dedup()` stores the first insight and returns NULL for the same key within 24h.

Safety: every mutating check runs in a transaction that is **rolled back**. Nothing is committed (identity sequences still advance, which Postgres does not roll back).
Credentials come from `.env` and are masked in output. A failing check is a finding: report it, do not change migrations to make it pass.
