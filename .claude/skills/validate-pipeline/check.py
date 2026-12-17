#!/usr/bin/env python3
"""validate-pipeline: end-to-end run on a DISPOSABLE copy of the stack (see ephemeral.py).

Stages, in order, each with its own timeout:
  stack up -> seed + n8n import -> replay fixtures into fares.raw -> rows in raw.fare_event and
  core.fact_fare_quote -> malformed fixtures in fares.dlq with the right stage/error_code ->
  replay again creates zero new rows -> a dbt_job reaches success -> core.fare_signal rows ->
  insights valid against advisor_output.schema.json with evidence equal to the signal rows ->
  ops.pipeline_runs per agent -> teardown (containers + volumes of the disposable project only).

The main stack is never written to; a before/after row and topic count of it is part of the run.
No third-party API is called. The Advisor uses the real model only if the key for LLM_PROVIDER is set (else its fixture stand-in, and the real-model check is SKIP).
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
import time
import uuid

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts" / "validation"))
sys.path.insert(0, str(HERE))
from fwcheck import (FAIL, NOT_BUILT, PASS, REPO, SKIP, Suite, check, is_set, named,  # noqa: E402
                     pg_connect, restore_target, run_check, set_target, wait_until)
import ephemeral  # noqa: E402
import state  # noqa: E402

T_ROWS = 300      # seconds for the Normalizer to drain all fixtures
T_DLQ = 120
T_DBT = 300
T_SIGNALS = 300
T_INSIGHTS = 600

# Expected DLQ outcome per malformed fixture (tests/fixtures/malformed/, named for the defect it carries).
EXPECTED_DLQ = {
    "01_not_json": ("json_parse", "NOT_JSON"),
    "02_bad_envelope": ("schema_validation", "SCHEMA_INVALID"),
    "03_serpapi_bad_price": ("payload_shape", "PRICE_NOT_NUMBER"),
    "04_duffel_unknown_currency": ("currency", "FX_RATE_MISSING"),
}
NORMALIZER_GROUP = "farewatch-normalizer"
FACT_TABLES = ["raw.fare_event", "core.fact_fare_quote", "core.fact_price_insight",
               "core.fact_price_history_point", "core.date_candidate"]
EVIDENCE_TOL = 1e-6

CTX: dict = {}  # shared between stages of one run


def nonblocking(r):
    r.blocking = False
    return r


def built() -> list[str]:
    d = REPO / "n8n" / "workflows"
    return sorted(p.name[:2] for p in d.glob("*.json")) if d.is_dir() else []


def q(sql, *args):
    with pg_connect("app", autocommit=True) as c, c.cursor() as cur:
        cur.execute(sql, args or None)
        return cur.fetchall() if cur.description else []


def counts() -> dict[str, int]:
    return {t: q(f"SELECT count(*) FROM {t}")[0][0] for t in FACT_TABLES}


def malformed_keys() -> dict[str, str]:
    """Kafka key each malformed fixture is published with, computed by scripts/replay_fixtures.py itself.
    The DLQ keeps the original key (docs/PLAN.md section 2)."""
    mod = replay_mod()
    shift = replay_shift(mod)
    return {p.stem: mod.build_event(p, shift)[0] if shift else mod.build_event(p)[0]
            for p in sorted((REPO / "tests" / "fixtures" / "malformed").iterdir()) if p.stem in EXPECTED_DLQ}


def malformed_bodies() -> dict[str, object]:
    """What each malformed fixture looks like once published: parsed JSON if it parses, else the text."""
    mod = replay_mod()
    shift = replay_shift(mod)
    out = {}
    for path in sorted((REPO / "tests" / "fixtures" / "malformed").iterdir()):
        if path.stem in EXPECTED_DLQ:
            text = (mod.build_event(path, shift) if shift else mod.build_event(path))[1]
            try:
                out[path.stem] = json.loads(text)
            except ValueError:
                out[path.stem] = text
    return out


def kafka_admin():
    from confluent_kafka.admin import AdminClient
    return AdminClient({"broker.address.family": "v4", "bootstrap.servers": f"127.0.0.1:{ephemeral.KAFKA_PORT}"})


def high_watermarks(topic: str) -> dict[int, int]:
    from confluent_kafka import Consumer, TopicPartition
    md = kafka_admin().list_topics(topic, timeout=10)
    c = Consumer({"broker.address.family": "v4", "bootstrap.servers": f"127.0.0.1:{ephemeral.KAFKA_PORT}", "group.id": f"fwv-{uuid.uuid4().hex[:6]}"})
    try:
        return {p: c.get_watermark_offsets(TopicPartition(topic, p), timeout=10)[1] for p in md.topics[topic].partitions}
    finally:
        c.close()


def normalizer_lag() -> int | None:
    """Messages on fares.raw not yet committed by the Normalizer's consumer group (None = no commits yet).
    Read with `rpk group describe` inside the disposable redpanda container."""
    p = CTX["stack"].compose("exec", "-T", "redpanda", "rpk", "group", "describe", NORMALIZER_GROUP, timeout=30)
    rows = [ln.split() for ln in p.stdout.splitlines() if ln.startswith("fares.raw")]
    if p.returncode != 0 or not rows or any(not r[2].isdigit() for r in rows):
        return None
    return sum(int(r[4]) - int(r[2]) for r in rows)


def consume_all(topic: str) -> list[tuple[str, dict | str]]:
    from confluent_kafka import Consumer, TopicPartition
    hw = high_watermarks(topic)
    c = Consumer({"broker.address.family": "v4", "bootstrap.servers": f"127.0.0.1:{ephemeral.KAFKA_PORT}", "group.id": f"fwv-{uuid.uuid4().hex[:6]}",
                  "enable.auto.commit": False})
    out = []
    try:
        c.assign([TopicPartition(topic, p, 0) for p in hw])
        need, deadline = sum(hw.values()), time.monotonic() + 30
        while len(out) < need and time.monotonic() < deadline:
            m = c.poll(1.0)
            if m is None or m.error():
                continue
            try:
                v = json.loads(m.value())
            except ValueError:
                v = m.value().decode("utf-8", "replace")
            out.append(((m.key() or b"").decode(), v))
    finally:
        c.close()
    return out


def replay_mod():
    import importlib.util
    spec = importlib.util.spec_from_file_location("replay_fixtures", REPO / "scripts" / "replay_fixtures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def replay_args() -> list[str]:
    """Same flags as `make replay`: --rebase (if the script supports it) moves fixture time to today,
    so the Analyst's freshness windows see the data. Same day = same hashes, so still idempotent."""
    return ["--produce"] + (["--rebase"] if "--rebase" in (REPO / "scripts" / "replay_fixtures.py").read_text() else [])


