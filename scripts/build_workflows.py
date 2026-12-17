#!/usr/bin/env python3
"""Generate the n8n workflow JSON in n8n/workflows/ from reviewed sources.

Code-node JavaScript lives in n8n/code/ (unit-tested with node) and SQL in n8n/sql/;
this script inlines them so the exported workflows stay in sync with what the tests cover.
Node types and parameters follow the n8n source (github.com/n8n-io/n8n, n8n 3.7.x):
  Kafka / Kafka Trigger v2, Postgres v2.9, Code v2, If v2.2, Switch v3.2,
  HTTP Request v4.2, Schedule Trigger v1.2, Manual Trigger v1, Error Trigger v1.

Usage: python3 scripts/build_workflows.py
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CODE = ROOT / "n8n" / "code"
SQL = ROOT / "n8n" / "sql"
OUT = ROOT / "n8n" / "workflows"

CRED = {
    "postgres": {"id": "FwPostgres000001", "name": "FareWatch Postgres"},
    "kafka": {"id": "FwKafka000000001", "name": "FareWatch Redpanda"},
    "serpapi": {"id": "FwSerpApi0000001", "name": "SerpApi (query api_key)"},
    "travelpayouts": {"id": "FwTravelpay00001", "name": "Travelpayouts (X-Access-Token)"},
    "duffel": {"id": "FwDuffel00000001", "name": "Duffel (Bearer, test mode)"},
}
CRED["anthropic"] = {"id": "FwAnthropic00001", "name": "Anthropic"}
CRED["gemini"] = {"id": "FwGemini00000001", "name": "Google Gemini"}
WF_IDS = {"collector": "FwCollector00001", "normalizer": "FwNormalizer0001", "analyst": "FwAnalyst0000001",
          "advisor": "FwAdvisor0000001", "publisher": "FwPublisher00001", "error": "FwErrorHandler01"}


def inline_js(*files: str) -> str:
    """Concatenate modules for a Code node: drop require()/module.exports lines."""
    parts = []
    for f in files:
        src = (CODE / f).read_text()
        src = re.sub(r"^const \{[^}]+\} = require\([^)]+\);\n", "", src, flags=re.M)
        src = re.sub(r"^module\.exports = .*\n", "", src, flags=re.M)
        parts.append(f"// ---- {f} ----\n{src}")
    return "\n".join(parts)


def sql(name: str) -> str:
    return (SQL / name).read_text()


def node(name, type_, version, pos, params, creds=None, **extra):
    n = {"parameters": params, "id": re.sub(r"[^a-z0-9]", "-", name.lower()), "name": name,
         "type": type_, "typeVersion": version, "position": pos}
    if creds:
        n["credentials"] = creds
    n.update(extra)
    return n


def pg(name, pos, query, replacement=None, **extra):
    params = {"operation": "executeQuery", "query": query, "options": {}}
    if replacement:
        params["options"]["queryReplacement"] = replacement
    return node(name, "n8n-nodes-base.postgres", 2.9, pos, params, {"postgres": CRED["postgres"]}, **extra)


def kafka_send(name, pos, topic, key_expr, message_expr):
    return node(name, "n8n-nodes-base.kafka", 2, pos, {
        "topic": topic, "sendInputData": False, "message": message_expr,
        "useKey": True, "key": key_expr, "options": {"acks": True},
        # n8n's Kafka Trigger does not expose message keys, so the key also travels as header fw-key.
        "jsonParameters": False, "headersUi": {"headerValues": [{"key": "fw-key", "value": key_expr}]},
    }, {"kafka": CRED["kafka"]})


def code(name, pos, js, mode="runOnceForAllItems"):
    p = {"jsCode": js}
    if mode != "runOnceForAllItems":
        p["mode"] = mode
    return node(name, "n8n-nodes-base.code", 2, pos, p)


def cond(left, op_type, operation, right=None):
    c = {"id": re.sub(r"\W", "", left)[:12] or "c1", "leftValue": left,
         "operator": {"type": op_type, "operation": operation}}
    if right is None:
        c["operator"]["singleValue"] = True
        c["rightValue"] = ""
    else:
        c["rightValue"] = right
    return {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
            "conditions": [c], "combinator": "and"}


def if_node(name, pos, conditions):
    return node(name, "n8n-nodes-base.if", 2.2, pos, {"conditions": conditions, "options": {}})


def connect(*pairs):
    """pairs: (from, to) or (from, to, output_index)."""
    c = {}
    for p in pairs:
        src, dst = p[0], p[1]
        out = p[2] if len(p) > 2 else 0
        outs = c.setdefault(src, {"main": []})["main"]
        while len(outs) <= out:
            outs.append([])
        outs[out].append({"node": dst, "type": "main", "index": 0})
    return c


def workflow(key, name, nodes, connections, active=False, error_wf=True):
    settings = {"executionOrder": "v1", "saveDataErrorExecution": "all", "saveDataSuccessExecution": "all",
                "saveManualExecutions": True, "timezone": "America/Sao_Paulo"}
    if error_wf:
        settings["errorWorkflow"] = WF_IDS["error"]
    return {"id": WF_IDS[key], "name": name, "nodes": nodes, "connections": connections, "active": active,
            "settings": settings, "pinData": {}, "tags": [], "meta": {"templateCredsSetupCompleted": True}}


def schema_consts():
    raw = (ROOT / "schemas" / "fares.raw.schema.json").read_text()
    norm = (ROOT / "schemas" / "fares.normalized.schema.json").read_text()
    return f"const SCHEMA_RAW = {raw.strip()};\nconst SCHEMA_NORMALIZED = {norm.strip()};\n"


# --------------------------------------------------------------------------------------- Normalizer
def build_normalizer():
    normalize_js = (
        schema_consts()
        + inline_js("lib/jsonschema_lite.js", "lib/sha256.js", "normalizer.js")
        + """
