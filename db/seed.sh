#!/bin/sh
# Loads db/seed/*.sql in order. Every seed file is idempotent (ON CONFLICT), so re-running is safe.
set -eu
export PGHOST="${POSTGRES_HOST:-timescaledb}" PGPORT="${POSTGRES_PORT:-5432}" \
       PGUSER="$POSTGRES_USER" PGPASSWORD="$POSTGRES_PASSWORD" PGDATABASE="$POSTGRES_DB"
for f in $(ls "$(dirname "$0")"/seed/*.sql | sort); do
  psql -v ON_ERROR_STOP=1 -q --single-transaction -f "$f"
  echo "seed   $(basename "$f")"
done
echo "seed done"
