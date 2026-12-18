"""Types shared by the adapters, the runner and the database writer."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class FareObservation:
    site: str
    origin: str
    destination: str
    departure_date: date
    price: Decimal
    currency: str = "BRL"
    airline: str | None = None
    stops: int | None = None
    duration_min: int | None = None
    is_calendar_min: bool = False
    quoted_at: datetime | None = None  # when the site itself last saw this price


class SearchFailed(Exception):
    """A page that gave no fares. `outcome` is the value stored in scrape.search."""

    def __init__(self, outcome: str, detail: str, raw: str | None = None):
        super().__init__(detail)
        self.outcome = outcome  # empty | captcha | blocked | parse_error
        self.detail = detail
        self.raw = raw          # saved to data/failed/ when present


def cheapest_per_slot(rows: list[FareObservation]) -> list[FareObservation]:
    """One row per database key (site, route, departure date, view type): the lowest price."""
    best: dict[tuple, FareObservation] = {}
    for r in rows:
        key = (r.site, r.origin, r.destination, r.departure_date, r.is_calendar_min)
        if key not in best or r.price < best[key].price:
            best[key] = r
    return list(best.values())
