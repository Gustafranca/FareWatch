#!/bin/sh
# Imports FareWatch credentials (rendered from .env, never written to the repo) and workflows
# into n8n, then publishes (activates) the triggered workflows. Idempotent: same ids each time.
set -eu
DIR=/home/node/farewatch
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
node "$DIR/scripts/render_credentials.js" > "$TMP/credentials.json"
n8n import:credentials --input="$TMP/credentials.json"
n8n import:workflow --separate --input="$DIR/workflows"
for id in FwNormalizer0001 FwCollector00001; do
  n8n publish:workflow --id="$id"
done
echo "n8n import done"