// ---- n8n entry ----
const fx = $('Load FX rates').first().json;
const message = $('fares.raw').first().json.message;
const result = normalize(message, {
  baseCurrency: fx.base_currency,
  fx: fx.fx || {},
  schemas: { raw: SCHEMA_RAW, normalized: SCHEMA_NORMALIZED },
  workflow: 'normalizer',
  kafkaKey: (($('fares.raw').first().json.headers) || {})['fw-key'] || null,
  runId: uuid4(),
  now: new Date().toISOString(),
});
return [{ json: result }];
""")
    publish_js = """// Publish only records that were NEW in Postgres (re-runs publish nothing).
const written = $('Write to Postgres').first().json;
const fresh = new Set(written.new_record_ids || []);
const norm = $('Normalize').first().json;
const seen = new Set();
return norm.messages
  .filter((m) => fresh.has(m.record_id) && !seen.has(m.record_id) && seen.add(m.record_id))
  .map(({ departure_date, ...m }) => ({ json: { key: m.record_id, message: m } }));
"""
    run_ok_sql = """INSERT INTO ops.pipeline_runs (run_id, agent, n8n_execution_id, finished_at, status, rows_in, rows_out, errors, details)
VALUES (gen_random_uuid(), 'normalizer', $1, now(), 'success', 1, $2::int, 0, $3::jsonb)
RETURNING run_id;"""
    run_dlq_sql = """INSERT INTO ops.pipeline_runs (run_id, agent, n8n_execution_id, finished_at, status, rows_in, rows_out, errors, details)
VALUES ($1::uuid, 'normalizer', $2, now(), 'partial', 1, 0, 1, $3::jsonb)
RETURNING run_id;"""
    nodes = [
        node("fares.raw", "n8n-nodes-base.kafkaTrigger", 2, [0, 300], {
            "topic": "fares.raw", "groupId": "farewatch-normalizer", "resolveOffset": "onSuccess",
            "options": {"fromBeginning": True, "jsonParseMessage": False, "batchSize": 1, "returnHeaders": True}},
            {"kafka": CRED["kafka"]}),
        pg("Load FX rates", [220, 300], sql("normalizer_load_fx.sql"),
           "={{ $env.BASE_CURRENCY || 'BRL' }}", alwaysOutputData=True),
        code("Normalize", [440, 300], normalize_js),
        if_node("Valid?", [660, 300], cond("={{ $json.ok }}", "boolean", "true")),
        pg("Write to Postgres", [880, 200], sql("normalizer_write.sql"),
           "={{ JSON.stringify({ raw: $json.raw, messages: $json.messages, candidates: $json.candidates }) }}"),
        pg("Log run", [1100, 100], run_ok_sql,
           "={{ [$execution.id, ($json.new_record_ids || []).length, JSON.stringify({ request_hash: $('Normalize').first().json.request_hash, raw_new: $json.raw_new, quotes_in: $json.quotes_in, candidates_upserted: $json.candidates_upserted })] }}"),
        code("New records only", [1100, 260], publish_js),
        kafka_send("Publish fares.normalized", [1320, 260], "fares.normalized",
                   "={{ $json.key }}", "={{ JSON.stringify($json.message) }}"),
        kafka_send("Publish fares.dlq", [880, 420], "fares.dlq",
                   "={{ $json.key || $json.dlq.dlq_id }}", "={{ JSON.stringify($json.dlq) }}"),
        pg("Log DLQ run", [1100, 420], run_dlq_sql,
           "={{ [$('Normalize').first().json.dlq.run_id, $execution.id, JSON.stringify({ stage: $('Normalize').first().json.dlq.stage, error_code: $('Normalize').first().json.dlq.error_code })] }}"),
    ]
    connections = connect(
        ("fares.raw", "Load FX rates"), ("Load FX rates", "Normalize"), ("Normalize", "Valid?"),
        ("Valid?", "Write to Postgres", 0), ("Valid?", "Publish fares.dlq", 1),
        ("Write to Postgres", "Log run"), ("Write to Postgres", "New records only"),
        ("New records only", "Publish fares.normalized"), ("Publish fares.dlq", "Log DLQ run"),
    )
    return workflow("normalizer", "FareWatch 02 · Normalizer / Quality", nodes, connections)


# --------------------------------------------------------------------------------------- Collector
def build_collector():
    build_event_js = inline_js("lib/sha256.js") + """
