"""Skyscanner month view, one way. One page carries the lowest price of every day for about 12 months.

The page loads two JSON files:
- pricecalendar: {"flights": {"days": [{"day": "2027-03-01", "price": 2168.41}, ...]}}, the whole year;
- monthviewservice: the month on screen, with direct and indirect prices, airline and quote time.
Skyscanner shows a CAPTCHA to headless browsers: use --headed.
"""
from __future__ import annotations

import json
import time
from datetime import date, datetime, timezone
from decimal import Decimal

from playwright.sync_api import Response

from ..models import FareObservation, SearchFailed
from .base import Site

URL = ("https://www.skyscanner.com.br/transporte/passagens-aereas/{origin}/{destination}/"
       "?adultsv2=1&cabinclass=economy&rtn=0&oym={month:%y%m}&currency=BRL&locale=pt-BR&market=BR")


def parse_month(month_json: str) -> dict[date, dict]:
    """Airline, stops and quote time of the cheapest option of each day of the month on screen.

    Traces look like "{bl}:202612180427*I*GRU*LIS*20270301*zupp*G3": quote time (UTC), D(irect) or
    I(ndirect), route, departure date, seller, airline.
    """
    data = json.loads(month_json)
    details = {}
    for number, cell in enumerate(data["PriceGrids"]["Grid"][0], 1):
        options = [(cell[kind]["Price"], kind, cell[kind].get("TraceRefs")) for kind in ("Direct", "Indirect") if kind in cell]
        if not options:
            continue
        _, kind, refs = min(options, key=lambda o: o[0])
        info = {"stops": 0 if kind == "Direct" else None}  # "indirect" does not say how many stops
        if refs:
            fields = data["Traces"][refs[0]].rsplit(":", 1)[1].split("*")
            info["quoted_at"] = datetime.strptime(fields[0], "%Y%m%d%H%M").replace(tzinfo=timezone.utc)
            info["airline"] = fields[-1] or None
        details[date.fromisoformat(f"{data['Outbound']}-{number:02d}")] = info
    return details


def parse(year_json: str, month_json: str | None, origin: str, destination: str) -> list[FareObservation]:
    details = parse_month(month_json) if month_json else {}
    return [
        FareObservation(site="skyscanner", origin=origin, destination=destination, departure_date=day,
                        price=Decimal(str(entry["price"])), is_calendar_min=True, **details.get(day, {}))
        for entry in json.loads(year_json, parse_float=Decimal)["flights"]["days"] if entry.get("price")
        for day in [date.fromisoformat(entry["day"])]
    ]


class Skyscanner(Site):
    name = "skyscanner"

    def search(self, origin: str, destination: str, month: date) -> list[FareObservation]:
        found: dict[str, Response] = {}

        def capture(response: Response) -> None:
            path = response.url.split("?")[0]
            if path.endswith("/pricecalendar"):
                found["year"] = response
            elif "/monthviewservice/" in path and "/calendar/" in path:
                found["month"] = response

        self.page.on("response", capture)
        try:
            self.open(URL.format(origin=origin.lower(), destination=destination.lower(), month=month))
            deadline = time.monotonic() + self.timeout_ms / 1000
            while len(found) < 2 and time.monotonic() < deadline:
                self.page.wait_for_timeout(250)
            self.check()
            if "year" not in found:
                raise SearchFailed("parse_error", "the page did not load its price calendar", self.page.content())
            if '"BRL"' not in (found["year"].request.post_data or ""):
                raise SearchFailed("parse_error", "the price calendar is not in BRL")
            year_json = found["year"].text()
            try:
                fares = parse(year_json, found["month"].text() if "month" in found else None, origin, destination)
            except (KeyError, TypeError, ValueError, IndexError) as e:
                raise SearchFailed("parse_error", f"unexpected calendar format: {e!r}", year_json) from e
        finally:
            self.page.remove_listener("response", capture)
        if not fares:
            raise SearchFailed("empty", "the calendar has no prices for this route")
        return fares
