"""Best times: which weekday, hour and month to fly. When to buy is on the Based on history page."""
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

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

st.subheader("Month to fly: how full the planes are")
occ = query("""SELECT destination, month, n_years, vs_year_average::float8 * 100 AS diff, avg_occupancy::float8 * 100 AS occupancy,
                      first_year, last_year FROM marts.route_month_occupancy ORDER BY destination, month""")
occ = occ[occ.destination.isin(dests)] if not occ.empty else occ
if occ.empty:
    empty("monthly occupancy", "Load ANAC's traffic file with `make load-anac`, then wait for the next dbt run.")
else:
    fig3 = go.Figure()
    for d in [x for x in DEST_COLOR if x in set(occ.destination)]:
        o = occ[occ.destination == d]
        fig3.add_scatter(x=[MONTHS[m - 1] for m in o.month], y=o["diff"], mode="lines+markers", name=d,
                         line=dict(color=DEST_COLOR[d], width=2), marker=dict(size=8), customdata=o.occupancy,
                         hovertemplate=f"{d} · %{{x}}<br>%{{y:+.1f}} points vs the year's average"
                                       "<br>%{customdata:.0f}% of seats filled<extra></extra>")
    fig3.add_hline(y=0, line=dict(color="#999999", width=1, dash="dot"))
    style_fig(fig3, height=360)
    fig3.update_xaxes(categoryorder="array", categoryarray=MONTHS)
    fig3.update_yaxes(title="Occupancy vs year average (points)")
    st.plotly_chart(fig3, use_container_width=True, key="bt_month")
    st.caption(f"ANAC traffic statistics, {occ.first_year.min()}–{occ.last_year.max()}, complete years without 2020–2021. "
               "Emptier months suggest weaker demand; this source has no prices.")
