"""Trends: how the cheapest fare for one departure day has moved, and recent price drops."""
import plotly.graph_objects as go
import streamlit as st

from fw.db import query
from fw.ui import DEST_COLOR, as_of, destination_filter, empty, header, money, style_fig, watches

header("Trends", "Daily cheapest fare from FareWatch's live Google Flights searches, next to Google's own price history.")
# Live searches only: Travelpayouts returns cached prices from other people's searches, which are used for
# finding cheap days, not for tracking a price over time.
LIVE = """SELECT q.watch_id, w.destination, q.departure_date,
                 (q.fetched_at AT TIME ZONE 'America/Sao_Paulo')::date AS fetched_date,
                 min(q.price_base)::float8 AS min_price, max(q.fetched_at) AS at
          FROM core.fact_fare_quote q JOIN core.watchlist w USING (watch_id)
          WHERE q.source = 'serpapi_google_flights' AND NOT q.is_test
          GROUP BY 1, 2, 3, 4"""

st.subheader("Cheapest fare per destination, by search day")
dests = destination_filter("tr_dest")
daily = query(f"SELECT destination, fetched_date, min(min_price) AS min_price, max(at) AS at FROM ({LIVE}) x GROUP BY 1, 2")
daily = daily[daily.destination.isin(dests)] if not daily.empty else daily
if daily.empty:
    empty("price history", "It builds up as the Collector searches each day.")
else:
    fig = go.Figure()
    for d in [x for x in DEST_COLOR if x in set(daily.destination)]:
        s = daily[daily.destination == d].sort_values("fetched_date")
        fig.add_scatter(x=s.fetched_date, y=s.min_price, mode="lines", name=d,
                        line=dict(color=DEST_COLOR[d], width=2),
                        hovertemplate=f"{d} · %{{x|%d %b}}<br>cheapest %{{y:,.0f}}<extra></extra>")
    style_fig(fig, height=380)
    fig.update_yaxes(title="Cheapest one-way fare (BRL)")
    fig.update_layout(hovermode="x unified")
    st.plotly_chart(fig, use_container_width=True, key="tr_all")
    as_of(daily["at"].max())

st.subheader("One departure day in detail")
w = watches()
if w.empty:
    empty("watches", "Seed the watchlist with `make seed`.")
    st.stop()
c1, c2 = st.columns(2)
labels = {r.watch_id: f"{r.destination} · {r.city}" for r in w.itertuples()}
watch_id = c1.selectbox("Destination", list(labels), format_func=labels.get, key="tr_watch")
days = query(f"""SELECT departure_date, min(min_price) p FROM ({LIVE}) x
                WHERE watch_id = %s AND fetched_date = (SELECT max(fetched_date) FROM ({LIVE}) y WHERE y.watch_id = %s)
                GROUP BY 1 ORDER BY 2""", (int(watch_id), int(watch_id)))
if days.empty:
    empty("departure days for this destination", "The calendar search has not found any yet.")
    st.stop()
dep = c2.selectbox("Departure day (cheapest first)", list(days.departure_date),
                   format_func=lambda d: f"{d:%a %d %b %Y} · {money(days.set_index('departure_date').p[d])}",
                   key="tr_day")
ours = query("""SELECT DISTINCT ON (fetched_date) fetched_date, min_price, cheapest_origin, cheapest_airline_name
                FROM (SELECT (fetched_at AT TIME ZONE 'America/Sao_Paulo')::date AS fetched_date, price_base::float8 AS min_price,
                             r.origin AS cheapest_origin, coalesce(a.name, q.airline_iata) AS cheapest_airline_name
                      FROM core.fact_fare_quote q JOIN core.dim_route r USING (route_id)
                      LEFT JOIN core.dim_airline a ON a.iata = q.airline_iata
                      WHERE q.watch_id = %s AND q.departure_date = %s
                        AND q.source = 'serpapi_google_flights' AND NOT q.is_test) x
                ORDER BY fetched_date, min_price""", (int(watch_id), dep))
google = query("""SELECT observed_at, price_base::float8 price FROM core.fact_price_history_point
                  WHERE watch_id = %s AND departure_date = %s ORDER BY 1""", (int(watch_id), dep))
typ = query("""SELECT typical_low::float8 lo, typical_high::float8 hi FROM core.fact_price_insight
               WHERE watch_id = %s AND departure_date = %s ORDER BY fetched_at DESC LIMIT 1""", (int(watch_id), dep))
dest = w.set_index("watch_id").destination[watch_id]
fig2 = go.Figure()
if not typ.empty and typ.lo.notna().all():
    fig2.add_hrect(y0=typ.lo.iat[0], y1=typ.hi.iat[0], fillcolor="#d9d9d9", opacity=0.45, line_width=0, layer="below",
                   annotation_text="Google's typical range", annotation_position="top left")
if not google.empty:
    fig2.add_scatter(x=google.observed_at, y=google.price, mode="lines", name="Google price history",
                     line=dict(color="#8a8a8a", width=2, dash="dot"),
                     hovertemplate="Google · %{x|%d %b}<br>%{y:,.0f}<extra></extra>")
if not ours.empty:
    fig2.add_scatter(x=ours.fetched_date, y=ours.min_price, mode="lines+markers", name="FareWatch cheapest",
                     line=dict(color=DEST_COLOR.get(dest, "#257de0"), width=2), marker=dict(size=8),
                     customdata=ours[["cheapest_origin", "cheapest_airline_name"]].astype(str),
                     hovertemplate="%{x|%d %b}: %{y:,.0f}<br>from %{customdata[0]} · %{customdata[1]}<extra></extra>")
style_fig(fig2, height=380)
fig2.update_yaxes(title="One-way fare (BRL)")
st.plotly_chart(fig2, use_container_width=True, key="tr_day_chart")
st.caption(f"{len(ours)} days of FareWatch searches and {len(google)} Google history points for {dest} on {dep:%d %b %Y}.")

st.subheader("Recent price drops")
drops = query("""SELECT destination, departure_date, fetched_date, drop_window, price_before::float8 price_before,
                        price_after::float8 price_after, drop_pct::float8 drop_pct, cheapest_origin, cheapest_airline
                 FROM marts.price_drop_events ORDER BY fetched_date DESC, drop_pct LIMIT 50""")
drops = drops[drops.destination.isin(dests)] if not drops.empty else drops
if drops.empty:
    empty("price drops", "A drop is recorded when a day's cheapest fare falls 5% in 24 hours or 10% in 7 days.")
else:
    drops["drop"] = drops.drop_pct.map(lambda v: f"{v:.1%}")
    drops["before → after"] = [f"{money(a)} → {money(b)}" for a, b in zip(drops.price_before, drops.price_after)]
    st.dataframe(drops[["destination", "departure_date", "fetched_date", "drop_window", "before → after", "drop",
                        "cheapest_origin", "cheapest_airline"]].rename(columns={
                            "departure_date": "departs", "fetched_date": "seen on", "drop_window": "window",
                            "cheapest_origin": "from", "cheapest_airline": "airline"}),
                 hide_index=True, use_container_width=True)