// ---- n8n entry (runs once per HTTP response) ----
// Wraps the provider response in a fares.raw event. Auth lives in n8n credentials, so
// `params` never contains a secret; the hash is over the same params the request used.
const reserved = $('Reserve quota').item.json;
const call = reserved.call;
const res = $json;                       // HTTP Request with fullResponse: {body, headers, statusCode}
const status = Number(res.statusCode || 0);
let body = res.body;
if (typeof body === 'string') { try { body = JSON.parse(body); } catch (e) { body = { unparsed_body: body.slice(0, 5000) }; } }
const fetchedAt = new Date().toISOString();
const isTest = call.source === 'duffel' ? !(body && body.data && body.data.live_mode === true) : false;
// An empty answer (status Success plus an `error` text) is a billed search, so it counts as success.
const answered = !!(body && body.search_metadata && body.search_metadata.status === 'Success');
const okStatus = status >= 200 && status < 300 && (answered || !(body && body.error))
  && !(body && body.search_metadata && body.search_metadata.status === 'Error');
const event = {
  schema_version: 'fares.raw.v1',
  event_id: uuid4(),
  source: call.source,
  endpoint: call.endpoint,
  params: call.params,
  request_hash: requestHash(call.source, call.endpoint, call.params, fetchedAt),
  fetched_at: fetchedAt,
  watch_id: call.watch_id,
  http_status: status || 599,
  is_test: isTest,
  payload: body && typeof body === 'object' ? body : { unparsed_body: String(body) },
  producer: { workflow: 'collector', run_id: $('Start run').first().json.run_id },
};
// SerpApi does not bill failed searches, so failed calls are refunded.
return { json: { key: event.request_hash, message: event, ledger_id: reserved.ledger_id, outcome: okStatus ? 'success' : 'error' } };
"""
    http_common = {"options": {"response": {"response": {"fullResponse": True, "neverError": True}}, "timeout": 60000}}
    serp = node("SerpApi", "n8n-nodes-base.httpRequest", 4.2, [1320, 100], {
        # https://serpapi.com/google-flights-api and https://serpapi.com/google-flights-calendar-api
        "url": "https://serpapi.com/search", "authentication": "genericCredentialType", "genericAuthType": "httpQueryAuth",
        "sendQuery": True, "specifyQuery": "json", "jsonQuery": "={{ JSON.stringify($json.call.params) }}", **http_common,
    }, {"httpQueryAuth": CRED["serpapi"]})
    tp = node("Travelpayouts", "n8n-nodes-base.httpRequest", 4.2, [1320, 260], {
        # https://support.travelpayouts.com/hc/en-us/articles/203956163 (X-Access-Token header)
        "url": "={{ 'https://api.travelpayouts.com' + $json.call.endpoint }}", "authentication": "genericCredentialType",
        "genericAuthType": "httpHeaderAuth", "sendQuery": True, "specifyQuery": "json",
        "jsonQuery": "={{ JSON.stringify($json.call.params) }}",
        "sendHeaders": True, "headerParameters": {"parameters": [{"name": "Accept-Encoding", "value": "gzip, deflate"}]},
        **http_common,
    }, {"httpHeaderAuth": CRED["travelpayouts"]})
    duffel = node("Duffel (test mode)", "n8n-nodes-base.httpRequest", 4.2, [1320, 420], {
        # https://duffel.com/docs/api/offer-requests  POST /air/offer_requests, Duffel-Version: v2
        "method": "POST", "url": "https://api.duffel.com/air/offer_requests?return_offers=true&supplier_timeout=20000",
        "authentication": "genericCredentialType", "genericAuthType": "httpHeaderAuth",
        "sendHeaders": True, "headerParameters": {"parameters": [
            {"name": "Duffel-Version", "value": "v2"}, {"name": "Accept", "value": "application/json"}]},
        "sendBody": True, "specifyBody": "json",
        "jsonBody": "={{ JSON.stringify({ data: { slices: [{ origin: $json.call.params.origin, destination: $json.call.params.destination, departure_date: $json.call.params.departure_date }], passengers: Array.from({ length: $json.call.params.passengers }, () => ({ type: 'adult' })), cabin_class: $json.call.params.cabin_class, max_connections: $json.call.params.max_connections } }) }}",
        **http_common,
    }, {"httpHeaderAuth": CRED["duffel"]})

    def rule(value, key):
        c = cond("={{ $json.call.source }}", "string", "equals", value)
        return {"conditions": c, "renameOutput": True, "outputKey": key}

    nodes = [
        node("Every hour", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 200],
             {"rule": {"interval": [{"field": "hours", "hoursInterval": 1, "triggerAtMinute": 5}]}}),
        node("Run now", "n8n-nodes-base.manualTrigger", 1, [0, 380], {}),
        pg("Start run", [220, 300], "INSERT INTO ops.pipeline_runs (run_id, agent, n8n_execution_id) VALUES (gen_random_uuid(), 'collector', $1) RETURNING run_id;",
           "={{ $execution.id }}"),
        pg("Pin study days", [330, 60], sql("collector_pin_panel.sql")),
        pg("Plan calls", [440, 200], sql("collector_plan.sql"),
           "={{ [$env.BASE_CURRENCY || 'BRL', String($env.ENABLE_DUFFEL || 'false').toLowerCase()] }}"),
        pg("Reserve quota", [660, 200], sql("collector_reserve.sql"),
           "={{ [$json.source, $json.units, $json.watch_id, $('Start run').first().json.run_id, JSON.stringify($json)] }}"),
        if_node("Within budget?", [880, 200], cond("={{ $json.ledger_id }}", "number", "exists")),
        if_node("Dry run?", [1100, 120], cond("={{ String($env.COLLECTOR_DRY_RUN || 'false').toLowerCase() }}", "string", "equals", "true")),
        pg("Refund (dry run)", [1320, -40], "SELECT ops.settle_quota($1::bigint, 'refunded') AS settled;", "={{ $json.ledger_id }}"),
        node("Route by source", "n8n-nodes-base.switch", 3.2, [1100, 300], {"rules": {"values": [
            rule("serpapi_google_flights", "serpapi"), rule("travelpayouts", "travelpayouts"), rule("duffel", "duffel")]},
            "options": {}}),
        serp, tp, duffel,
        code("Build raw event", [1540, 260], build_event_js, mode="runOnceForEachItem"),
        kafka_send("Publish fares.raw", [1760, 260], "fares.raw", "={{ $json.key }}", "={{ JSON.stringify($json.message) }}"),
        # The Kafka node returns ONE item per batch, linked to every input, so `.item` is ambiguous after it.
        # Settle the whole batch at once; $runIndex pairs each source's batch with its own Build raw event run.
        pg("Settle quota", [1980, 260],
           "SELECT count(ops.settle_quota((x->>'ledger_id')::bigint, x->>'outcome'))::int AS settled FROM jsonb_array_elements($1::jsonb) x;",
           "={{ [JSON.stringify($('Build raw event').all(0, $runIndex).map(i => ({ ledger_id: i.json.ledger_id, outcome: i.json.outcome })))] }}",
           executeOnce=True),
        pg("Finish run", [440, 520], sql("collector_finish.sql"),
           "={{ [$('Start run').first().json.run_id, $('Plan calls').all().filter(i => i.json.source).length, String($env.COLLECTOR_DRY_RUN || 'false').toLowerCase()] }}"),
    ]
    # Rename the Duffel node's switch output index: 0 serpapi, 1 travelpayouts, 2 duffel
    connections = connect(
        ("Every hour", "Start run"), ("Run now", "Start run"),
        ("Start run", "Pin study days"), ("Pin study days", "Plan calls"), ("Start run", "Finish run"),
        ("Plan calls", "Reserve quota"), ("Reserve quota", "Within budget?"),
        ("Within budget?", "Dry run?", 0),
        ("Dry run?", "Refund (dry run)", 0), ("Dry run?", "Route by source", 1),
        ("Route by source", "SerpApi", 0), ("Route by source", "Travelpayouts", 1), ("Route by source", "Duffel (test mode)", 2),
        ("SerpApi", "Build raw event"), ("Travelpayouts", "Build raw event"), ("Duffel (test mode)", "Build raw event"),
        ("Build raw event", "Publish fares.raw"), ("Publish fares.raw", "Settle quota"),
    )
    return workflow("collector", "FareWatch 01 · Scheduler / Collector", nodes, connections)

def run_start(name, pos, agent):
    """One pipeline_runs row per execution (executeOnce: the trigger may carry many items)."""
    return pg(name, pos, f"INSERT INTO ops.pipeline_runs (run_id, agent, n8n_execution_id) VALUES (gen_random_uuid(), '{agent}', $1) RETURNING run_id;",
              "={{ $execution.id }}", executeOnce=True)


FINISH_SQL = """UPDATE ops.pipeline_runs SET finished_at = now(), status = $2::text, rows_in = $3::int, rows_out = $4::int,
  errors = $5::int, details = $6::jsonb WHERE run_id = $1::uuid
