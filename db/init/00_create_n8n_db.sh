#!/bin/sh
# Runs once, on first start of an empty data volume (TimescaleDB entrypoint).
# n8n keeps its own state in a separate database on the same server.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
SELECT 'CREATE DATABASE n8n' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'n8n')\gexec
SQL