def replay_shift(mod) -> int:
    return mod.rebase_days(mod.fixture_files(None)) if "--rebase" in replay_args() else 0


def replay(label: str):
    p = subprocess.run([sys.executable, str(REPO / "scripts" / "replay_fixtures.py"), *replay_args()],
                       cwd=REPO, env=CTX["stack"].env, capture_output=True, text=True, timeout=300)
    return p


def wait_drained(timeout: float, after_hw: int | None = None) -> bool:
    def ok():
        lag = normalizer_lag()
        return lag == 0
    return bool(wait_until(ok, timeout, 3))


# ---------------------------------------------------------------- stages
@named("pipeline.preconditions")
def preconditions():
    out = []
    if not (REPO / "scripts" / "replay_fixtures.py").exists():
        CTX["blocked"] = NOT_BUILT.format(2)
        return SKIP("pipeline.preconditions", CTX["blocked"], "ls scripts/replay_fixtures.py")
    if "02" not in built():
        CTX["blocked"] = NOT_BUILT.format(2) + ": Normalizer workflow"
        return SKIP("pipeline.preconditions", CTX["blocked"], "ls n8n/workflows/02_*.json")
    CTX["main_before"] = state.snapshot()
    out.append(PASS("pipeline.preconditions", "ls scripts/replay_fixtures.py n8n/workflows/",
                    f"replay script present, workflows built: {built()}; main stack snapshot taken"))
    return out


