---
name: validate-kafka
description: Use to check FareWatch's Redpanda topics — the 4 planned topics with 3 partitions and planned retention, plus a produce/consume round trip on a throwaway topic.
---

# validate-kafka

Run from the repository root after `make up`:

```bash
python3 .claude/skills/validate-kafka/check.py            # add --json out.json to save results
```

Connects to `127.0.0.1:19092` (override with `FW_KAFKA_BOOTSTRAP`).

Checks:

- `kafka.broker`: the broker answers metadata requests.
- `kafka.topic.<t>.partitions`: `fares.raw`, `fares.normalized`, `fares.dlq`, `insights.generated` each have 3 partitions.
- `kafka.topic.<t>.retention`: `retention.ms` is 30 days for `fares.raw`/`fares.normalized` and 90 days for `fares.dlq`/`insights.generated` (docs/PLAN.md §2 and `redpanda/create-topics.sh`).
- `kafka.roundtrip`: creates `fw.validation.<epoch_ms>`, produces one message, consumes it back and compares bytes.
- `kafka.roundtrip.cleanup`: the throwaway topic is deleted and no longer listed (runs even if the round trip failed).

It never writes to the 4 pipeline topics. A failing check is a finding: report it.