RETURNING run_id, status, rows_in, rows_out, errors, details;"""


def exec_wf(name, pos, key):
    return node(name, "n8n-nodes-base.executeWorkflow", 1.2, pos, {
        "source": "database",
        "workflowId": {"__rl": True, "mode": "id", "value": WF_IDS[key]},
        "mode": "once", "options": {"waitForSubWorkflow": True}})


def sub_trigger(name, pos):
    return node(name, "n8n-nodes-base.executeWorkflowTrigger", 1.1, pos, {"inputSource": "passthrough"})


# --------------------------------------------------------------------------------------- Analyst
def build_analyst():
    nodes = [
        node("Every hour", "n8n-nodes-base.scheduleTrigger", 1.2, [0, 200],
             {"rule": {"interval": [{"field": "hours", "hoursInterval": 1, "triggerAtMinute": 35}]}}),
        node("Run now", "n8n-nodes-base.manualTrigger", 1, [0, 380], {}),
        run_start("Start run", [220, 300], "analyst"),
        pg("Queue dbt build", [440, 200], sql("analyst_queue_dbt.sql"), "={{ $json.run_id }}"),
        node("Wait 10s", "n8n-nodes-base.wait", 1.1, [660, 200], {"amount": 10, "unit": "seconds"}),
        pg("Poll dbt job", [880, 200], sql("analyst_poll_dbt.sql"), "={{ $('Queue dbt build').first().json.job_id }}"),
        if_node("dbt finished?", [1100, 200], cond("={{ $json.done }}", "boolean", "true")),
        if_node("dbt succeeded?", [1320, 120], cond("={{ $json.status }}", "string", "equals", "success")),
        pg("Compute signals", [1540, 40], sql("analyst_signals.sql"), "={{ $('Start run').first().json.run_id }}",
           alwaysOutputData=True),
        if_node("Any new signals?", [1760, 40], cond("={{ $json.signal_id }}", "number", "exists")),
        exec_wf("Advisor", [1980, -40], "advisor"),
        pg("Finish run", [440, 520], FINISH_SQL,
           "={{ [$('Start run').first().json.run_id,"
           " $('dbt succeeded?').isExecuted && $('Poll dbt job').last().json.status === 'success' ? 'success' : 'failed',"
           " $('Compute signals').isExecuted ? $('Compute signals').all().filter(i => i.json.signal_id).length : 0,"
           " $('Advisor').isExecuted ? $('Compute signals').all().filter(i => i.json.signal_id).length : 0,"
           " $('Poll dbt job').isExecuted && $('Poll dbt job').last().json.status === 'success' ? 0 : 1,"
           " JSON.stringify({ dbt_job_id: $('Queue dbt build').isExecuted ? $('Queue dbt build').first().json.job_id : null,"
           " dbt_status: $('Poll dbt job').isExecuted ? $('Poll dbt job').last().json.status : null })] }}"),
    ]
    connections = connect(
        ("Every hour", "Start run"), ("Run now", "Start run"),
        ("Start run", "Queue dbt build"), ("Start run", "Finish run"),
        ("Queue dbt build", "Wait 10s"), ("Wait 10s", "Poll dbt job"), ("Poll dbt job", "dbt finished?"),
        ("dbt finished?", "dbt succeeded?", 0), ("dbt finished?", "Wait 10s", 1),
        ("dbt succeeded?", "Compute signals", 0),
        ("Compute signals", "Any new signals?"), ("Any new signals?", "Advisor", 0),
    )
    return workflow("analyst", "FareWatch 03 · Analyst (dbt + signals)", nodes, connections)


# --------------------------------------------------------------------------------------- Advisor
def build_advisor():
    schema = (ROOT / "schemas" / "advisor_output.schema.json").read_text().strip()
    lib = inline_js("lib/jsonschema_lite.js", "advisor.js")
    fixture_js = lib + """