def _blocked(name):
    return SKIP(name, CTX["blocked"]) if CTX.get("blocked") else None


@named("pipeline.stack_up")
def stack_up():
    if (b := _blocked("pipeline.stack_up")):
        return b
    st = CTX["stack"] = ephemeral.Stack()
    st.down()  # leftovers from an aborted run
    p = st.up()
    if p.returncode != 0:
        return FAIL("pipeline.stack_up", f"docker compose -p {ephemeral.PROJECT} up -d --wait {' '.join(ephemeral.SERVICES)}", st.last(p))
    out = [PASS("pipeline.stack_up", f"docker compose -p {ephemeral.PROJECT} up -d --wait …",
                f"disposable stack healthy (pg :{ephemeral.PG_PORT}, kafka :{ephemeral.KAFKA_PORT})")]
    CTX["prev_target"] = set_target(ephemeral.PG_PORT, f"127.0.0.1:{ephemeral.KAFKA_PORT}")
    p = st.seed()
    out.append(check("pipeline.seed", p.returncode == 0, "make seed (disposable) + tests/seed/fx_test.sql", st.last(p)))
    if p.returncode != 0:
        return out
    p = st.import_n8n(built())
    out.append(check("pipeline.n8n_import", p.returncode == 0,
                     "n8n import:credentials (API keys blanked) + import:workflow + publish " + ",".join(ephemeral.activation_ids()),
                     st.last(p) + (f" (after {len(st.import_errors)} failed attempt(s): {st.import_errors})" if getattr(st, "import_errors", None) else "")))
    return out


@named("pipeline.replay_rows")
def replay_rows():
    if (b := _blocked("pipeline.replay_rows")):
        return b
    p = replay("first")
    if p.returncode != 0:
        return FAIL("pipeline.replay", "python3 scripts/replay_fixtures.py " + " ".join(replay_args()), (p.stderr or p.stdout).strip()[-200:])
    CTX["published"] = p.stdout.strip()
    out = [PASS("pipeline.replay", "python3 scripts/replay_fixtures.py " + " ".join(replay_args()), CTX["published"])]
    t0 = time.monotonic()
    drained = wait_drained(T_ROWS)
    c = counts()
    CTX["counts_1"] = c
    out.append(check("pipeline.normalizer_drained", drained, f"consumer group {NORMALIZER_GROUP} lag on fares.raw",
                     f"lag={normalizer_lag()} after {time.monotonic() - t0:.0f}s (timeout {T_ROWS}s)"))
    out.append(check("pipeline.rows.raw.fare_event", c["raw.fare_event"] > 0, "select count(*) from raw.fare_event", f"{c['raw.fare_event']} rows"))
    out.append(check("pipeline.rows.core.fact_fare_quote", c["core.fact_fare_quote"] > 0,
                     "select count(*) from core.fact_fare_quote", f"{c['core.fact_fare_quote']} rows"))
    return out


