"""Dedupe against the real database. Every write is rolled back, so no test row is ever stored.

Skipped when the stack is not running (`make up`).
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest

from scraper import config
from scraper.db import Database
from scraper.models import FareObservation


@pytest.fixture
def db():
    try:
        database = Database(config.database_settings())
    except (RuntimeError, psycopg.OperationalError) as e:
        pytest.skip(f"database not available: {e}")
    with database.conn.transaction(force_rollback=True):
        yield database
    database.close()


def test_same_hour_adds_no_rows_and_the_next_hour_does(db):
    run_id = uuid4()
    db.start_run(run_id, "test", False, ["test"])
    rows = [FareObservation("test", "GRU", "LIS", date(2027, 3, d), Decimal("2000"), is_calendar_min=True) for d in (1, 2)]
    moment = datetime(2026, 12, 18, 12, 5, tzinfo=timezone.utc)
    assert db.save_fares(run_id, "PT", rows, moment) == 2
    assert db.save_fares(run_id, "PT", rows, moment + timedelta(minutes=50)) == 0
    assert db.save_fares(run_id, "PT", rows, moment + timedelta(hours=1)) == 2


def test_generated_columns_use_sao_paulo_time(db):
    run_id = uuid4()
    db.start_run(run_id, "test", False, ["test"])
    # 01:30 UTC on Friday 18 Dec is 22:30 on Thursday 17 Dec in Sao Paulo
    db.save_fares(run_id, "PT", [FareObservation("test", "GRU", "LIS", date(2026, 12, 27), Decimal("2000"))],
                  datetime(2026, 12, 18, 1, 30, tzinfo=timezone.utc))
    row = db.conn.execute("SELECT observed_dow, observed_hour, lead_time_days FROM scrape.fare_observation WHERE run_id = %s",
                          (run_id,)).fetchone()
    assert row == (4, 22, 10)
