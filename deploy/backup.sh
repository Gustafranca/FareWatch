#!/usr/bin/env bash
# Nightly backup of both databases (FareWatch data and n8n's own state) as compressed pg_dump files.
# Run from the repository folder: bash deploy/backup.sh   (or: make backup)
# Cron example (03:30 every night), added by docs/DEPLOY.md step 8:
#   30 3 * * * cd $HOME/FareWatch && bash deploy/backup.sh >> $HOME/farewatch-backup.log 2>&1
#
# Backups stay on the server in $BACKUP_DIR and are kept for $KEEP_DAYS days. Copy them somewhere
# else now and then (scp, or a storage bucket): a backup on the same disk does not survive losing the server.
set -euo pipefail

cd "$(dirname "$0")/.."
BACKUP_DIR="${BACKUP_DIR:-$HOME/farewatch-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
STAMP="$(date +%Y%m%d-%H%M%S)"
COMPOSE=(docker compose -f docker-compose.yml -f docker-compose.prod.yml)

mkdir -p "$BACKUP_DIR"
dump() {  # $1 = file prefix, $2 = database name as seen inside the container
  local out="$BACKUP_DIR/$1-$STAMP.dump"
  "${COMPOSE[@]}" exec -T timescaledb sh -c "pg_dump -U \"\$POSTGRES_USER\" -d \"$2\" -Fc" > "$out"
  echo "backup $(basename "$out") $(du -h "$out" | cut -f1)"
}
dump farewatch '$POSTGRES_DB'   # expanded inside the container
dump n8n n8n
find "$BACKUP_DIR" -name '*.dump' -mtime +"$KEEP_DAYS" -delete
