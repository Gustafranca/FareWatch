"""Writes to the `scrape` schema (db/migrations/V006__scrape.sql). Nothing else is touched."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from .models import FareObservation, cheapest_per_slot
from .planner import Search


def hour_slot(moment: datetime) -> datetime:
    return moment.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)


class Database:
    def __init__(self, settings: dict[str, str]):
        self.conn = psycopg.connect(**settings, autocommit=True, connect_timeout=10)

    def close(self) -> None:
        self.conn.close()

    def start_run(self, run_id: UUID, host: str, headed: bool, sites: list[str]) -> None:
        self.conn.execute(
            "INSERT INTO scrape.run (run_id, host, headed, sites_attempted) VALUES (%s, %s, %s, %s)",
            (run_id, host, headed, sites))

    def finish_run(self, run_id: UUID, searches: int, saved: int, status: str, notes: dict) -> None:
        self.conn.execute(
            """UPDATE scrape.run SET finished_at = now(), searches_done = %s, observations_saved = %s,
                      status = %s, site_notes = %s WHERE run_id = %s""",
            (searches, saved, status, Jsonb(notes), run_id))

    def save_search(self, run_id: UUID, site: str, search: Search, url: str, http_status: int | None,
                    outcome: str, detail: str | None, observed_at: datetime) -> None:
        self.conn.execute(
            """INSERT INTO scrape.search (run_id, site, origin, destination, country, search_month, url,
                                          http_status, outcome, detail, observed_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (run_id, site, search.origin, search.destination, search.country, search.month, url,
             http_status, outcome, detail, observed_at))

    def save_fares(self, run_id: UUID, country: str, rows: list[FareObservation], captured_at: datetime) -> int:
        """Inserts the fares and returns how many are new. The same hour never gets a second row."""
        saved = 0
        with self.conn.transaction(), self.conn.cursor() as cur:
            for r in cheapest_per_slot(rows):
                cur.execute(
                    """INSERT INTO scrape.fare_observation
                           (observed_at, captured_at, run_id, site, origin_iata, destination_iata, destination_country,
                            departure_date, price_amount, currency, airline, stops, duration_min, is_calendar_min, quoted_at)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       ON CONFLICT DO NOTHING""",
                    (hour_slot(captured_at), captured_at, run_id, r.site, r.origin, r.destination, country,
                     r.departure_date, r.price, r.currency, r.airline, r.stops, r.duration_min, r.is_calendar_min,
                     r.quoted_at))
                saved += cur.rowcount
        return saved

    def status(self) -> dict[str, list[tuple]]:
        queries = {
            "runs": """SELECT started_at, status, array_to_string(sites_attempted, ','), searches_done, observations_saved
                         FROM scrape.run ORDER BY started_at DESC LIMIT 10""",
            "rows per site": """SELECT site, count(*), min(captured_at), max(captured_at)
                                  FROM scrape.fare_observation GROUP BY site ORDER BY site""",
            "last errors": """SELECT observed_at, site, origin || '-' || destination, outcome, detail
                                FROM scrape.search WHERE outcome <> 'ok' ORDER BY observed_at DESC LIMIT 10""",
        }
        return {name: self.conn.execute(sql).fetchall() for name, sql in queries.items()}