@named("pipeline.dlq")
def dlq():
    if (b := _blocked("pipeline.dlq")):
        return b

    def fetch():
        msgs = consume_all("fares.dlq")
        return msgs if len(msgs) >= len(EXPECTED_DLQ) else None
    msgs = wait_until(fetch, T_DLQ, 3) or consume_all("fares.dlq")
    keys, bodies = malformed_keys(), malformed_bodies()
    out, matched_ids, key_issues = [], set(), []
    for fx, (stage, code) in EXPECTED_DLQ.items():
        n = f"pipeline.dlq.{fx}"
        # Match on the original message the DLQ carries (works whatever key the Normalizer used).
        hits = [(k, v) for k, v in msgs if isinstance(v, dict) and v.get("original_message") == bodies[fx]]
        if not hits:
            out.append(FAIL(n, "consume fares.dlq", f"no DLQ message carries this fixture ({len(msgs)} DLQ messages total)"))
            continue
        k, v = hits[0]
        matched_ids.add(v.get("dlq_id"))
        if k != keys[fx]:
            key_issues.append(f"{fx}: key={k[:36]!r} want {keys[fx][:36]!r}")
        got = (v.get("stage"), v.get("error_code"))
        out.append(check(n, got == (stage, code), "consume fares.dlq (match on original_message)",
                         f"stage={got[0]} error_code={got[1]} (want {stage}/{code})"))
    CTX["dlq_1"] = len(msgs)
    unexpected = sum(1 for _, v in msgs if not (isinstance(v, dict) and v.get("dlq_id") in matched_ids))
    out.append(check("pipeline.dlq.only_malformed", unexpected == 0, "consume fares.dlq",
                     f"{len(msgs)} DLQ messages, {unexpected} not from a malformed fixture"))
    # docs/PLAN.md section 2: "fares.dlq = original key".
    out.append(nonblocking(check("pipeline.dlq.original_key", not key_issues, "compare DLQ message key with the key replay used",
                     "all DLQ messages keep the original key" if not key_issues else "; ".join(key_issues))))
    return out


@named("pipeline.replay_idempotent")
def replay_idempotent():
    if (b := _blocked("pipeline.replay_idempotent")):
        return b
    before = CTX.get("counts_1") or counts()
    p = replay("second")
    if p.returncode != 0:
        return FAIL("pipeline.replay_idempotent", "replay_fixtures.py --produce (2nd)", (p.stderr or p.stdout).strip()[-200:])
    time.sleep(5)
    drained = wait_drained(T_ROWS)
    after = counts()
    diff = {t: after[t] - before[t] for t in FACT_TABLES if after[t] != before[t]}
    return check("pipeline.replay_idempotent", drained and not diff, "replay_fixtures.py --produce (2nd) then count rows",
                 f"drained={drained}; new rows: {diff or 'none'} (raw={after['raw.fare_event']}, quotes={after['core.fact_fare_quote']})")


@named("pipeline.analyst_run")
def analyst_run():
    if (b := _blocked("pipeline.analyst_run")):
        return b
    if "03" not in built():
        return SKIP("pipeline.analyst_run", NOT_BUILT.format(4) + ": Analyst workflow")
    # The Analyst is hourly on a schedule; run it once now (it queues dbt, computes signals, calls
    # the Advisor and Publisher sub-workflows). ADVISOR_MODE is fixture unless the key for LLM_PROVIDER is set.
    t0 = time.monotonic()
    p = CTX["stack"].run_workflow(ephemeral.ANALYST_ID, timeout=T_DBT + T_INSIGHTS)
    return check("pipeline.analyst_run", p.returncode == 0,
                 f"n8n execute --id={ephemeral.ANALYST_ID} (ADVISOR_MODE={ephemeral.advisor_mode()})",
                 f"{CTX['stack'].last(p)[:160]} ({time.monotonic() - t0:.0f}s)")


@named("pipeline.dbt_job")
def dbt_job():
    if (b := _blocked("pipeline.dbt_job")):
        return b
    if "03" in built():
        # The Analyst enqueued the job itself.
        sql = "SELECT job_id, status, exit_code FROM ops.dbt_job WHERE requested_by IS NOT NULL ORDER BY requested_at DESC LIMIT 1"
        who = "Analyst"
    else:
        # Analyst not built yet: enqueue the job the Analyst would, to prove the dbt runner end to end.
        q("INSERT INTO ops.dbt_job (command) VALUES ('build')")
        sql = "SELECT job_id, status, exit_code FROM ops.dbt_job ORDER BY requested_at DESC LIMIT 1"
        who = "validation (Analyst not built yet, Phase 4)"
    row = wait_until(lambda: (r := q(sql)) and r[0][1] in ("success", "failed") and r[0], T_DBT, 3) or (q(sql) or [None])[0]
    if not row:
        return FAIL("pipeline.dbt_job", sql, "no dbt_job row")
    summary = q("SELECT summary->'counts' FROM ops.dbt_job WHERE job_id = %s", row[0])[0][0]
    models = list((REPO / "dbt" / "models").rglob("*.sql"))
    extra = [] if models else [SKIP("pipeline.dbt_models", NOT_BUILT.format(3) + ": dbt/models has no .sql, so dbt build ran 0 nodes",
                                    "find dbt/models -name '*.sql'")]
    return extra + [check("pipeline.dbt_job", row[1] == "success", f"{sql}  [enqueued by {who}]",
                 f"job {row[0]} status={row[1]} exit={row[2]} counts={summary}")]


