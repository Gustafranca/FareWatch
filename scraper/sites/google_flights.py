"""Google Flights: fills the one-way form on the home page and reads the prices of the date picker.

Not proven. On 2026-12-18 the form worked, but the calendar request (GetCalendarPicker) was answered with
an internal error instead of prices, and after a few visits Google showed a CAPTCHA. `parse` therefore
accepts one strict shape of a successful answer, which could not be checked against a real one; anything
else is a parse_error with the raw answer saved in data/failed/.
"""
from __future__ import annotations

import json
import re
from datetime import date
from decimal import Decimal

from playwright.sync_api import TimeoutError as PlaywrightTimeout

from ..models import FareObservation, SearchFailed
from .base import Site

URL = "https://www.google.com/travel/flights?hl=pt-BR&gl=BR&curr=BRL"


def parse(body: str, origin: str, destination: str) -> list[FareObservation]:
    rows = [json.loads(line) for line in body.splitlines() if line.startswith("[[")]
    answer = next(r for line in rows for r in line if r[0] == "wrb.fr")
    if answer[2] is None:
        raise SearchFailed("blocked", f"Google answered the price calendar with error {answer[5][0]}")
    fares = []
    for entry in json.loads(answer[2], parse_float=Decimal)[-1]:
        day, _, price = entry[0], entry[1], entry[2]
        if price:
            fares.append(FareObservation(site="google_flights", origin=origin, destination=destination,
                                         departure_date=date.fromisoformat(day), price=Decimal(price[0][1]),
                                         is_calendar_min=True))
    return fares


class GoogleFlights(Site):
    name = "google_flights"

    def search(self, origin: str, destination: str, month: date) -> list[FareObservation]:
        self.open(URL)
        page = self.page
        try:
            page.get_by_role("combobox").first.click(timeout=15000)
            page.get_by_role("option", name="S\u00f3 ida").click(timeout=15000)
            for label, code in (("De onde?", origin), ("Para onde?", destination)):
                page.get_by_role("combobox", name=label).first.click(timeout=15000)
                page.keyboard.press("Control+a")
                page.keyboard.type(code, delay=120)
                page.get_by_role("option").filter(has_text=re.compile(rf"{code}\b")).first.click(timeout=15000)
            with page.expect_response(lambda r: "GetCalendarPicker" in r.url, timeout=self.timeout_ms) as answer:
                page.get_by_role("textbox", name="Partida").first.click(timeout=15000)
            body = answer.value.text()
        except PlaywrightTimeout as e:
            self.check()
            raise SearchFailed("parse_error", str(e).splitlines()[0], page.content()) from e
        try:
            fares = parse(body, origin, destination)
        except (StopIteration, KeyError, TypeError, ValueError, IndexError, ArithmeticError) as e:
            raise SearchFailed("parse_error", f"unexpected calendar format: {e!r}", body) from e
        if not fares:
            raise SearchFailed("empty", "the calendar has no prices for this route")
        return fares
