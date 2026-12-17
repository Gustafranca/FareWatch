---
name: validate-pipeline
description: Use to run FareWatch end to end on a disposable copy of the stack — replay fixtures, check rows, DLQ, idempotency, dbt job, signals, insights and pipeline_runs, then tear it down.
---

# validate-pipeline

Run from the repository root (the main stack must be up, its images built):

```bash
python3 .claude/skills/validate-pipeline/check.py         # --keep leaves the disposable stack running
```

How it works (`ephemeral.py`): it starts a second compose project, `farewatch-validation`. It uses the same compose file and images, with its own volumes and host ports (Postgres 25432, Kafka 29092, n8n 25678, dashboard 28501). It seeds that stack and imports the n8n credentials **with every API key blanked**. It activates the workflows `n8n/scripts/import.sh` activates, except the Collector, which is never activated or executed, and sets `COLLECTOR_DRY_RUN=true`. No third-party API can be called. At the end `docker compose -p farewatch-validation down -v` removes its containers, volumes and network. That is the fixture cleanup: nothing is written to the main stack, and `pipeline.main_stack_unchanged` proves it with before/after row and topic counts.

Stages, in order (a blocking FAIL skips the rest, and teardown always runs):

| Check | Asserts | Timeout |
|---|---|---|
| `pipeline.stack_up`, `.seed`, `.n8n_import` | disposable stack healthy, seeded (+ `tests/seed/fx_test.sql`), workflows imported | 15 min |
| `pipeline.replay`, `.normalizer_drained`, `.rows.*` | `scripts/replay_fixtures.py --produce` publishes into `fares.raw`; consumer lag reaches 0; rows in `raw.fare_event` and `core.fact_fare_quote` | 300 s |
| `pipeline.dlq.<fixture>` | each `tests/fixtures/malformed/*` lands in `fares.dlq` with the expected `stage`/`error_code` | 120 s |
| `pipeline.dlq.only_malformed`, `.original_key` | no good fixture in the DLQ; DLQ keeps the original Kafka key (PLAN §2), non-blocking | |
| `pipeline.replay_idempotent` | replaying again adds zero rows to raw and core fact tables | 300 s |
| `pipeline.analyst_run` | runs the Analyst once with `n8n execute` (it is hourly on a schedule). It queues dbt, computes signals and calls the Advisor and Publisher. `ADVISOR_MODE=fixture` unless the key for `LLM_PROVIDER` (`GEMINI_API_KEY` or `ANTHROPIC_API_KEY`) is set | 15 min |
| `pipeline.dbt_job` | the Analyst's `ops.dbt_job` reaches `success`. Without an Analyst the check enqueues a job itself | 300 s |
| `pipeline.fare_signal` | `core.fare_signal` has rows | 300 s |
| `pipeline.advisor.real_model` | PASS only when the real LLM ran. SKIP when the key for `LLM_PROVIDER` is unset (the fixture stand-in ran) | |
| `pipeline.insights`, `pipeline.insight.<id>.*` | insights exist; each validates against `schemas/advisor_output.schema.json` and every evidence number equals its `core.fare_signal` row | 600 s |
| `pipeline.runs.<agent>` | `ops.pipeline_runs` has runs per agent, none `failed`. The Normalizer's errors must equal the DLQ message count, because a DLQ'd message is a `partial` run | |
| `pipeline.dashboard.*` | validate-dashboard's checks against the disposable dashboard (port 28501), now that it has fares and insights. This proves the path from raw fare to insight card. Non-blocking | |

Components not built yet are SKIP "not built yet (Phase N)". A failing check is a finding: report it.