@named("pipeline.fare_signal")
def fare_signal():
    if (b := _blocked("pipeline.fare_signal")):
        return b
    if "03" not in built():
        return SKIP("pipeline.fare_signal", NOT_BUILT.format(4) + ": Analyst workflow")
    n = wait_until(lambda: q("SELECT count(*) FROM core.fare_signal")[0][0], T_SIGNALS, 5) or 0
    return check("pipeline.fare_signal", n > 0, "select count(*) from core.fare_signal", f"{n} rows")


@named("pipeline.insights")
def insights():
    if (b := _blocked("pipeline.insights")):
        return b
    if not {"04", "05"} <= set(built()):
        return SKIP("pipeline.insights", NOT_BUILT.format(4) + ": Advisor/Publisher workflows")
    mode = ephemeral.advisor_mode()
    prov, key = ephemeral.llm_provider(), ephemeral.llm_key()
    model_line = (PASS("pipeline.advisor.real_model", f"ADVISOR_MODE=live LLM_PROVIDER={prov}", f"real {prov} model from LLM_MODEL")
                  if mode == "live" else
                  SKIP("pipeline.advisor.real_model", f"{key} not set (LLM_PROVIDER={prov}): the Advisor ran its fixture stand-in "
                       "(ADVISOR_MODE=fixture), so the real model was not exercised"))
    import jsonschema
    schema = json.loads((REPO / "schemas" / "advisor_output.schema.json").read_text())
    v = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    rows = wait_until(lambda: q("SELECT insight_id, payload, evidence, input_signal_ids FROM core.insights"), T_INSIGHTS, 10) or []
    if not rows:
        return [model_line, FAIL("pipeline.insights", "select * from core.insights", f"no insight after {T_INSIGHTS}s")]
    out = [model_line]
    recs = sorted({p.get("recommendation") for _, p, _, _ in rows if isinstance(p, dict)})
    out.append(PASS("pipeline.insights", "select count(*), recommendation from core.insights",
                    f"{len(rows)} insights ({mode} advisor), recommendations: {recs}"))
    for iid, payload, evidence, sig_ids in rows:
        errs = [e.message for e in v.iter_errors(payload)]
        out.append(check(f"pipeline.insight.{str(iid)[:8]}.schema", not errs, "jsonschema advisor_output.schema.json",
                         "valid" if not errs else errs[0][:150]))
        sig = q("SELECT row_to_json(s) FROM core.fare_signal s WHERE signal_id = ANY(%s)", list(sig_ids))
        mism = []
        for k, val in (evidence or {}).items():
            vals = [s[0].get(k) for s in sig]
            if not any((val is None and x is None) or (val is not None and x is not None and abs(float(x) - float(val)) <= EVIDENCE_TOL)
                       for x in vals):
                mism.append(f"{k}={val} vs {vals}")
        out.append(check(f"pipeline.insight.{str(iid)[:8]}.evidence", not mism and bool(sig),
                         "evidence vs core.fare_signal rows in input_signal_ids",
                         f"{len(evidence or {})} numbers match {len(sig)} signal row(s)" if not mism else "; ".join(mism)[:200]))
    return out


