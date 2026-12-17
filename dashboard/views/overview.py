"""Overview: headline numbers and the AI insight cards."""
import json

import pandas as pd
import streamlit as st

from fw.db import query
from fw.ui import REC_STYLE, RUN_STATUS, as_of, empty, header, money

header("FareWatch", "Where one-way fares from Brazil to Europe and China stand right now, and what to do about them.")

signals = query("""
    SELECT DISTINCT ON (s.watch_id) s.watch_id, w.destination, a.city, s.departure_date, s.current_min_price,
           s.base_currency, s.as_of
    FROM core.fare_signal s JOIN core.watchlist w USING (watch_id) JOIN core.dim_airport a ON a.iata = w.destination
    ORDER BY s.watch_id, s.as_of DESC, s.current_min_price""")
digest = query("SELECT * FROM core.insight_digest ORDER BY week_start DESC LIMIT 1")
last_runs = query("""SELECT DISTINCT ON (agent) agent, status, started_at FROM ops.pipeline_runs
                     WHERE agent <> 'error_handler' ORDER BY agent, started_at DESC""")
insights = query("""
    SELECT DISTINCT ON (i.watch_id) i.insight_id, i.generated_at, i.model, i.watch_id, w.destination, a.city,
           i.payload->>'route' AS route, i.departure_date, i.recommendation, i.confidence::float8 AS confidence,
           i.reasons, i.evidence
    FROM core.insights i JOIN core.watchlist w USING (watch_id) JOIN core.dim_airport a ON a.iata = w.destination
    ORDER BY i.watch_id, i.generated_at DESC""")

c1, c2, c3, c4 = st.columns(4)
if signals.empty:
    c1.metric("Cheapest fare now", "—")
else:
    best = signals.loc[signals.current_min_price.astype(float).idxmin()]
    c1.metric("Cheapest fare now", money(best.current_min_price, best.base_currency),
              help="Lowest current one-way fare across all watched routes")
    c1.caption(f"to {best.city} ({best.destination}) on {best.departure_date:%d %b %Y}")
c2.metric("Destinations watched", int(query("SELECT count(*) FROM core.watchlist WHERE active").iat[0, 0] or 0))
c2.caption("from São Paulo, Belo Horizonte and Rio")
if digest.empty:
    c3.metric("Buy signals this week", "—")
else:
    d = digest.iloc[0]
    c3.metric("Buy signals this week", int(d.n_buy))
    c3.caption(f"{int(d.n_wait)} wait · {int(d.n_watch)} watch (week of {d.week_start:%d %b})")
if last_runs.empty:
    c4.metric("Agents healthy", "—")
else:
    ok = last_runs.status.isin(["success", "skipped", "running"])
    c4.metric("Agents healthy", f"{int(ok.sum())} of {len(last_runs)}",
              help="Agents whose latest run succeeded. Details on the Pipeline health page.")
    bad = last_runs[~ok]
    c4.caption("All latest runs succeeded" if bad.empty else
               "Check: " + ", ".join(f"{r.agent} ({RUN_STATUS.get(r.status, r.status)})" for r in bad.itertuples()))
as_of(signals.as_of.max() if not signals.empty else None, "Fares as of")

st.subheader("AI insights")
st.caption("Claude reads only the signals computed in SQL and must copy their numbers exactly; replies that don't are rejected.")
if insights.empty:
    empty("insights", "They appear after the Analyst runs (hourly) and the Advisor has signals to judge.")
else:
    choice = st.segmented_control("Show", ["All", "BUY", "WAIT", "WATCH"], default="All", key="rec_filter")
    shown = insights if choice in (None, "All") else insights[insights.recommendation == choice]
    if shown.empty:
        st.caption(f"No {choice} insights right now.")
    cols = st.columns(3)
    for i, ins in enumerate(shown.sort_values(["recommendation", "confidence"], ascending=[True, False]).itertuples()):
        color, icon, label = REC_STYLE[ins.recommendation]
        ev = ins.evidence if isinstance(ins.evidence, dict) else json.loads(ins.evidence)
        reasons = ins.reasons if isinstance(ins.reasons, list) else json.loads(ins.reasons)
        with cols[i % 3].container(border=True):
            st.markdown(f"#### {ins.route.replace('-', ' → ')} · {ins.city}")
            st.markdown(f"<span style='background:{color};color:#fff;padding:2px 10px;border-radius:12px;"
                        f"font-weight:600'>{icon} {label}</span> &nbsp; departing **{ins.departure_date:%a %d %b %Y}**",
                        unsafe_allow_html=True)
            st.markdown(f"**{money(ev.get('current_min_price'))}** · typical "
                        f"{money(ev.get('typical_low'))}–{money(ev.get('typical_high'))}")
            st.progress(min(max(ins.confidence, 0.0), 1.0), text=f"Confidence {ins.confidence:.0%}")
            for reason in reasons:
                st.markdown(f"- {reason}")
            with st.expander("Evidence (from SQL)"):
                st.dataframe(pd.DataFrame({"signal": list(ev), "value": [str(v) for v in ev.values()]}),
                             hide_index=True, use_container_width=True)
            st.caption(f"{ins.model} · {pd.Timestamp(ins.generated_at).tz_convert('America/Sao_Paulo'):%d %b %H:%M}")
    as_of(insights.generated_at.max(), "Insights as of")
