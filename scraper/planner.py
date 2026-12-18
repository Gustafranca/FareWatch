"""Chooses which searches a run makes. No state: the plan depends only on the clock and the config.

Countries take turns, so any 5 searches in a row cover all 5 countries. Inside a country, every
origin x airport pair is visited once per cycle, and the next cycle asks for the next month. The order
changes on every cycle, so that a route is not always searched at the same hour of the day. Each slot of
`slot_hours` starts where the previous one stopped, so two runs in the same slot repeat the same searches.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .config import Config

SAO_PAULO = ZoneInfo("America/Sao_Paulo")


@dataclass(frozen=True)
class Search:
    origin: str
    destination: str
    country: str
    month: date  # first day of the month


def months(today: date, count: int) -> list[date]:
    first = today.year * 12 + today.month - 1
    return [date(m // 12, m % 12 + 1, 1) for m in range(first, first + count)]


def plan(cfg: Config, now: datetime, count: int) -> list[Search]:
    slot = int(now.timestamp()) // (cfg.slot_hours * 3600)
    window = months(now.astimezone(SAO_PAULO).date(), cfg.months_ahead)
    countries = list(cfg.destinations.items())
    chosen = []
    for k in range(slot * count, slot * count + count):
        country, airports = countries[(k + slot) % len(countries)]  # a different country opens each run
        routes = [(o, d) for o in cfg.origins for d in airports]
        cycle, position = divmod(k // len(countries), len(routes))
        random.Random(f"{country}{cycle}").shuffle(routes)
        origin, destination = routes[position]
        chosen.append(Search(origin, destination, country, window[cycle % len(window)]))
    return list(dict.fromkeys(chosen))
