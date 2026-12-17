# Validation

FareWatch ships a validation layer: Claude Code skills in `.claude/skills/` that check the running
system, and pytest suites that reuse the same checks. Every check prints one line,
`PASS`, `FAIL` or `SKIP`, with the command it ran and the key output as evidence. A skill
exits 1 on any FAIL. A SKIP always says why. Secrets come from `.env` and are masked in all output.

## Quick start

```bash
make up && make seed      # start the stack with fixtures
make validate             # every skill except smoke-live-apis; writes validation/results.json and summary.md
make test-integration     # the same checks under pytest; leaves the DB and topics as found
make test                 # unit and schema tests, no stack needed
```

Run one skill alone by name, from Claude Code (`/validate-db`) or the shell:
`python3 .claude/skills/validate-db/check.py [--json out.json]`.

## The skills

| skill | checks | typical run |
|---|---|---|
| `validate-infra` | Docker is up; each compose service is running and healthy, one-shots (`migrate`, `topics`) exited 0; published ports answer; n8n `/healthz`, Redpanda Console and dashboard return 200 | seconds |
| `validate-db` | app and reader logins; applied migrations match the files (md5); expected tables, hypertables and functions exist; reader grants; seed rows; `raw` rejects UPDATE/DELETE; reader cannot write; `ops.reserve_quota` refuses over budget; `insert_insight_dedup` dedupes. Writes run in rolled-back transactions | seconds |
| `validate-kafka` | the 4 topics exist with 3 partitions and planned retention; produce/consume round trip on a throwaway `fw.validation.*` topic, deleted afterwards | seconds |
| `validate-n8n` | every workflow JSON parses; node types exist in this n8n; each workflow imports into a scratch DB; expected workflows are active; error workflow wired; credentials exist by name | ~1 min |
| `validate-pipeline` | end to end on a **disposable second stack** (compose project `farewatch-validation`, shifted ports): replays fixtures into Kafka, checks raw/core rows, the 4 expected DLQ cases, replay idempotency, Analyst run, dbt job, fare signals, insights (schema and evidence), `ops.pipeline_runs`, then the dashboard on that stack; removes it with its volumes. `--keep` leaves it up for debugging | ~5 min |
| `validate-dashboard` | in headless Chromium (Node Playwright): every page renders without exceptions, charts show data or an empty state, "data as of" is shown, insight cards match `core.insights` | ~1 min |
| `validate-all` | runs the six above in order (stops after an infra FAIL) and prints one summary table. `--only db,kafka`, `--json`, `--summary` | ~7 min |
| `smoke-live-apis` | opt-in, see below | - |

## Live APIs: `smoke-live-apis`

No other skill or test calls SerpApi, Travelpayouts, Duffel, AeroDataBox or an LLM. The
Collector runs dry and the Advisor uses its fixture stand-in, so `advisor.real_model` is SKIP
unless the provider's key is set.

`smoke-live-apis` makes one call per enabled source to prove the key works and the response
still has the shape we parse. By default it only prints the plan (source, endpoint, number of
calls, quota left this month) and calls nothing:

```bash
python3 .claude/skills/smoke-live-apis/check.py                 # plan only
python3 .claude/skills/smoke-live-apis/check.py --confirm       # spend the calls in the plan
make test-live CONFIRM=yes                                      # same, through pytest (tests/live)
```

Each quota-tracked call is reserved with `ops.reserve_quota` first and settled with
`ops.settle_quota`. SerpApi reuses a search from the last hour when there is one, which SerpApi
serves from cache unbilled. Duffel runs only with a `duffel_test_` token. AeroDataBox is SKIP
until the Collector has a client for it. The LLM has no quota row, so its call is not quota
guarded. CI never runs this skill.

## Reading a failure

Each FAIL line names the check, the command and the evidence:

```
FAIL  db.reader_cannot_write  $ INSERT INTO core.watchlist ... (as reader)
        -> expected SQLSTATE 42501, got success
```

- The prefix tells you the component: `infra.*` container or port, `db.*` schema or grants,
  `kafka.*` topics, `n8n.*` workflow files or the n8n instance, `pipeline.*` a stage of the data
  flow (later stages SKIP with "previous stage failed"), `dashboard.*` a page.
- A FAIL is a finding. Fix the component it names, not the check.
- `validation/summary.md` has the table; `validation/results.json` has every line for tooling.
- A pipeline FAIL leaves nothing behind. Re-run `validate-pipeline --keep` to inspect the
  disposable stack (`docker compose -p farewatch-validation ...`), then `down -v` it.
- `make test-integration` fails if the main stack's rows or topics changed during the run
  (history in `ops.pipeline_runs`, the live quota counters and the hourly jobs' own rows are excluded).

## CI

`.github/workflows/ci.yml` runs on every push and PR: it builds the stack with throwaway secrets and
blank API keys, runs `make validate` and `make test-integration`, puts the summary on the run
page, uploads `validation/` as an artifact, and dumps container logs on failure.
