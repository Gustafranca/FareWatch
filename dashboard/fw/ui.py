"""Shared look: palette (validated default slots), stamps, empty states, badges, filters."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from fw.db import query

TZ = ZoneInfo("America/Sao_Paulo")
# Categorical slots in fixed order (validated palette, light surface). Color follows the destination,
# never its rank, so filtering does not repaint the survivors.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
DEST_ORDER = ["LIS", "MAD", "FCO", "CDG", "PVG"]
DEST_COLOR = {d: SERIES[i] for i, d in enumerate(DEST_ORDER)}
# Diverging blue (cheaper) <-> red (pricier), gray midpoint at index 1.0.
DIVERGING = [[0.0, "#1757ac"], [0.25, "#6aabf1"], [0.5, "#efefef"], [0.75, "#f28b8c"], [1.0, "#b8292a"]]
TEXT_2 = "#666666"
GRID = "#e6e6e6"
# Status colors are reserved for states and always shown with an icon and a label.
REC_STYLE = {
    "BUY": ("#0aac23", "✅", "Buy now"),
    "WAIT": ("#f18a59", "⏳", "Wait"),
    "WATCH": ("#8a8a8a", "👀", "Watch"),
}
RUN_STATUS = {"success": "✅ success", "partial": "⚠️ partial", "failed": "❌ failed", "skipped": "⏭️ skipped",
              "running": "🔄 running"}


def money(v, cur="BRL") -> str:
    if v is None or pd.isna(v):
        return "—"
    return f"{cur} {float(v):,.0f}".replace(",", ".")


def as_of(ts, label="Data as of") -> None:
    """The 'data as of' stamp every chart carries."""
    if ts is None or pd.isna(ts):
        st.caption(f"{label}: no data yet")
        return
    t = pd.Timestamp(ts)
    if t.tzinfo is None:
        t = t.tz_localize("UTC")
    st.caption(f"{label}: {t.tz_convert(TZ):%d %b %Y, %H:%M} (São Paulo)")


def empty(what: str, hint: str) -> None:
    st.info(f"**No {what} yet.** {hint}", icon=":material/info:")


def style_fig(fig, height=360):
    fig.update_layout(height=height, margin=dict(l=8, r=8, t=36, b=8), plot_bgcolor="#ffffff",
                      paper_bgcolor="#ffffff", font=dict(color="#191919", size=13),
                      legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, title=None),
                      hoverlabel=dict(bgcolor="#ffffff", font_color="#191919"))
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickfont=dict(color=TEXT_2))
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickfont=dict(color=TEXT_2))
    return fig


@st.cache_data(ttl=300, show_spinner=False)
def watches() -> pd.DataFrame:
    return query("""SELECT w.watch_id, w.destination, a.city, array_to_string(w.origins, ', ') AS origins
                    FROM core.watchlist w JOIN core.dim_airport a ON a.iata = w.destination
                    WHERE w.active ORDER BY w.watch_id""")


def destination_filter(key: str) -> list[str]:
    """One filter row above the charts: the destinations to show (default: all)."""
    w = watches()
    if w.empty:
        return []
    labels = {r.destination: f"{r.destination} · {r.city}" for r in w.itertuples()}
    chosen = st.multiselect("Destinations", options=list(labels), default=list(labels),
                            format_func=labels.get, key=key)
    if not chosen:
        st.info("Pick at least one destination above to see its charts.", icon=":material/filter_alt:")
        st.stop()
    return chosen


def header(title: str, subtitle: str) -> None:
    st.title(title)
    st.caption(subtitle)


def now_local() -> str:
    return datetime.now(TZ).strftime("%d %b %Y, %H:%M")