@named("pipeline.pipeline_runs")
def pipeline_runs():
    if (b := _blocked("pipeline.pipeline_runs")):
        return b
    rows = {a: (n, f, e) for a, n, f, e in q("""SELECT agent, count(*), count(*) FILTER (WHERE status = 'failed'), coalesce(sum(errors), 0)
                                               FROM ops.pipeline_runs GROUP BY agent""")}
    out = []
    # The Normalizer records one run per message; a DLQ'd message is a 'partial' run with errors=1.
    # So its error count must equal the number of DLQ messages, and nothing may be 'failed'.
    dlq_total = len(consume_all("fares.dlq"))
    expected_agents = {"normalizer": "02", "dbt": None, "analyst": "03", "advisor": "04", "publisher": "05"}
    for agent, wf in expected_agents.items():
        n = f"pipeline.runs.{agent}"
        if wf and wf not in built():
            out.append(SKIP(n, NOT_BUILT.format(4 if wf != "02" else 2)))
            continue
        cnt, failed, errs = rows.get(agent, (0, 0, 0))
        want_err = dlq_total if agent == "normalizer" else 0
        out.append(check(n, cnt > 0 and failed == 0 and errs == want_err, f"select … from ops.pipeline_runs where agent='{agent}'",
                         f"runs={cnt} failed={failed} errors={errs} (want {want_err}"
                         + (f" = DLQ messages" if agent == "normalizer" else "") + ")"))
    out.append(SKIP("pipeline.runs.collector", "replay bypasses the Collector by design (no API calls); see make collect-dry-run"))
    return out


@named("pipeline.dashboard")
def dashboard():
    """validate-dashboard's checks, run against the disposable stack's dashboard, which now has
    replayed fares and stored insights: proves raw fare -> insight card end to end."""
    if (b := _blocked("pipeline.dashboard")):
        return b
    sys.path.insert(0, str(HERE.parent / "validate-dashboard"))
    import importlib
    dash = importlib.import_module("fwcheck").load_skill("validate-dashboard")
    os.environ["FW_DASHBOARD_URL"] = f"http://127.0.0.1:{ephemeral.DASHBOARD_PORT}"
    dash.CACHE.clear()
    try:
        results = []
        for fn in dash.CHECKS:
            for r in run_check(fn, "validate-pipeline"):
                r.name = "pipeline." + r.name
                results.append(nonblocking(r))
        return results
    finally:
        os.environ.pop("FW_DASHBOARD_URL", None)
        dash.CACHE.clear()


def teardown():
    out = []
    if CTX.get("prev_target") is not None:
        restore_target(CTX.pop("prev_target"))
    st = CTX.pop("stack", None)
    if st is not None and not CTX.get("keep"):
        p = st.down()
        st.remove_tempdir()
        left = st.leftovers()
        out.append(check("pipeline.teardown", p.returncode == 0 and not left,
                         f"docker compose -p {ephemeral.PROJECT} down -v", "removed containers, volumes, network" if not left else f"left: {left}"))
    elif st is not None:
        out.append(SKIP("pipeline.teardown", f"--keep: disposable stack {ephemeral.PROJECT} left running"))
    if "main_before" in CTX:
        after = state.snapshot()
        d = state.diff(CTX.pop("main_before"), after)
        d.pop("table:ops.pipeline_runs", None)
        out.append(check("pipeline.main_stack_unchanged", not d, "row and topic counts of the main stack, before vs after",
                         "identical" if not d else str(d)[:300]))
    CTX.clear()
    return out or [SKIP("pipeline.teardown", "nothing was started")]


CHECKS = [preconditions, stack_up, replay_rows, dlq, replay_idempotent, analyst_run, dbt_job, fare_signal, insights,
          pipeline_runs, dashboard]
SUITE = Suite("validate-pipeline", CHECKS, stop_on_fail=True, teardown=teardown)

if __name__ == "__main__":
    if "--keep" in sys.argv:
        sys.argv.remove("--keep")
        CTX["keep"] = True
    sys.exit(SUITE.main())
