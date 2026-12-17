"""Unit tests for smoke-live-apis' response-shape checks. No network: `http` is replaced."""
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "scripts" / "validation"))
import fwcheck as fw  # noqa: E402

SMOKE = fw.load_skill("smoke-live-apis")


def plan(key, request):
    return SMOKE.Plan(key, "", key, "GET", "-", True, request=request)


@pytest.fixture
def fake_http(monkeypatch):
    calls = []

    def install(status, body):
        def http(method, url, headers, body_=None):
            calls.append((method, url, headers, body_))
            return status, body, ""
        monkeypatch.setattr(SMOKE, "http", http)
        return calls
    monkeypatch.setattr(fw, "_ENV", {"SERPAPI_API_KEY": "k_serp_secret", "TRAVELPAYOUTS_TOKEN": "k_tp_secret",
                                     "DUFFEL_ACCESS_TOKEN": "duffel_test_secret", "GEMINI_API_KEY": "k_gem_secret",
                                     "ANTHROPIC_API_KEY": "k_ant_secret"})
    return install


def test_serpapi_ok_and_cached(fake_http):
    fake_http(200, {"search_metadata": {"id": "abc", "status": "Success"},
                    "best_flights": [{"price": 4100, "flights": [{}]}], "other_flights": []})
    ok, ev, outcome = SMOKE.call_serpapi(plan("serpapi", {"params": {"engine": "google_flights"}, "cached_search_id": "abc"}))
    assert ok and outcome == "cached" and "served from cache=True" in ev


def test_serpapi_price_not_numeric_fails(fake_http):
    fake_http(200, {"search_metadata": {"id": "n", "status": "Success"},
                    "best_flights": [{"price": "4100", "flights": [{}]}]})
    ok, _, outcome = SMOKE.call_serpapi(plan("serpapi", {"params": {}, "cached_search_id": ""}))
    assert not ok and outcome == "success"


def test_serpapi_http_error_is_refunded(fake_http):
    fake_http(401, {"error": "Invalid API key"})
    ok, ev, outcome = SMOKE.call_serpapi(plan("serpapi", {"params": {}, "cached_search_id": ""}))
    assert not ok and outcome == "error" and "401" in ev


def test_travelpayouts(fake_http):
    calls = fake_http(200, {"success": True, "currency": "brl", "data": {"2027-08-03": {"price": 3900}}})
    ok, _, _ = SMOKE.call_travelpayouts(plan("travelpayouts", {"params": {"origin": "GRU"}}))
    assert ok and calls[0][2]["X-Access-Token"] == "k_tp_secret"


def test_duffel_live_mode_true_fails(fake_http):
    fake_http(201, {"data": {"live_mode": True, "offers": []}})
    ok, _, _ = SMOKE.call_duffel(plan("duffel", {"body": {}}))
    assert not ok


def test_gemini_and_anthropic(fake_http):
    fake_http(200, {"candidates": [{"content": {"parts": [{"text": "OK"}]}, "finishReason": "STOP"}]})
    assert SMOKE.call_llm(plan("llm", {"model": "gemini-3.8-flash", "provider": "gemini"}))[0]
    calls = fake_http(200, {"type": "message", "stop_reason": "end_turn", "content": [{"type": "text", "text": "OK"}]})
    assert SMOKE.call_llm(plan("llm", {"model": "claude-haiku-5-5", "provider": "anthropic"}))[0]
    assert calls[-1][2]["anthropic-version"] == "2023-06-01"


def test_secrets_masked_in_result_line(fake_http):
    r = fw.FAIL("live.x", "GET https://serpapi.com/search.json?api_key=k_serp_secret", "boom")
    assert "k_serp_secret" not in r.line()