// ---- n8n entry: ADVISOR_MODE=fixture. Deterministic replies, no LLM call. ----
// Also sends one deliberately wrong reply (a changed price) to prove the evidence guard rejects it.
const signals = $('Signals in').all().map((i) => i.json).filter((s) => s.signal_id);
const out = signals.map((signal) => ({ json: { signal, text: fixtureResponder(signal), model: 'fixture-responder' } }));
if (signals.length) {
  const probe = JSON.parse(fixtureResponder(signals[0]));
  probe.evidence.current_min_price = Number(signals[0].current_min_price) - 1;
  out.push({ json: { signal: signals[0], text: JSON.stringify(probe), model: 'fixture-responder (guard probe)' } });
}
return out;
"""
    prompts_js = lib + """
// ---- n8n entry: build one prompt per signal for the AI Agent ----
return $('Signals in').all().map((i) => i.json).filter((s) => s.signal_id)
  .map((signal) => ({ json: { signal, prompt: userPrompt(signal) } }));
"""
    pair_js = """
// ---- n8n entry: pair each Agent reply with the signal it answered (same order as the prompts) ----
const prompts = $('Build prompts').all();
return $input.all().map((item, i) => ({ json: {
  signal: prompts[i].json.signal, text: item.json.output,
  model: String($env.LLM_PROVIDER || 'gemini') + ':' + String($env.LLM_MODEL || 'unknown') } }));
