"""Based on history: the best month, weekday, time of day and lead time to BUY, from the prices collected."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from fw.db import query
from fw.ui import DEST_COLOR, as_of, destination_filter, empty, header, style_fig

header("Based on history", "When to buy, from the prices collected so far. Each answer says how much history is behind it.")
dests = destination_filter("bh_dest")
DOW = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
BANDS = {"night": "Night (0–5h)", "morning": "Morning (6–11h)", "afternoon": "Afternoon (12–17h)", "evening": "Evening (18–23h)"}
DOW_WEEKS, HOUR_WEEKS = 8, 12   # weeks of data before a pattern is worth acting on
CLEAR = 1.0                     # % vs usual: smaller differences are reported as "no clear difference"

# ---------------------------------------------------------------- data
sold = query("""SELECT trip_type, month, n_years, years_below_average, (avg_price_index::float8 - 1) * 100 AS pct, years
                FROM marts.fare_by_purchase_month ORDER BY trip_type, month""")
weekday = query("""SELECT destination, purchase_dow, n_days AS n, avg_price_index::float8 AS idx, first_day, last_day
                   FROM marts.purchase_weekday_effects""")
weekday = weekday[weekday.destination.isin(dests)] if not weekday.empty else weekday
hour = query("""SELECT destination, purchase_time_of_day, n_searches AS n, avg_price_index::float8 AS idx
                FROM marts.purchase_timing_effects""")
hour = hour[hour.destination.isin(dests)] if not hour.empty else hour
lt = query("""SELECT destination, bucket_start, avg_price_index::float8 avg_price_index, n_obs,
                     best_window_days_min, best_window_days_max
              FROM marts.lead_time_curve""")
lt = lt[lt.destination.isin(dests)] if not lt.empty else lt
panel = query("""SELECT w.destination, p.departure_date, count(DISTINCT q.fetched_at) AS searches,
                        min(q.fetched_at) AS first_at, max(q.fetched_at) AS last_at
                 FROM core.study_panel p JOIN core.watchlist w USING (watch_id)
                 LEFT JOIN core.fact_fare_quote q ON q.watch_id = p.watch_id AND q.departure_date = p.departure_date
                      AND q.source = 'serpapi_google_flights' AND NOT q.is_test
                 GROUP BY 1, 2 ORDER BY 1, 2""")
panel = panel[panel.destination.isin(dests)] if not panel.empty else panel
last_search = panel.last_at.max() if not panel.empty else None
searches = int(panel.searches.sum()) if not panel.empty else 0
hour_weeks = 0.0 if not searches else (last_search - panel.first_at.min()).total_seconds() / 604800
dow_weeks = 0.0 if weekday.empty else (pd.Timestamp(weekday.last_day.max()) - pd.Timestamp(weekday.first_day.min())).days / 7


def effect(df, col, order):
    """Average % vs usual per group, weighted by the number of prices behind it."""
    if df.empty:
        return pd.DataFrame(columns=["pct", "n"])
    g = df.assign(w=df.idx * df.n).groupby(col)[["w", "n"]].sum().reindex(order).dropna()
    return pd.DataFrame({"pct": (g.w / g.n - 1) * 100, "n": g.n})


def status(weeks, needed):
    return f"✅ {weeks:.0f} weeks of prices" if weeks >= needed else f"⚠️ Preliminary: {weeks:.1f} of {needed} weeks"


def answer(slot, title, eff, labels, weeks, needed, waiting):
    with slot.container(border=True):
        if len(eff) < 2:
            st.metric(title, "Collecting…")
            st.caption(waiting)
        elif eff.pct.min() > -CLEAR:
            st.metric(title, "No clear difference")
            st.caption(status(weeks, needed))
        else:
            st.metric(title, labels[eff.pct.idxmin()], f"{eff.pct.min():+.1f}% vs usual", delta_color="inverse")
            st.caption(status(weeks, needed))


by_dow = effect(weekday, "purchase_dow", range(1, 8))
by_hour = effect(hour, "purchase_time_of_day", list(BANDS))
dow_labels = dict(enumerate(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"], 1))

# ---------------------------------------------------------------- answers
st.subheader("Best time to buy")
row1, row2 = st.columns(2), st.columns(2)
answer(row1[0], "Weekday", by_dow, dow_labels, dow_weeks, DOW_WEEKS, "Starts with the first detailed search of each study date.")
answer(row1[1], "Time of day", by_hour, BANDS, hour_weeks, HOUR_WEEKS,
       f"{searches} searches so far. Each destination needs at least 7, one a day.")
with row2[0].container(border=True):
    both = sold.pivot(index="month", columns="trip_type", values="pct") if not sold.empty else pd.DataFrame()
    if both.empty:
        st.metric("Month", "No data")
        st.caption("Load ANAC's fare files with `make load-anac-fares`.")
    else:
        cheap = [MONTHS[m - 1] for m in both.index[(both <= -3).all(axis=1)]]
        dear = [MONTHS[m - 1] for m in both.index[(both >= 3).all(axis=1)]]
        st.metric("Month", ", ".join(cheap) or "No clear difference")
        st.caption(f"✅ {int(sold.n_years.max())} years of fares sold. Cheaper for one-way and round trips alike. "
                   f"Pricier: {', '.join(dear) or 'none'}.")
with row2[1].container(border=True):
    windows = lt.dropna(subset=["best_window_days_min"]).drop_duplicates("destination") if not lt.empty else lt
    if windows.empty:
        st.metric("Days before the flight", "Collecting…")
        st.caption("Needs the same flight seen at several distances from departure.")
    else:
        st.metric("Days before the flight", f"{int(windows.best_window_days_min.min())}–{int(windows.best_window_days_max.max())}")
        st.caption("⚠️ Only covers the distances seen so far: "
                   + ", ".join(f"{r.destination} {int(r.best_window_days_min)}–{int(r.best_window_days_max)}" for r in windows.itertuples()))
as_of(last_search, "Daily searches as of")


# ---------------------------------------------------------------- charts
def bars(eff, labels, unit, key):
    fig = go.Figure(go.Bar(x=[labels[i] for i in eff.index], y=eff.pct, customdata=eff.n,
                           marker_color=["#257de0" if v <= 0 else "#ec4647" for v in eff.pct],
                           hovertemplate="%{x}<br>%{y:+.1f}% vs usual<br>%{customdata} " + unit + "<extra></extra>"))
    style_fig(fig, height=300)
    fig.add_hline(y=0, line=dict(color="#999999", width=1))
    fig.update_yaxes(title="Price vs usual", ticksuffix="%")
    st.plotly_chart(fig, use_container_width=True, key=key)


left, right = st.columns(2)
with left:
    st.subheader("Weekday to buy")
    if by_dow.empty:
        empty("weekday pattern", "It starts with the first detailed search, which also brings Google's recent daily prices.")
    else:
        bars(by_dow, dict(enumerate(DOW, 1)), "daily prices", "bh_dow")
        st.caption(f"Daily prices of the same flight dates, {weekday.first_day.min():%d %b %Y} to {weekday.last_day.max():%d %b %Y}. "
                   "Blue is cheaper than usual, red pricier.")
with right:
    st.subheader("Time of day to buy")
    if by_hour.empty:
        empty("time-of-day pattern", "Each destination needs at least 7 daily searches of its study date.")
    else:
        bars(by_hour, BANDS, "searches", "bh_hour")
        st.caption("Our own searches at 8h, 12h, 17h and 21h in rotation. Nights are not sampled.")
if not panel.empty:
    st.caption("Flight dates followed: " + ", ".join(f"{r.destination} {r.departure_date:%d %b %Y}" for r in panel.itertuples()) + ".")

st.subheader("Month to buy: what people paid")
if sold.empty:
    empty("fares sold", "Load ANAC's fare files with `make load-anac-fares`, then wait for the next dbt run.")
else:
    fig4 = go.Figure()
    for trip, label, color in (("one_way", "One way", "#257de0"), ("round_trip", "Round trip", "#f47230")):
        s = sold[sold.trip_type == trip]
        fig4.add_bar(x=[MONTHS[m - 1] for m in s.month], y=s.pct, name=label, marker_color=color,
                     customdata=s[["years_below_average", "n_years"]],
                     hovertemplate=f"{label} · bought in %{{x}}<br>%{{y:+.0f}}% vs the year's average"
                                   "<br>cheaper than average in %{customdata[0]} of %{customdata[1]} years<extra></extra>")
    fig4.add_hline(y=0, line=dict(color="#999999", width=1))
    style_fig(fig4, height=360)
    fig4.update_layout(barmode="group")
    fig4.update_xaxes(categoryorder="array", categoryarray=MONTHS)
    fig4.update_yaxes(title="Price vs year average", ticksuffix="%")
    st.plotly_chart(fig4, use_container_width=True, key="bh_month")
    st.caption(f"ANAC fares sold, economy, all watched routes together, by month of purchase ({sold.years.iloc[0]}). "
               "The source has no flight date, so a cheap month can also mean that off-season trips are bought then.")

    paid = query("""SELECT destination, trip_type, year, p10_fare_usd::float8 p10, p25_fare_usd::float8 p25,
                           median_fare_usd::float8 med, seats FROM marts.fare_paid_by_year
                    WHERE year = (SELECT max(year) FROM marts.fare_paid_by_year)""")
    paid = paid[paid.destination.isin(dests)] if not paid.empty else paid
    if not paid.empty:
        table = paid.assign(trip_type=paid.trip_type.map({"one_way": "One way", "round_trip": "Round trip"}),
                            order=paid.destination.map({d: i for i, d in enumerate(DEST_COLOR)})).sort_values(["trip_type", "order"])
        st.markdown(f"**Fares paid in {int(paid.year.iloc[0])}, economy, USD without airport fees**")
        st.dataframe(table[["trip_type", "destination", "p10", "p25", "med", "seats"]], hide_index=True, use_container_width=True,
                     column_config={"trip_type": "Trip", "destination": "To",
                                    "p10": st.column_config.NumberColumn("Great price (cheapest 10%)", format="$%.0f"),
                                    "p25": st.column_config.NumberColumn("Good price (cheapest 25%)", format="$%.0f"),
                                    "med": st.column_config.NumberColumn("Typical price", format="$%.0f"),
                                    "seats": st.column_config.NumberColumn("Seats sold", format="%d")})

st.subheader("How far ahead to buy")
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
    focus = st.selectbox("Shade the best buying window for", sorted(curve.destination.unique()), key="bh_focus")
    w = curve[curve.destination == focus].iloc[0]
    if pd.notna(w.wmin) and pd.notna(w.wmax):
        fig2.add_vrect(x0=w.wmin, x1=w.wmax, fillcolor=DEST_COLOR.get(focus, "#257de0"), opacity=0.12,
                       line_width=0, layer="below", annotation_text=f"{focus} best window {int(w.wmin)}–{int(w.wmax)} days",
                       annotation_position="top left")
    fig2.add_hline(y=1.0, line=dict(color="#999999", width=1, dash="dot"))
    style_fig(fig2, height=400)
    fig2.update_xaxes(title="Days before departure", autorange="reversed")
    fig2.update_yaxes(title="Price index")
    st.plotly_chart(fig2, use_container_width=True, key="bh_lead")
    st.caption("Read right to left: far from departure on the right, the flight date on the left. "
               "The curve mixes FareWatch's own searches, the weekly price calendar and Google's price history for the same dates. "
               "The best window is the cheapest 7-day stretch with at least 3 observations.")
