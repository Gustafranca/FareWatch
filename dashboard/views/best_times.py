"""Best times: when to fly, how far ahead to buy, and which weekday and time of day to buy."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from fw.db import query
from fw.ui import DEST_COLOR, DIVERGING, as_of, destination_filter, empty, header, style_fig

header("Best times", "Price index = fare ÷ that route's average (1.00 = average, 0.90 = 10% cheaper).")
dests = destination_filter("bt_dest")
DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]

eff = query("""SELECT destination, departure_dow, departure_hour, n_quotes, avg_price_index::float8 avg_price_index
               FROM marts.dow_and_time_of_day_effects""")
stamp = query("SELECT max(fetched_at) FROM core.fact_fare_quote")
eff = eff[eff.destination.isin(dests)] if not eff.empty else eff

st.subheader("Departure weekday × hour")
if eff.empty:
    empty("departure-time patterns", "They need a few days of collected fares.")
else:
    eff["w"] = eff.avg_price_index * eff.n_quotes
    g = eff.groupby(["departure_dow", "departure_hour"], as_index=False)[["w", "n_quotes"]].sum()
    g["idx"] = g.w / g.n_quotes
    grid = g.pivot(index="departure_dow", columns="departure_hour", values="idx").reindex(
        index=range(1, 8), columns=range(24))
    n = g.pivot(index="departure_dow", columns="departure_hour", values="n_quotes").reindex(
        index=range(1, 8), columns=range(24))
    fig = go.Figure(go.Heatmap(
        z=grid.values, x=[f"{h:02d}h" for h in range(24)], y=DOW, colorscale=DIVERGING, zmid=1.0,
        xgap=2, ygap=2, customdata=n.values, colorbar=dict(title="index", thickness=12),
        hovertemplate="%{y} %{x}<br>price index %{z:.2f}<br>%{customdata} fares<extra></extra>",
        hoverongaps=False))
    style_fig(fig, height=360)
    fig.update_yaxes(autorange="reversed", gridcolor="rgba(0,0,0,0)")
    st.plotly_chart(fig, use_container_width=True, key="bt_heat")
    by_dow = g.groupby("departure_dow").apply(lambda x: x.w.sum() / x.n_quotes.sum(), include_groups=False)
    by_hour = g.assign(band=pd.cut(g.departure_hour, [-1, 5, 11, 17, 23],
                                   labels=["night (0–5h)", "morning (6–11h)", "afternoon (12–17h)", "evening (18–23h)"]))
    by_band = by_hour.groupby("band", observed=True).apply(lambda x: x.w.sum() / x.n_quotes.sum(), include_groups=False)
    c1, c2 = st.columns(2)
    c1.metric("Cheapest weekday to fly", DOW[int(by_dow.idxmin()) - 1], f"{(by_dow.min() - 1):+.1%} vs average",
              delta_color="inverse")
    c2.metric("Cheapest time of day", str(by_band.idxmin()), f"{(by_band.min() - 1):+.1%} vs average",
              delta_color="inverse")
    st.caption("Blue cells are cheaper than average, red cells pricier; empty cells had no flights. "
               "Weekdays are departure days (ISO: Monday first).")
as_of(stamp.iat[0, 0] if not stamp.empty else None)

st.subheader("How far ahead to buy")
lt = query("""SELECT destination, bucket_start, avg_price_index::float8 avg_price_index, n_obs,
                     best_window_days_min, best_window_days_max
              FROM marts.lead_time_curve""")
lt = lt[lt.destination.isin(dests)] if not lt.empty else lt
if lt.empty:
    empty("lead-time curve", "It needs fares observed at several distances from departure.")
else:
    curve = lt.groupby(["destination", "bucket_start"], as_index=False).agg(
        idx=("avg_price_index", "mean"), n=("n_obs", "sum"),
        wmin=("best_window_days_min", "first"), wmax=("best_window_days_max", "first"))
    fig2 = go.Figure()
    for d in [x for x in DEST_COLOR if x in set(curve.destination)]:
        c = curve[curve.destination == d].sort_values("bucket_start")
        fig2.add_scatter(x=c.bucket_start, y=c.idx, mode="lines+markers", name=d,
                         line=dict(color=DEST_COLOR[d], width=2), marker=dict(size=8),
                         customdata=c.n, hovertemplate=f"{d}: %{{x}} days ahead<br>index %{{y:.2f}}"
                                                       "<br>%{customdata} observations<extra></extra>")
    focus = st.selectbox("Shade the best buying window for", sorted(curve.destination.unique()), key="bt_focus")
    w = curve[curve.destination == focus].iloc[0]
    if pd.notna(w.wmin) and pd.notna(w.wmax):
        fig2.add_vrect(x0=w.wmin, x1=w.wmax, fillcolor=DEST_COLOR.get(focus, "#257de0"), opacity=0.12,
                       line_width=0, layer="below", annotation_text=f"{focus} best window {int(w.wmin)}–{int(w.wmax)} days",
                       annotation_position="top left")
    fig2.add_hline(y=1.0, line=dict(color="#999999", width=1, dash="dot"))
    style_fig(fig2, height=400)
    fig2.update_xaxes(title="Days before departure", autorange="reversed")
    fig2.update_yaxes(title="Price index")
    st.plotly_chart(fig2, use_container_width=True, key="bt_lead")
    st.caption("Read right to left: far from departure on the right, the flight date on the left. "
               "The curve mixes FareWatch's own searches, the weekly price calendar and Google's price history for the same dates. "
               "The best window is the cheapest 7-day stretch with at least 3 observations.")

st.subheader("Weekday and time of day to buy")
# Weeks of data before a pattern is worth acting on: below this the charts are labelled preliminary.
DOW_WEEKS, HOUR_WEEKS = 8, 12
panel = query("""SELECT w.destination, p.departure_date, count(DISTINCT q.fetched_at) AS searches,
                        min(q.fetched_at) AS first_at, max(q.fetched_at) AS last_at
                 FROM core.study_panel p JOIN core.watchlist w USING (watch_id)
                 LEFT JOIN core.fact_fare_quote q ON q.watch_id = p.watch_id AND q.departure_date = p.departure_date
                      AND q.source = 'serpapi_google_flights' AND NOT q.is_test
                 GROUP BY 1, 2 ORDER BY 1, 2""")
panel = panel[panel.destination.isin(dests)] if not panel.empty else panel
timing = query("""SELECT destination, purchase_dow, purchase_time_of_day, n_searches,
                         avg_price_index::float8 avg_price_index FROM marts.purchase_timing_effects""")
timing = timing[timing.destination.isin(dests)] if not timing.empty else timing
last_search = panel.last_at.max() if not panel.empty else None
if panel.empty:
    empty("study dates", "One departure day per destination is picked after the first price calendar arrives.")
else:
    n_searches = int(panel.searches.sum())
    weeks = 0.0 if pd.isna(last_search) else (last_search - panel.first_at.min()).days / 7
    c1, c2 = st.columns(2)
    c1.metric("Searches so far", n_searches)
    c2.metric("Weeks of data", f"{weeks:.1f}")
    if timing.empty:
        empty("buying pattern", "Each destination needs at least 7 daily searches of its study date.")
    else:
        timing["w"] = timing.avg_price_index * timing.n_searches

        def effect(col, order, labels, title, weeks_needed, key):
            g = timing.groupby(col)[["w", "n_searches"]].sum().reindex(order).dropna()
            pct = (g.w / g.n_searches - 1) * 100
            f = go.Figure(go.Bar(x=[labels[i] for i in g.index], y=pct, customdata=g.n_searches,
                                 marker_color=["#257de0" if v <= 0 else "#ec4647" for v in pct],
                                 hovertemplate="%{x}<br>%{y:+.1f}% vs usual<br>%{customdata} searches<extra></extra>"))
            style_fig(f, height=300)
            f.update_layout(title=title)
            f.update_yaxes(title="% vs usual", ticksuffix="%")
            st.plotly_chart(f, use_container_width=True, key=key)
            if weeks < weeks_needed:
                st.caption(f"⚠️ Preliminary: {weeks:.1f} of {weeks_needed} weeks collected.")

        left, right = st.columns(2)
        with left:
            effect("purchase_dow", range(1, 8), dict(enumerate(DOW, 1)), "Day of purchase", DOW_WEEKS, "bt_buy_dow")
        with right:
            bands = ["night", "morning", "afternoon", "evening"]
            effect("purchase_time_of_day", bands, {b: b for b in bands}, "Time of purchase", HOUR_WEEKS, "bt_buy_hour")
    studied = ", ".join(f"{r.destination} {r.departure_date:%d %b %Y}" for r in panel.itertuples())
    st.caption(f"Same flight date searched once a day at a rotating hour (8h, 12h, 17h, 21h). Study dates: {studied}. "
               "Blue is cheaper than usual, red pricier.")
as_of(last_search)
