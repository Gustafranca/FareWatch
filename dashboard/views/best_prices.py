"""Best prices: the cheapest departure days right now, and how they sit against Google's typical range."""
import plotly.graph_objects as go
import streamlit as st

from fw.db import query
from fw.ui import DEST_COLOR, as_of, destination_filter, empty, header, money, style_fig

header("Best prices", "Cheapest one-way fares found in the latest search for each destination (any number of stops).")
dests = destination_filter("bp_dest")

latest = query("""
    WITH last AS (SELECT watch_id, max(fetched_date) AS fd FROM marts.fare_daily_min GROUP BY 1)
    SELECT f.destination, a.city, f.origin, f.departure_date, f.min_price::float8 AS min_price, f.base_currency,
           f.cheapest_airline_name, f.cheapest_stops, f.cheapest_duration_min, f.days_to_departure,
           f.cheapest_source, f.last_fetched_at
    FROM marts.fare_daily_min f JOIN last l ON l.watch_id = f.watch_id AND l.fd = f.fetched_date
    JOIN core.dim_airport a ON a.iata = f.destination""")
if not latest.empty:
    latest = latest[latest.destination.isin(dests)]

if latest.empty:
    empty("prices", "Prices appear after the Collector's first searches are normalized and dbt has run.")
    st.stop()

best = latest.sort_values("min_price").groupby("destination", as_index=False).first().sort_values("min_price")
st.subheader("Cheapest fare per destination")
fig = go.Figure(go.Bar(
    x=best.min_price, y=[f"{r.city} ({r.destination})" for r in best.itertuples()], orientation="h",
    marker=dict(color=[DEST_COLOR.get(d, "#257de0") for d in best.destination], cornerradius=4),
    text=[money(v, c) for v, c in zip(best.min_price, best.base_currency)], textposition="outside",
    customdata=best[["origin", "departure_date", "cheapest_airline_name", "cheapest_stops"]].astype(str),
    hovertemplate="%{y}<br>%{text} from %{customdata[0]}<br>departs %{customdata[1]}"
                  "<br>%{customdata[2]} · %{customdata[3]} stop(s)<extra></extra>"))
style_fig(fig, height=80 + 48 * len(best))
fig.update_yaxes(autorange="reversed", gridcolor="rgba(0,0,0,0)")
fig.update_xaxes(showgrid=True, gridcolor="#e6e6e6", title=f"One-way fare ({best.base_currency.iloc[0]})",
                 range=[0, best.min_price.max() * 1.18])  # room for the value labels
st.plotly_chart(fig, use_container_width=True, key="bp_bar")
as_of(latest.last_fetched_at.max())

st.subheader("Top 10 cheapest departure days")
top = latest.sort_values("min_price").head(10).copy()
top["fare"] = [money(v, c) for v, c in zip(top.min_price, top.base_currency)]
top["route"] = top.origin + " → " + top.destination
top["duration"] = (top.cheapest_duration_min.fillna(0) // 60).astype(int).astype(str) + "h" + \
    (top.cheapest_duration_min.fillna(0) % 60).astype(int).astype(str).str.zfill(2)
st.dataframe(top[["route", "city", "departure_date", "fare", "cheapest_airline_name", "cheapest_stops", "duration",
                  "days_to_departure", "cheapest_source"]].rename(columns={
                      "departure_date": "departs", "cheapest_airline_name": "airline", "cheapest_stops": "stops",
                      "days_to_departure": "days ahead", "cheapest_source": "source"}),
             hide_index=True, use_container_width=True)

st.subheader("Current price against Google's typical range")
rng = query("""
    WITH last AS (SELECT watch_id, max(fetched_date) fd FROM marts.below_typical_range GROUP BY 1)
    SELECT b.destination, b.departure_date, b.min_price::float8 min_price, b.typical_low::float8 typical_low,
           b.typical_high::float8 typical_high, b.price_level, b.is_below_typical, b.cheapest_origin
    FROM marts.below_typical_range b JOIN last l ON l.watch_id = b.watch_id AND l.fd = b.fetched_date""")
rng = rng[rng.destination.isin(dests)] if not rng.empty else rng
if rng.empty:
    empty("typical ranges", "Google reports a typical range with each tracked search; none is stored yet.")
else:
    rng = rng.sort_values("min_price").groupby("destination", as_index=False).first().sort_values("min_price")
    st.caption("Gray bar: Google's typical price range for that departure day. Dot: the cheapest fare now.")
    labels = [f"{r.destination} · {r.departure_date:%d %b}" for r in rng.itertuples()]
    fig2 = go.Figure()
    fig2.add_bar(x=rng.typical_high - rng.typical_low, base=rng.typical_low, y=labels, orientation="h",
                 marker=dict(color="#d9d9d9", cornerradius=4), name="Typical range",
                 customdata=rng[["typical_low", "typical_high"]],
                 hovertemplate="typical %{customdata[0]:,.0f}–%{customdata[1]:,.0f}<extra></extra>")
    fig2.add_scatter(x=rng.min_price, y=labels, mode="markers", name="Cheapest now",
                     marker=dict(size=13, color=[DEST_COLOR.get(d) for d in rng.destination],
                                 line=dict(color="#ffffff", width=2)),
                     hovertemplate="cheapest now %{x:,.0f}<extra></extra>")
    style_fig(fig2, height=80 + 48 * len(rng))
    fig2.update_layout(showlegend=False)
    fig2.update_yaxes(autorange="reversed")
    fig2.update_xaxes(showgrid=True, gridcolor="#e6e6e6", title="Fare (BRL)")
    st.plotly_chart(fig2, use_container_width=True, key="bp_range")
    below = rng[rng.is_below_typical]
    st.caption(f"{len(below)} of {len(rng)} destinations are below their typical range right now: "
               + (", ".join(below.destination) if len(below) else "none") + ".")