"""
    validate_js = f"const ADVISOR_SCHEMA = {schema};\n" + lib + """
// ---- n8n entry: strict validation. Anything that is not valid JSON matching the schema and the
// signal's own numbers is rejected and logged; it never reaches core.insights. ----
return $input.all().map((item) => {
  const { signal, text, model } = item.json;
  const r = validateAdvice(text, signal, ADVISOR_SCHEMA);
  return { json: r.ok ? { ok: true, insight: r.insight, signal, model }
                      : { ok: false, reason: r.reason, detail: r.detail, raw: String(text || '').slice(0, 10000), signal, model } };
});
"""
    def agent(name, pos):
        return node(name, "@n8n/n8n-nodes-langchain.agent", 3.1, pos, {
            "promptType": "define", "text": "={{ $json.prompt }}", "hasOutputParser": False,
            "options": {"systemMessage": _advisor_system_prompt()}})
    # Gemini (default, free tier): https://ai.google.dev/gemini-api/docs/models
    gemini_model = node("Gemini Chat Model", "@n8n/n8n-nodes-langchain.lmChatGoogleGemini", 1.2, [1100, 300], {
        "modelName": "={{ 'models/' + String($env.LLM_MODEL || 'gemini-3.8-flash').replace(/^models\\//, '') }}",
        "options": {"maxOutputTokens": 4096, "temperature": 0}}, {"googlePalmApi": CRED["gemini"]})
    # Claude: Opus 5.5 rejects sampling params and disabled thinking, so adaptive thinking at low effort.
    claude_model = node("Anthropic Chat Model", "@n8n/n8n-nodes-langchain.lmChatAnthropic", 1.6, [1100, 620], {
        "model": {"__rl": True, "mode": "id", "value": "={{ $env.LLM_MODEL }}"},
        "options": {"maxTokensToSample": 4096, "thinkingMode": "adaptive", "effort": "low"}}, {"anthropicApi": CRED["anthropic"]})
    nodes = [
        sub_trigger("Signals in", [0, 200]),
        run_start("Start run", [220, 200], "advisor"),
        if_node("Fixture mode?", [440, 120], cond("={{ String($env.ADVISOR_MODE || 'fixture').toLowerCase() }}", "string", "equals", "fixture")),
        code("Fixture replies", [660, 40], fixture_js),
        code("Build prompts", [660, 260], prompts_js),
        if_node("Provider?", [880, 260], cond("={{ String($env.LLM_PROVIDER || 'gemini').toLowerCase() }}", "string", "equals", "gemini")),
        agent("AI Agent (Gemini)", [1100, 160]), gemini_model,
        agent("AI Agent (Claude)", [1100, 460]), claude_model,
        code("Pair replies", [1320, 260], pair_js),
        code("Parse & validate", [1320, 120], validate_js),
        if_node("Valid?", [1540, 120], cond("={{ $json.ok }}", "boolean", "true")),
        exec_wf("Publisher", [1760, 40], "publisher"),
        pg("Log reject", [1760, 220],
           "INSERT INTO ops.insight_rejects (model, watch_id, input_signal_ids, reason, detail, raw_output) VALUES ($1, $2::int, ARRAY[$3::bigint], $4, $5, $6) RETURNING reject_id;",
           "={{ [$json.model, $json.signal.watch_id, $json.signal.signal_id, $json.reason, $json.detail, $json.raw] }}"),
        pg("Finish run", [220, 520], FINISH_SQL,
           "={{ (() => { const v = $('Parse & validate').isExecuted ? $('Parse & validate').all().map(i => i.json) : [];"
           " const probe = v.filter(x => String(x.model).includes('guard probe')); const real = v.filter(x => !String(x.model).includes('guard probe'));"
           " const bad = real.filter(x => !x.ok); const reasons = {}; bad.forEach(x => { reasons[x.reason] = (reasons[x.reason] || 0) + 1; });"
           " return [$('Start run').first().json.run_id, probe.some(x => x.ok) ? 'failed' : (real.length === 0 ? 'skipped' : (bad.length ? 'partial' : 'success')),"
           " real.length, real.length - bad.length, bad.length,"
           " JSON.stringify({ mode: String($env.ADVISOR_MODE || 'fixture'), model: real.length ? real[0].model : null, rejected_by_reason: reasons,"
           " guard_probe: probe.length ? (probe.every(x => !x.ok) ? 'rejected as expected' : 'NOT REJECTED') : null })]; })() }}"),
    ]
    connections = connect(
        ("Signals in", "Start run"),
        ("Start run", "Fixture mode?"), ("Start run", "Finish run"),
        ("Fixture mode?", "Fixture replies", 0), ("Fixture mode?", "Build prompts", 1),
        ("Build prompts", "Provider?"), ("Provider?", "AI Agent (Gemini)", 0), ("Provider?", "AI Agent (Claude)", 1),
        ("AI Agent (Gemini)", "Pair replies"), ("AI Agent (Claude)", "Pair replies"),
        ("Fixture replies", "Parse & validate"), ("Pair replies", "Parse & validate"),
        ("Parse & validate", "Valid?"), ("Valid?", "Publisher", 0), ("Valid?", "Log reject", 1),
    )
    connections["Gemini Chat Model"] = {"ai_languageModel": [[{"node": "AI Agent (Gemini)", "type": "ai_languageModel", "index": 0}]]}
    connections["Anthropic Chat Model"] = {"ai_languageModel": [[{"node": "AI Agent (Claude)", "type": "ai_languageModel", "index": 0}]]}
    return workflow("advisor", "FareWatch 04 · Advisor (LLM, strict JSON)", nodes, connections)


def _advisor_system_prompt():
    """Read SYSTEM_PROMPT out of advisor.js so the prompt lives in one place."""
    import subprocess
    return subprocess.run(["node", "-e", "process.stdout.write(require(process.argv[1]).SYSTEM_PROMPT)",
                           str(CODE / "advisor.js")], check=True, capture_output=True, text=True).stdout


# --------------------------------------------------------------------------------------- Publisher
def build_publisher():
    prepare_js = inline_js("lib/sha256.js") + """
