"""Kayak's public route pages (/voos/...), one way.

The page's HTML embeds a JSON with the 10 cheapest one-way fares its users found recently, over all
departure dates, each with airline, stops, duration and the time it was last seen. The `month` of the search
is not used. The page also has a calendar, but of round trips estimated by a model, so it is ignored.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from ..models import FareObservation, SearchFailed
from .base import Site

# Kayak reads the route from the codes at the end of each part and redirects to the full name.
URL = "https://www.kayak.com.br/voos/{origin}-{origin}/{destination}-{destination}"
DATA = re.compile(r'<script id="jsonData_R9DataStorage"[^>]*>(.*?)</script>', re.S)


def minutes(text: str | None) -> int | None:
    """"31h 20min" -> 1880"""
    match = re.fullmatch(r"(?:(\d+)h)?\s*(?:(\d+)min)?", text or "")
    return (int(match[1] or 0) * 60 + int(match[2] or 0)) or None if match else None


def parse(html: str, origin: str, destination: str, today: date) -> list[FareObservation]:
    data = json.loads(DATA.search(html)[1], parse_float=Decimal)
    deals = data["serverData"]["contentState"]["transportationDeals"]["cheapestPopularOneWayFlight"]["deals"]
    fares = []
    for d in deals:
        if "pickupDateIso" not in d:  # shown on the page as "Data inválida"
            continue
        departure = date.fromisoformat(d["pickupDateIso"])
        if (d["isRoundTrip"] or d["travellers"] != 1 or d["cabinClass"] != "economy" or d["price"]["currency"] != "BRL"
                or (d["originCode"], d["destinationCode"]) != (origin, destination) or departure < today):
            continue
        fares.append(FareObservation(
            site="kayak", origin=origin, destination=destination, departure_date=departure,
            price=Decimal(d["price"]["price"]), airline=d.get("providerName"), stops=d.get("leg1Stops"),
            duration_min=minutes(d.get("leg1Duration")), quoted_at=datetime.fromisoformat(d["lastUpdate"])))
    return fares


class Kayak(Site):
    name = "kayak"

    def search(self, origin: str, destination: str, month: date) -> list[FareObservation]:
        html = self.open(URL.format(origin=origin, destination=destination)).text()
        try:
            fares = parse(html, origin, destination, datetime.now(ZoneInfo("America/Sao_Paulo")).date())
        except (KeyError, TypeError, ValueError) as e:
            raise SearchFailed("parse_error", f"unexpected page format: {e!r}", html) from e
        if not fares:
            raise SearchFailed("empty", "the page lists no one-way fare for these airports")
        return fares
