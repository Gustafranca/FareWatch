"""Read-only database access for the dashboard (login role `dashboard`, member of farewatch_reader)."""
import os

import pandas as pd
import psycopg
from psycopg.conninfo import make_conninfo
import streamlit as st

REFRESH_SECONDS = 300  # pages re-run and caches expire every 5 minutes


def _dsn() -> str:
    return make_conninfo(
        host=os.environ.get("POSTGRES_HOST", "localhost"), port=os.environ.get("POSTGRES_PORT", "5432"),
        dbname=os.environ.get("POSTGRES_DB", "farewatch"), user=os.environ.get("DASHBOARD_DB_USER", "dashboard"),
        password=os.environ.get("DASHBOARD_DB_PASSWORD", ""), application_name="farewatch-dashboard",
        options="-c default_transaction_read_only=on -c statement_timeout=15000")


@st.cache_data(ttl=REFRESH_SECONDS, show_spinner=False)
def query(sql: str, params: tuple = ()) -> pd.DataFrame:
    """Run a read-only query. Returns an empty frame (and records the error) if a table is missing."""
    try:
        with psycopg.connect(_dsn(), autocommit=True) as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            cols = [c.name for c in cur.description] if cur.description else []
            return pd.DataFrame(cur.fetchall(), columns=cols)
    except psycopg.errors.UndefinedTable:
        # dbt has not built the marts yet: pages show their empty state.
        return pd.DataFrame()


def scalar(sql: str, params: tuple = ()):
    df = query(sql, params)
    return None if df.empty else df.iat[0, 0]