// ---- n8n entry: one row per validated insight ----
// dedupe_key = sha256(watch_id|departure_date|recommendation): the same advice for the same
// watch and day is stored at most once per 24 hours (enforced in core.insert_insight_dedup).
return $('Insights in').all().map((item) => {
  const { insight, signal, model } = item.json;
  const dedupe_key = sha256([signal.watch_id, insight.dates.departure_date, insight.recommendation].join('|'));
  return { json: { model, watch_id: signal.watch_id, signal_id: signal.signal_id, insight, dedupe_key,
    params: [model, signal.watch_id, insight.dates.departure_date, insight.dates.return_date || '', insight.recommendation,
             insight.confidence, JSON.stringify(insight.reasons), JSON.stringify(insight.evidence), JSON.stringify(insight),
             JSON.stringify([signal.signal_id]), dedupe_key] } };
});
"""
    event_js = """
// ---- n8n entry: insights.generated event for each newly stored insight ----
const prepared = $('Prepare').all();
const stored = $('Store insight').all();
const out = [];
stored.forEach((row, i) => {
  if (!row.json.insight_id) return;                      // duplicate within 24h: not stored, not published
  const p = prepared[i].json;
  out.push({ json: { key: p.dedupe_key, message: {
    schema_version: 'insights.generated.v1', insight_id: row.json.insight_id,
    generated_at: new Date(row.json.generated_at).toISOString(), model: p.model, watch_id: p.watch_id,
    input_signal_ids: [Number(p.signal_id)], dedupe_key: p.dedupe_key, insight: p.insight } } });
});
return out;
"""
    nodes = [
        sub_trigger("Insights in", [0, 200]),
        run_start("Start run", [220, 200], "publisher"),
        code("Prepare", [440, 120], prepare_js),
        pg("Store insight", [660, 120], sql("publisher_store.sql"), "={{ $json.params }}"),
        code("Build events", [880, 120], event_js),
        kafka_send("Publish insights.generated", [1100, 120], "insights.generated", "={{ $json.key }}", "={{ JSON.stringify($json.message) }}"),
        pg("Weekly digest", [440, 400], sql("publisher_digest.sql"), executeOnce=True),
        pg("Finish run", [660, 400], FINISH_SQL,
           "={{ (() => { const n = $('Prepare').isExecuted ? $('Prepare').all().length : 0;"
           " const s = $('Store insight').isExecuted ? $('Store insight').all().filter(i => i.json.insight_id).length : 0;"
           " return [$('Start run').first().json.run_id, n === 0 ? 'skipped' : 'success', n, s, 0,"
           " JSON.stringify({ stored: s, skipped_duplicates: n - s, digest: $('Weekly digest').first().json })]; })() }}"),
    ]
    connections = connect(
        ("Insights in", "Start run"),
        ("Start run", "Prepare"), ("Start run", "Weekly digest"),
        ("Prepare", "Store insight"), ("Store insight", "Build events"), ("Build events", "Publish insights.generated"),
        ("Weekly digest", "Finish run"),
    )
    return workflow("publisher", "FareWatch 05 · Publisher", nodes, connections)


# --------------------------------------------------------------------------------------- Error handler
def build_error_handler():
    alert_sql = """INSERT INTO ops.alerts (workflow, n8n_execution_id, node, message)
