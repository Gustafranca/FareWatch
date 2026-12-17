---
name: smoke-live-apis
description: Use only when asked to prove FareWatch's real API keys work — plans one live call per enabled source (SerpApi, Travelpayouts, Duffel test mode, Advisor LLM) and calls only with --confirm.
---

# smoke-live-apis

Opt-in check that each enabled external source accepts our key and still answers in the
shape the Collector and Advisor expect. It is the only place in the validation layer that
may call a paid or rate-limited API.

## Run

```bash
python3 .claude/skills/smoke-live-apis/check.py                 # dry run: prints the plan, calls nothing
python3 .claude/skills/smoke-live-apis/check.py --confirm       # makes the planned calls
python3 .claude/skills/smoke-live-apis/check.py --only serpapi,llm --confirm
make test-live CONFIRM=yes                                      # same checks through pytest
```

**Never pass `--confirm` without the user's explicit go, naming the sources and the number of calls.**
Run the dry run first and show its plan.

## What it does

| source | enabled when | call | shape that must hold |
|---|---|---|---|
| SerpApi Google Flights | `SERPAPI_API_KEY` set | 1 `GET /search.json`, engine `google_flights`. Reuses the params of a search fetched in the last hour (SerpApi cache, unbilled), else builds one from the first active watch | `search_metadata.status = Success`; every itinerary in `best_flights`/`other_flights` has a numeric `price` and a `flights[]` |
| Travelpayouts | `TRAVELPAYOUTS_TOKEN` set | 1 `GET /aviasales/v3/grouped_prices` | `success = true`; `data` is an object of days with numeric `price` |
| Duffel | `ENABLE_DUFFEL=true` and a `duffel_test_` token | 1 `POST /air/offer_requests` | `data.live_mode = false`; `offers[]` each with `total_amount`. A live token is refused |
| AeroDataBox | never | none | SKIP: the Collector has no client for it yet |
| Advisor LLM | key for `LLM_PROVIDER` set (gemini default, or anthropic) | 1 short prompt, max 256 output tokens | Gemini: a candidate with text. Anthropic: `type = message`, a text block. A model that doesn't match the provider is a FAIL |

## Quota

The plan shows quota left this month from `ops.quota_plan` / `ops.quota_budget`
(`monthly_limit - reserve - used`). Under `--confirm`, each quota-tracked call first runs
`ops.reserve_quota(source, 1, NULL, run_id)`; NULL means over budget and the call is not made
(FAIL). After the call it runs `ops.settle_quota`: `success`, `cached` (SerpApi returned the
same search id, refunded) or `error` (refunded). The LLM has no `ops.quota_plan` row, so its
one call is not quota guarded; the plan says so.

## Output

One PASS/FAIL/SKIP line per source with HTTP status and the shape facts as evidence. Keys
never appear (masked). Exit 1 on any FAIL. `--json FILE` writes the results.
