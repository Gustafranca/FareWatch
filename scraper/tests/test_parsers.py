"""Parsers against real answers captured on 2026-12-18 (cut down to the fields the parsers read)."""
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from scraper.models import SearchFailed
from scraper.sites import google_flights, kayak, skyscanner

FIXTURES = Path(__file__).parent / "fixtures"


def read(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def test_skyscanner_year_and_month():
    fares = {f.departure_date: f for f in skyscanner.parse(
        read("skyscanner_year_GRU_LIS.json"), read("skyscanner_month_GRU_LIS_2027-03.json"), "GRU", "LIS")}
    assert len(fares) > 300
    assert min(fares) == date(2026, 12, 18)
    march_1 = fares[date(2027, 3, 1)]
    assert march_1.price == Decimal("2168.41")
    assert (march_1.airline, march_1.stops) == ("G3", None)  # indirect: the number of stops is not given
    assert march_1.quoted_at == datetime(2026, 12, 18, 4, 27, tzinfo=timezone.utc)
    assert march_1.is_calendar_min and march_1.currency == "BRL"
    assert fares[date(2027, 5, 1)].airline is None  # outside the month on screen


def test_skyscanner_direct_flight_has_zero_stops():
    month = '{"Outbound": "2027-03", "Traces": {"1": "{bl}:202612181001*D*GRU*LIS*20270301*skyp*TP"}, ' \
            '"PriceGrids": {"Grid": [[{"Direct": {"Price": 100.0, "TraceRefs": ["1"]}, "Indirect": {"Price": 200.0}}, {}]]}}'
    details = skyscanner.parse_month(month)
    assert list(details) == [date(2027, 3, 1)]
    assert (details[date(2027, 3, 1)]["stops"], details[date(2027, 3, 1)]["airline"]) == (0, "TP")


def test_kayak_keeps_one_way_fares_for_one_adult():
    fares = kayak.parse(read("kayak_GRU_LIS.html"), "GRU", "LIS", date(2026, 12, 18))
    assert len(fares) == 7  # 10 on the page, 3 of them searched for more than one traveller
    cheapest = min(fares, key=lambda f: f.price)
    assert cheapest.price == Decimal("1888.76")
    assert cheapest.departure_date == date(2027, 4, 13)
    assert (cheapest.stops, cheapest.duration_min) == (1, 22 * 60)
    assert cheapest.quoted_at == datetime(2026, 12, 17, 3, 5, 6, 296000, tzinfo=timezone.utc)
    assert not cheapest.is_calendar_min


def test_kayak_drops_other_airports_and_past_dates():
    html = read("kayak_GRU_LIS.html")
    assert kayak.parse(html, "VCP", "LIS", date(2026, 12, 18)) == []
    assert kayak.parse(html, "GRU", "LIS", date(2028, 1, 1)) == []


def test_kayak_skips_a_fare_without_a_date():
    html = read("kayak_GRU_LIS.html").replace('"pickupDateIso": "2027-04-13", ', "")
    assert len(kayak.parse(html, "GRU", "LIS", date(2026, 12, 18))) == 6


@pytest.mark.parametrize("text,expected", [("31h 20min", 1880), ("9h", 540), ("45min", 45), ("", None), (None, None), ("?", None)])
def test_minutes(text, expected):
    assert kayak.minutes(text) == expected


def test_google_error_answer_is_reported_as_blocked():
    with pytest.raises(SearchFailed) as e:
        google_flights.parse(read("google_calendar_error.txt"), "GRU", "LIS")
    assert e.value.outcome == "blocked"
    assert "13" in e.value.detail