VALUES ($1, $2, $3, $4) RETURNING alert_id;"""
    nodes = [
        node("On workflow error", "n8n-nodes-base.errorTrigger", 1, [0, 300], {}),
        pg("Record alert", [240, 300], alert_sql,
           "={{ [$json.workflow.name, String($json.execution.id || ''), $json.execution.lastNodeExecuted || null, String(($json.execution.error && $json.execution.error.message) || 'unknown error').slice(0, 2000)] }}"),
        pg("Record failed run", [480, 300],
           "INSERT INTO ops.pipeline_runs (run_id, agent, n8n_execution_id, finished_at, status, errors, details) VALUES (gen_random_uuid(), 'error_handler', $1, now(), 'failed', 1, $2::jsonb) RETURNING run_id;",
           "={{ [String($('On workflow error').first().json.execution.id || ''), JSON.stringify({ workflow: $('On workflow error').first().json.workflow.name })] }}"),
    ]
    return workflow("error", "FareWatch 99 · Error handler", nodes,
                    connect(("On workflow error", "Record alert"), ("Record alert", "Record failed run")), error_wf=False)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for fname, wf in (("01_collector.json", build_collector()), ("02_normalizer.json", build_normalizer()),
                      ("03_analyst.json", build_analyst()), ("04_advisor.json", build_advisor()),
                      ("05_publisher.json", build_publisher()), ("99_error_handler.json", build_error_handler())):
        (OUT / fname).write_text(json.dumps(wf, indent=2, ensure_ascii=False) + "\n")
        print(f"wrote n8n/workflows/{fname} ({len(wf['nodes'])} nodes)")


if __name__ == "__main__":
    main()
