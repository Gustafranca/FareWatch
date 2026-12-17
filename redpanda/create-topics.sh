#!/bin/sh
# Idempotent: creates each topic only if it is missing.
set -eu
BROKERS="${REDPANDA_BROKERS:-redpanda:9092}"
create() {
  name=$1; shift
  if rpk topic describe "$name" -X brokers="$BROKERS" >/dev/null 2>&1; then
    echo "exists  $name"
  else
    rpk topic create "$name" -X brokers="$BROKERS" -p 3 -r 1 "$@" >/dev/null && echo "created $name"
  fi
}
create fares.raw          -c retention.ms=2592000000   # 30 days; Postgres keeps full history
create fares.normalized   -c retention.ms=2592000000
create fares.dlq          -c retention.ms=7776000000   # 90 days
create insights.generated -c retention.ms=7776000000
rpk topic list -X brokers="$BROKERS"
