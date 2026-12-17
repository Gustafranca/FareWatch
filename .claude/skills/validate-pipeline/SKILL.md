---
name: validate-pipeline
description: Use to run FareWatch end to end on a disposable copy of the stack — replay fixtures, check rows, DLQ, idempotency, dbt job, signals, insights and pipeline_runs, then tear it down.
---

# validate-pipeline

Run from the repository root (the main stack must be up, its images built):

```bash
python3 .claude/skills/validate-pipeline/check.py         # --keep leaves the disposable stack running
```

How it works (`ephemeral.py`): it starts a second compose project, `farewatch-validation`. It uses the same compose file and images, with its own volumes and host ports (Postgres 25432, Kafka 29092, n8n 25678). It seeds that stack and imports the n8n credentials **with every API key blanked**. It activates only the Normalizer (and the insight workflows once they exist), never the Collector, and sets `COLLECTOR_DRY_RUN=true`. No third-party API can be called. At the end `docker compose -p farewatch-validation down -v` removes its containers, volumes and network. That is the fixture cleanup: nothing is written to the main stack, and `pipeline.main_stack_unchanged` proves it with before/after row and topic counts.

Stages, in order (a blocking FAIL skips the rest, and teardown always runs):

| Check | Asserts | Timeout |
|---|---|---|
| `pipeline.stack_up`, `.seed`, `.n8n_import` | disposable stack healthy, seeded (+ `tests/seed/fx_test.sql`), workflows imported | 15 min |
| `pipeline.replay`, `.normalizer_drained`, `.rows.*` | `scripts/replay_fixtures.py --produce` publishes into `fares.raw`; consumer lag reaches 0; rows in `raw.fare_event` and `core.fact_fare_quote` | 300 s |
| `pipeline.dlq.<fixture>` | each `tests/fixtures/malformed/*` lands in `fares.dlq` with the expected `stage`/`error_code` | 120 s |
| `pipeline.dlq.only_malformed`, `.original_key` | no good fixture in the DLQ; DLQ keeps the original Kafka key (PLAN §2), non-blocking | |
| `pipeline.replay_idempotent` | replaying again adds zero rows to raw and core fact tables | 300 s |
| `pipeline.dbt_job` | a `ops.dbt_job` reaches `success`. Until the Analyst exists (Phase 4) the check enqueues the job itself | 300 s |
| `pipeline.fare_signal` | `core.fare_signal` has rows | 300 s |
| `pipeline.insight.<id>.*` | each insight validates against `schemas/advisor_output.schema.json` and every evidence number equals its signal row. SKIP if `ANTHROPIC_API_KEY` is unset | 600 s |
| `pipeline.runs.<agent>` | `ops.pipeline_runs` has runs per agent, none `failed`. The Normalizer's errors must equal the DLQ message count, because a DLQ'd message is a `partial` run | |

Components not built yet are SKIP "not built yet (Phase N)". A failing check is a finding: report it.
