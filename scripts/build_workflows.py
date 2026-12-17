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
WF_IDS = {"collector": "FwCollector00001", "normalizer": "FwNormalizer0001", "error": "FwErrorHandler01"}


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
            "options": {"fromBeginning": True, "jsonParseMessage": False, "batchSize": 1}},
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
const okStatus = status >= 200 && status < 300 && !(body && body.error)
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
        pg("Settle quota", [1980, 260], "SELECT ops.settle_quota($1::bigint, $2::text) AS settled;",
           "={{ [$('Build raw event').item.json.ledger_id, $('Build raw event').item.json.outcome] }}"),
        pg("Finish run", [440, 520], sql("collector_finish.sql"),
           "={{ [$('Start run').first().json.run_id, $('Plan calls').all().filter(i => i.json.source).length, String($env.COLLECTOR_DRY_RUN || 'false').toLowerCase()] }}"),
    ]
    # Rename the Duffel node's switch output index: 0 serpapi, 1 travelpayouts, 2 duffel
    connections = connect(
        ("Every hour", "Start run"), ("Run now", "Start run"),
        ("Start run", "Plan calls"), ("Start run", "Finish run"),
        ("Plan calls", "Reserve quota"), ("Reserve quota", "Within budget?"),
        ("Within budget?", "Dry run?", 0),
        ("Dry run?", "Refund (dry run)", 0), ("Dry run?", "Route by source", 1),
        ("Route by source", "SerpApi", 0), ("Route by source", "Travelpayouts", 1), ("Route by source", "Duffel (test mode)", 2),
        ("SerpApi", "Build raw event"), ("Travelpayouts", "Build raw event"), ("Duffel (test mode)", "Build raw event"),
        ("Build raw event", "Publish fares.raw"), ("Publish fares.raw", "Settle quota"),
    )
    return workflow("collector", "FareWatch 01 · Scheduler / Collector", nodes, connections)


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
                      ("99_error_handler.json", build_error_handler())):
        (OUT / fname).write_text(json.dumps(wf, indent=2, ensure_ascii=False) + "\n")
        print(f"wrote n8n/workflows/{fname} ({len(wf['nodes'])} nodes)")


if __name__ == "__main__":
    main()
