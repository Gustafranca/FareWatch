#!/bin/sh
# Applies db/migrations/V*.sql in order, once each, and records them in ops.schema_migrations.
# Each migration is itself idempotent, so a partial failure can simply be re-run.
set -eu
export PGHOST="${POSTGRES_HOST:-timescaledb}" PGPORT="${POSTGRES_PORT:-5432}" \
       PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" PGDATABASE="$POSTGRES_DB"
DIR="$(dirname "$0")/migrations"

psql -v ON_ERROR_STOP=1 -q <<'SQL'
CREATE SCHEMA IF NOT EXISTS ops;
CREATE TABLE IF NOT EXISTS ops.schema_migrations (
    version    text PRIMARY KEY,
    checksum   text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
SQL

for f in $(ls "$DIR"/V*.sql | sort); do
  v=$(basename "$f" .sql)
  sum=$(md5sum "$f" | cut -d' ' -f1)
  old=$(psql -tAq -c "SELECT checksum FROM ops.schema_migrations WHERE version = '$v'")
  if [ "$old" = "$sum" ]; then echo "skip   $v (already applied)"; continue; fi
  if [ -n "$old" ]; then echo "ERROR  $v changed after it was applied; add a new migration instead" >&2; exit 1; fi
  psql -v ON_ERROR_STOP=1 -q --single-transaction -f "$f" >/dev/null
  psql -v ON_ERROR_STOP=1 -q -c "INSERT INTO ops.schema_migrations (version, checksum) VALUES ('$v', '$sum')"
  echo "apply  $v"
done

# Read-only login for the dashboard (password from .env, never printed).
psql -v ON_ERROR_STOP=1 -q -v pw="$DASHBOARD_DB_PASSWORD" <<'SQL'
SELECT format('CREATE ROLE dashboard LOGIN PASSWORD %L IN ROLE farewatch_reader', :'pw')
 WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'dashboard')\gexec
SELECT format('ALTER ROLE dashboard PASSWORD %L', :'pw')\gexec
SQL
echo "migrations done"
