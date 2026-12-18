"""Planner, page checks, run status and dedupe key. No network and no database."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from scraper import config
from scraper.db import hour_slot
from scraper.models import FareObservation, cheapest_per_slot
from scraper.planner import months, plan
from scraper.runner import run_status
from scraper.sites.base import page_problem

CFG = config.load()
NOW = datetime(2026, 12, 18, 12, 30, tzinfo=timezone.utc)


def test_months_cross_the_year():
    assert months(date(2026, 11, 30), 3) == [date(2026, 11, 1), date(2026, 12, 1), date(2027, 1, 1)]


def test_five_searches_cover_the_five_countries():
    assert {s.country for s in plan(CFG, NOW, 5)} == {"PT", "ES", "FR", "IT", "CN"}


def test_same_slot_repeats_the_plan_and_the_next_slot_moves_on():
    first = plan(CFG, NOW, 30)
    assert plan(CFG, NOW + timedelta(minutes=20), 30) == first
    assert plan(CFG, NOW + timedelta(hours=CFG.slot_hours), 30) != first


def test_the_first_search_rotates_over_the_countries():
    # a site that stops after one search must not always get the same country
    first = [plan(CFG, NOW + timedelta(hours=i * CFG.slot_hours), 30)[0].country for i in range(5)]
    assert set(first) == set(CFG.destinations)


def test_rotation_visits_every_route_and_month():
    runs = [s for i in range(120) for s in plan(CFG, NOW + timedelta(hours=i * CFG.slot_hours), 30)]
    for country, airports in CFG.destinations.items():
        seen = [s for s in runs if s.country == country]
        assert {(s.origin, s.destination) for s in seen} == {(o, d) for o in CFG.origins for d in airports}
        assert len({s.month for s in seen}) >= CFG.months_ahead


def test_a_route_is_searched_at_every_slot_of_the_day():
    hours = {i % 6 for i in range(400) for s in plan(CFG, NOW + timedelta(hours=i * CFG.slot_hours), 30)
             if (s.origin, s.destination) == ("GRU", "PVG")}
    assert hours == set(range(6))


@pytest.mark.parametrize("url,status,text,outcome", [
    ("https://www.google.com/sorry/index?continue=x", 429, "", "captcha"),
    ("https://www.skyscanner.com.br/sttc/px/captcha-v2/index.html", 200, "Are you a person or a robot?", "captcha"),
    ("https://example.com/", 403, "Access denied", "blocked"),
])
def test_page_problem(url, status, text, outcome):
    assert page_problem(url, status, text)[0] == outcome


def test_a_normal_page_is_not_a_problem():
    assert page_problem("https://example.com/voos", 200, "Voos para Lisboa R$ 2.000") is None


def fare(price, **kw):
    return FareObservation("site", "GRU", "LIS", kw.pop("day", date(2027, 3, 1)), Decimal(price), **kw)


def test_one_row_per_key_keeps_the_lowest_price():
    rows = cheapest_per_slot([fare("300"), fare("200"), fare("250", is_calendar_min=True), fare("900", day=date(2027, 3, 2))])
    assert sorted(r.price for r in rows) == [Decimal("200"), Decimal("250"), Decimal("900")]


def test_hour_slot():
    assert hour_slot(datetime(2026, 12, 18, 12, 59, 59, 5, tzinfo=timezone.utc)) == datetime(2026, 12, 18, 12, tzinfo=timezone.utc)


def test_run_status():
    assert [run_status(3, 3), run_status(3, 1), run_status(2, 0), run_status(0, 0)] == ["success", "partial", "failed", "failed"]
