#!/usr/bin/env python3
"""smoke-live-apis: one real call per enabled source, to prove keys and response shape.

Default is a dry run: it prints the planned calls (source, endpoint, count, quota left)
and makes NO network call to any provider. Only `--confirm` makes the calls.

Every confirmed call to a quota-tracked source first takes 1 unit with
ops.reserve_quota() and settles it with ops.settle_quota() (success / cached / error).
A NULL reservation means over budget, and the call is refused.

Secrets come from .env only and never appear in output (fwcheck.mask).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
import fwcheck as fw  # noqa: E402

SUITE = "smoke-live-apis"
TIMEOUT = 60
RUN_ID = str(uuid.uuid4())  # tags this run's ledger rows (ops.quota_ledger.run_id)


@dataclass
class Plan:
    key: str                      # short name used by --only
    source: str                   # ops.quota_plan.source, or "" when not quota tracked
    label: str
    method: str
    endpoint: str
    enabled: bool
    reason: str = ""              # why disabled
    count: int = 1
    note: str = ""
    quota_left: str = "-"
    misconfigured: bool = False   # a config error: FAIL under --confirm instead of SKIP
    request: dict = field(default_factory=dict)  # method/url/params/headers/body, secrets only inside headers/params


# ------------------------------------------------------------------ helpers
def truthy(name: str) -> bool:
    return fw.env().get(name, "").strip().lower() in ("1", "true", "yes", "on")


def quota_left(source: str) -> str:
    """monthly_limit - reserve - used for the current month (main stack)."""
    try:
        with fw.pg_connect(autocommit=True) as conn:
            row = conn.execute(
                """SELECT p.monthly_limit, p.reserve, coalesce(b.used, 0)
                     FROM ops.quota_plan p
                     LEFT JOIN ops.quota_budget b
                       ON b.source = p.source AND b.month = date_trunc('month', now())::date
                    WHERE p.source = %s""", (source,)).fetchone()
    except Exception as exc:  # DB down: the plan still prints, the call will be refused later
        return f"unknown (db: {exc.__class__.__name__})"
    if row is None:
        return "no ops.quota_plan row"
    limit, reserve, used = row
    return f"{limit - reserve - used} of {limit - reserve} (limit {limit}, reserve {reserve}, used {used})"


def first_watch() -> dict | None:
    with fw.pg_connect(autocommit=True) as conn:
        row = conn.execute(
            """SELECT destination, origins, calendar_origin, window_start, cabin, max_stops
                 FROM core.watchlist WHERE active ORDER BY priority, watch_id LIMIT 1""").fetchone()
    if not row:
        return None
    dest, origins, cal, start, cabin, stops = row
    return {"destination": dest.strip(), "origins": [o.strip() for o in origins], "calendar_origin": cal.strip(),
            "window_start": start, "cabin": cabin, "max_stops": stops}


def recent_serpapi() -> tuple[dict, str] | None:
    """Params and search id of a google_flights search fetched within the hour, if any.
    SerpApi serves an identical search from its 1 h cache without billing it."""
    with fw.pg_connect(autocommit=True) as conn:
        row = conn.execute(
            """SELECT params, payload #>> '{search_metadata,id}'
                 FROM raw.fare_event
                WHERE source = 'serpapi_google_flights' AND NOT is_test AND http_status = 200
                  AND fetched_at > now() - interval '55 minutes'
                  AND params ->> 'engine' = 'google_flights'
                ORDER BY fetched_at DESC LIMIT 1""").fetchone()
    if not row:
        return None
    params = {k: v for k, v in row[0].items() if k not in ("api_key", "no_cache")}
    return params, row[1] or ""


def serpapi_stops(max_stops) -> str:
    # SerpApi google_flights: 0 any, 1 nonstop, 2 up to 1 stop, 3 up to 2 stops
    return "0" if max_stops is None else str(int(max_stops) + 1)


CABIN = {"economy": "1", "premium_economy": "2", "business": "3", "first": "4"}


# ------------------------------------------------------------------ plan
def build_plan(only: set[str] | None) -> list[Plan]:
    e = fw.env()
    plans: list[Plan] = []

    # SerpApi Google Flights
    p = Plan("serpapi", "serpapi_google_flights", "SerpApi Google Flights", "GET",
             "https://serpapi.com/search (engine=google_flights)", fw.is_set("SERPAPI_API_KEY"),
             "SERPAPI_API_KEY not set")
    if p.enabled:
        cached = None
        try:
            cached = recent_serpapi()
        except Exception as exc:
            p.note = f"cache lookup failed ({exc.__class__.__name__}); "
        if cached:
            params, sid = cached
            p.note += f"reuses a search from the last hour (search id {sid or '?'}): SerpApi should serve it from cache, unbilled"
            p.request = {"params": params, "cached_search_id": sid}
        else:
            w = first_watch()
            if w is None:
                p.enabled, p.reason = False, "no active watch in core.watchlist to build a query from"
            else:
                params = {"engine": "google_flights", "departure_id": ",".join(w["origins"]),
                          "arrival_id": w["destination"], "type": "2",
                          "outbound_date": w["window_start"].isoformat(), "currency": "BRL", "hl": "en", "gl": "br",
                          "stops": serpapi_stops(w["max_stops"]), "travel_class": CABIN.get(w["cabin"], "1")}
                p.note += (f"no search in the last hour to reuse; new search "
                           f"{params['departure_id']}->{params['arrival_id']} on {params['outbound_date']} (billed: 1 search)")
                p.request = {"params": params, "cached_search_id": ""}
    plans.append(p)

    # Travelpayouts
    p = Plan("travelpayouts", "travelpayouts", "Travelpayouts (Aviasales Data API)", "GET",
             "https://api.travelpayouts.com/aviasales/v3/grouped_prices", fw.is_set("TRAVELPAYOUTS_TOKEN"),
             "TRAVELPAYOUTS_TOKEN not set")
    if p.enabled:
        w = first_watch()
        if w is None:
            p.enabled, p.reason = False, "no active watch in core.watchlist to build a query from"
        else:
            params = {"origin": w["calendar_origin"], "destination": w["destination"],
                      "departure_at": w["window_start"].strftime("%Y-%m"), "group_by": "departure_at",
                      "currency": "brl", "market": "br", "direct": "false"}
            p.note = f"{params['origin']}->{params['destination']} {params['departure_at']} (cached-data API, free)"
            p.request = {"params": params}
    plans.append(p)

    # Duffel, test mode only
    tok = e.get("DUFFEL_ACCESS_TOKEN", "")
    p = Plan("duffel", "duffel", "Duffel (test mode)", "POST",
             "https://api.duffel.com/air/offer_requests?return_offers=true", False)
    if not truthy("ENABLE_DUFFEL"):
        p.reason = "ENABLE_DUFFEL is not true"
    elif not tok:
        p.reason = "DUFFEL_ACCESS_TOKEN not set"
    elif not tok.startswith("duffel_test_"):
        p.reason = "refused: DUFFEL_ACCESS_TOKEN is not a test token (duffel_test_...); live mode is never called"
    else:
        w = first_watch()
        if w is None:
            p.reason = "no active watch in core.watchlist to build a query from"
        else:
            p.enabled = True
            body = {"data": {"slices": [{"origin": w["calendar_origin"], "destination": w["destination"],
                                         "departure_date": w["window_start"].isoformat()}],
                             "passengers": [{"type": "adult"}], "cabin_class": w["cabin"],
                             "max_connections": 2 if w["max_stops"] is None else w["max_stops"]}}
            p.note = f"test token; {w['calendar_origin']}->{w['destination']} on {w['window_start']}, must return live_mode=false"
            p.request = {"body": body}
    plans.append(p)

    # AeroDataBox: the Collector has no client for it yet
    plans.append(Plan("aerodatabox", "aerodatabox", "AeroDataBox", "GET", "-", False,
                      "the Collector has no AeroDataBox client yet, so there is no request shape to prove"))

    # Advisor LLM
    provider = (e.get("LLM_PROVIDER") or "gemini").strip().lower()
    model = (e.get("LLM_MODEL") or "").strip()
    if provider == "anthropic":
        p = Plan("llm", "", "Advisor LLM (Anthropic)", "POST", "https://api.anthropic.com/v1/messages",
                 fw.is_set("ANTHROPIC_API_KEY"), "ANTHROPIC_API_KEY not set")
        if p.enabled and not model.startswith("claude-"):
            p.enabled, p.misconfigured, p.reason = False, True, f"LLM_MODEL must name a Claude model for LLM_PROVIDER=anthropic (got '{model or 'blank'}')"
    elif provider == "gemini":
        model = (model or "gemini-3.8-flash").removeprefix("models/")
        p = Plan("llm", "", "Advisor LLM (Gemini)", "POST",
                 f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                 fw.is_set("GEMINI_API_KEY"), "GEMINI_API_KEY not set")
        if p.enabled and not model.removeprefix("models/").startswith("gemini"):
            p.enabled, p.misconfigured, p.reason = False, True, f"LLM_MODEL must name a Gemini model for LLM_PROVIDER=gemini (got '{model}')"
    else:
        p = Plan("llm", "", f"Advisor LLM ({provider})", "POST", "-", False, f"unknown LLM_PROVIDER '{provider}'",
                 misconfigured=True)
    if p.enabled:
        p.note = f"model {model}; one short prompt (max 256 output tokens); no ops.quota_plan row, so not quota guarded"
        p.request = {"model": model, "provider": provider}
    plans.append(p)

    if only:
        plans = [x for x in plans if x.key in only]
    for x in plans:
        if x.source:
            x.quota_left = quota_left(x.source)
        if not x.enabled:
            x.count = 0
    return plans


def print_plan(plans: list[Plan]) -> None:
    print("Planned live calls (nothing has been called):")
    print(f"  {'source':<34} {'calls':>5}  {'quota left this month':<44} endpoint")
    for p in plans:
        print(fw.mask(f"  {p.label:<34} {p.count:>5}  {p.quota_left:<44} {p.method} {p.endpoint}"))
        print(fw.mask(f"  {'':<34} {'':>5}  {('-> ' + p.note) if p.enabled else ('SKIP: ' + p.reason)}"))
    total = sum(p.count for p in plans)
    print(f"  total: {total} call(s). Run again with --confirm to make them.")


# ------------------------------------------------------------------ HTTP
def http(method: str, url: str, headers: dict, body: dict | None = None) -> tuple[int, dict | None, str]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Accept": "application/json", **headers})
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            raw = r.read().decode("utf-8", "replace")
            status = r.status
    except urllib.error.HTTPError as err:
        raw, status = err.read().decode("utf-8", "replace"), err.code
    try:
        return status, json.loads(raw), ""
    except ValueError:
        return status, None, raw[:200]


def reserve(source: str) -> int | None:
    with fw.pg_connect(autocommit=True) as conn:
        return conn.execute("SELECT ops.reserve_quota(%s, 1, NULL, %s::uuid)", (source, RUN_ID)).fetchone()[0]


def settle(ledger_id: int, outcome: str) -> None:
    with fw.pg_connect(autocommit=True) as conn:
        conn.execute("SELECT ops.settle_quota(%s, %s)", (ledger_id, outcome))


def err_text(status: int, js, raw: str) -> str:
    if isinstance(js, dict):
        e = js.get("error") or js.get("errors") or js.get("message")
        return f"HTTP {status}: {json.dumps(e)[:200] if e else list(js)[:6]}"
    return f"HTTP {status}: {raw[:200]}"


# ------------------------------------------------------------------ calls (shape checks)
def call_serpapi(p: Plan) -> tuple[bool, str, str]:
    params = {**p.request["params"], "api_key": fw.env()["SERPAPI_API_KEY"]}
    status, js, raw = http("GET", "https://serpapi.com/search.json?" + urllib.parse.urlencode(params), {})
    if status != 200 or not isinstance(js, dict):
        return False, err_text(status, js, raw), "error"
    meta = js.get("search_metadata") or {}
    flights = (js.get("best_flights") or []) + (js.get("other_flights") or [])
    ok = meta.get("status") == "Success" and isinstance(js.get("best_flights", []), list) \
        and isinstance(js.get("other_flights", []), list)
    priced = [f for f in flights if isinstance(f.get("price"), (int, float)) and isinstance(f.get("flights"), list)]
    cached = bool(p.request.get("cached_search_id")) and meta.get("id") == p.request["cached_search_id"]
    ev = (f"HTTP 200, search_metadata.status={meta.get('status')}, {len(flights)} itineraries "
          f"({len(priced)} with numeric price and flights[]), served from cache={cached}")
    ok = ok and (not flights or len(priced) == len(flights))
    return ok, ev, ("cached" if cached else "success")


def call_travelpayouts(p: Plan) -> tuple[bool, str, str]:
    url = "https://api.travelpayouts.com/aviasales/v3/grouped_prices?" + urllib.parse.urlencode(p.request["params"])
    status, js, raw = http("GET", url, {"X-Access-Token": fw.env()["TRAVELPAYOUTS_TOKEN"]})
    if status != 200 or not isinstance(js, dict):
        return False, err_text(status, js, raw), "error"
    data = js.get("data")
    items = list(data.values()) if isinstance(data, dict) else []
    priced = [v for v in items if isinstance(v, dict) and isinstance(v.get("price"), (int, float))]
    ok = js.get("success") is True and isinstance(data, dict) and len(priced) == len(items)
    return ok, f"HTTP 200, success={js.get('success')}, {len(items)} departure days ({len(priced)} with numeric price), currency={js.get('currency')}", "success"


def call_duffel(p: Plan) -> tuple[bool, str, str]:
    url = "https://api.duffel.com/air/offer_requests?return_offers=true&supplier_timeout=20000"
    status, js, raw = http("POST", url, {"Duffel-Version": "v2",
                                         "Authorization": "Bearer " + fw.env()["DUFFEL_ACCESS_TOKEN"]},
                           p.request["body"])
    if status not in (200, 201) or not isinstance(js, dict):
        return False, err_text(status, js, raw), "error"
    data = js.get("data") or {}
    offers = data.get("offers")
    ok = data.get("live_mode") is False and isinstance(offers, list) and all("total_amount" in o for o in offers)
    return ok, f"HTTP {status}, live_mode={data.get('live_mode')}, {len(offers or [])} offers with total_amount", "success"


PROMPT = "Reply with the single word OK."


def call_llm(p: Plan) -> tuple[bool, str, str]:
    e, model = fw.env(), p.request["model"]
    if p.request["provider"] == "anthropic":
        status, js, raw = http("POST", "https://api.anthropic.com/v1/messages",
                               {"x-api-key": e["ANTHROPIC_API_KEY"], "anthropic-version": "2023-06-01"},
                               {"model": model, "max_tokens": 256, "messages": [{"role": "user", "content": PROMPT}]})
        if status != 200 or not isinstance(js, dict):
            return False, err_text(status, js, raw), "error"
        texts = [b.get("text", "") for b in js.get("content", []) if b.get("type") == "text"]
        ok = js.get("type") == "message" and js.get("stop_reason") in ("end_turn", "max_tokens") and any(texts)
        return ok, (f"HTTP 200, model={js.get('model')}, stop_reason={js.get('stop_reason')}, "
                    f"text blocks={len(texts)}, output_tokens={(js.get('usage') or {}).get('output_tokens')}"), "success"
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    status, js, raw = http("POST", url, {"x-goog-api-key": e["GEMINI_API_KEY"]},
                           {"contents": [{"role": "user", "parts": [{"text": PROMPT}]}],
                            "generationConfig": {"maxOutputTokens": 256}})
    if status != 200 or not isinstance(js, dict):
        return False, err_text(status, js, raw), "error"
    cands = js.get("candidates") or []
    parts = ((cands[0].get("content") or {}).get("parts") or []) if cands else []
    ok = bool(parts) and any(isinstance(x.get("text"), str) and x["text"].strip() for x in parts)
    return ok, f"HTTP 200, candidates={len(cands)}, finishReason={cands[0].get('finishReason') if cands else None}, modelVersion={js.get('modelVersion')}", "success"


CALLS = {"serpapi": call_serpapi, "travelpayouts": call_travelpayouts, "duffel": call_duffel, "llm": call_llm}


def run_live(p: Plan) -> fw.Result:
    name = f"live.{p.key}"
    if not p.enabled:
        return fw.FAIL(name, "config", p.reason) if p.misconfigured else fw.SKIP(name, p.reason)
    ledger = None
    if p.source:
        ledger = reserve(p.source)
        if ledger is None:
            return fw.FAIL(name, f"ops.reserve_quota('{p.source}', 1)", "refused: over budget or no budget row; no call made")
    outcome = "error"
    try:
        ok, ev, outcome = CALLS[p.key](p)
        return fw.check(name, ok, f"{p.method} {p.endpoint}", ev + (f"; quota ledger {ledger} -> {outcome}" if ledger else ""))
    except Exception:
        outcome = "error"
        raise
    finally:
        if ledger is not None:
            settle(ledger, outcome)


def dry_results(plans: list[Plan]) -> list[fw.Result]:
    out = []
    for p in plans:
        r = fw.SKIP(f"live.{p.key}", "dry run: planned, not called (use --confirm)" if p.enabled else p.reason)
        r.suite = SUITE
        out.append(r)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="FareWatch smoke-live-apis (dry run unless --confirm)")
    ap.add_argument("--confirm", action="store_true", help="make the planned live calls")
    ap.add_argument("--only", help="comma list of: serpapi,travelpayouts,duffel,aerodatabox,llm")
    ap.add_argument("--json", help="also write results to this JSON file")
    args = ap.parse_args(argv)
    only = {s.strip() for s in args.only.split(",")} if args.only else None
    print(f"== {SUITE}")
    plans = build_plan(only)
    print_plan(plans)
    if not args.confirm:
        results = dry_results(plans)
        for r in results:
            print(r.line())
    else:
        print(f"-- --confirm given: calling now (run_id {RUN_ID})")
        results = []
        for p in plans:
            for r in fw.run_check(fw.named(f"live.{p.key}")(lambda p=p: run_live(p)), SUITE):
                results.append(r)
                print(r.line(), flush=True)
    fw.print_counts(results)
    if args.json:
        fw.write_json(results, args.json)
    return 1 if any(r.status == "FAIL" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
