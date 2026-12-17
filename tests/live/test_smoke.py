"""Live smoke tests: one real call per enabled source, via the smoke-live-apis skill.

Excluded by default (marker `live`). Run only with `make test-live CONFIRM=yes`, which sets
FW_LIVE_CONFIRM=yes; without it every test is skipped before any call is made.
"""
import os

import pytest

import fwcheck as fw

SMOKE = fw.load_skill("smoke-live-apis")
KEYS = ["serpapi", "travelpayouts", "duffel", "aerodatabox", "llm"]


@pytest.fixture(scope="module")
def plans():
    if os.environ.get("FW_LIVE_CONFIRM") != "yes":
        pytest.skip("live calls need FW_LIVE_CONFIRM=yes (make test-live CONFIRM=yes)")
    plans = {p.key: p for p in SMOKE.build_plan(None)}
    SMOKE.print_plan(list(plans.values()))
    return plans


@pytest.mark.parametrize("key", KEYS)
def test_live_source(plans, key):
    p = plans[key]
    r = fw.run_check(fw.named(f"live.{key}")(lambda: SMOKE.run_live(p)), SMOKE.SUITE)[0]
    if r.status == "SKIP":
        pytest.skip(r.evidence)
    assert r.status == "PASS", r.line()
