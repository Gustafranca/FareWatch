#!/bin/sh
# Loads ANAC's "Base 10 anos" CSV (latin-1, ';', 38 columns) into core.anac_traffic_monthly.
# Full refresh in one transaction: a bad file leaves the previous data in place.
set -eu
FILE="${1:?usage: scripts/load_anac.sh data/Base_10_anos.csv}"
cd "$(dirname "$0")/.."
COLS=$(head -1 "$FILE" | tr -cd ';' | wc -c)
[ "$COLS" -eq 37 ] || { echo "expected 38 columns, found $((COLS + 1))" >&2; exit 1; }
# every column arrives as text c1..c38, then is typed on insert
TEXT_COLS=$(seq -f 'c%g text' -s ', ' 1 38)
INTS=$(for i in $(seq 20 36); do printf "NULLIF(c%s,'')::bigint, " "$i"; done)
docker compose exec -T timescaledb sh -c 'psql -v ON_ERROR_STOP=1 -q --single-transaction -U "$POSTGRES_USER" -d "$POSTGRES_DB" "$@"' sh \
  -c "CREATE TEMP TABLE stage ($TEXT_COLS)" \
  -c "\\copy stage FROM pstdin WITH (FORMAT csv, HEADER, DELIMITER ';', ENCODING 'LATIN1')" \
  -c "TRUNCATE core.anac_traffic_monthly" \
  -c "INSERT INTO core.anac_traffic_monthly
      SELECT c1, c2, c3, c4::smallint, c5::smallint, c6, c7, NULLIF(c8,''), NULLIF(c9,''), c10, c11,
             c12, c13, NULLIF(c14,''), NULLIF(c15,''), c16, c17, c18, c19,
             $INTS replace(NULLIF(c37,''), ',', '.')::numeric, NULLIF(c38,'')::bigint
      FROM stage" \
  -c "SELECT count(*) AS rows, min(make_date(year, month, 1)) AS first_month, max(make_date(year, month, 1)) AS last_month FROM core.anac_traffic_monthly" \
  < "$FILE"
