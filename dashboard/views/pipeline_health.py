"""Pipeline health: runs per agent, API quota, rejected AI replies, alerts and dbt jobs."""
import pandas as pd
import streamlit as st

from fw.db import query
from fw.ui import RUN_STATUS, TZ, as_of, empty, header

header("Pipeline health", "Every agent writes one row per run to ops.pipeline_runs; failures raise alerts.")

runs = query("""SELECT run_id::text, agent, started_at, finished_at, status, rows_in, rows_out, errors, quota_used,
                       details::text AS details
                FROM ops.pipeline_runs ORDER BY started_at DESC LIMIT 500""")
alerts = query("SELECT raised_at, workflow, node, message, acknowledged FROM ops.alerts ORDER BY raised_at DESC LIMIT 50")
rejects = query("""SELECT rejected_at, model, watch_id, reason, detail FROM ops.insight_rejects
                   ORDER BY rejected_at DESC LIMIT 50""")

day = pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=24)
recent = runs[runs.started_at >= day] if not runs.empty else runs
c1, c2, c3, c4 = st.columns(4)
c1.metric("Runs, last 24h", len(recent))
c2.metric("Failed or partial runs, last 24h", int(recent.status.isin(["failed", "partial"]).sum()) if not recent.empty else 0,
          help="A Normalizer run that sends a message to fares.dlq is partial; so is an Advisor run with a rejected reply.")
c3.metric("Open alerts", int((~alerts.acknowledged).sum()) if not alerts.empty else 0)
c4.metric("Rejected AI replies", len(rejects), help="Replies that were not valid JSON, failed the schema, "
          "or changed a number from the signals. They never reach the insight cards.")
as_of(runs.started_at.max() if not runs.empty else None, "Last run started")

st.subheader("Latest run per agent")
if runs.empty:
    empty("runs", "Start the stack with `make up` and the scheduled workflows will begin writing here.")
else:
    last = runs.sort_values("started_at", ascending=False).groupby("agent", as_index=False).first()
    last["status"] = last.status.map(lambda s: RUN_STATUS.get(s, s))
    last["started"] = last.started_at.dt.tz_convert(TZ).dt.strftime("%d %b %H:%M")
    last["took"] = (last.finished_at - last.started_at).dt.total_seconds().round(1).astype(str) + " s"
    st.dataframe(last[["agent", "status", "started", "took", "rows_in", "rows_out", "errors", "quota_used"]],
                 hide_index=True, use_container_width=True)

st.subheader("API quota this month")
quota = query("""SELECT p.source, p.monthly_limit, p.reserve, coalesce(b.used, 0) AS used, p.unit_note
                 FROM ops.quota_plan p LEFT JOIN ops.quota_budget b
                   ON b.source = p.source AND b.month = date_trunc('month', now())::date
                 ORDER BY p.source""")
if quota.empty:
    empty("quota plan", "Run `make seed` to load it.")
else:
    for q in quota.itertuples():
        usable = max(q.monthly_limit - q.reserve, 1)
        st.progress(min(q.used / usable, 1.0),
                    text=f"**{q.source}**: {q.used} of {usable} used (+{q.reserve} kept in reserve) · {q.unit_note}")
    st.caption("Tests and CI replay recorded fixtures, so they use no quota.")

st.subheader("Run log")
if runs.empty:
    st.caption("Empty until the first run.")
else:
    agents = st.multiselect("Agents", sorted(runs.agent.unique()), default=sorted(runs.agent.unique()), key="ph_agents")
    only_problems = st.toggle("Only failed or partial runs", key="ph_problems")
    log = runs[runs.agent.isin(agents)]
    if only_problems:
        log = log[log.status.isin(["failed", "partial"])]
    log = log.assign(status=log.status.map(lambda s: RUN_STATUS.get(s, s)),
                     started=log.started_at.dt.tz_convert(TZ).dt.strftime("%d %b %H:%M:%S"))
    st.dataframe(log[["started", "agent", "status", "rows_in", "rows_out", "errors", "quota_used", "details"]].head(200),
                 hide_index=True, use_container_width=True, height=320)

c5, c6 = st.columns(2)
with c5:
    st.subheader("Rejected AI replies")
    if rejects.empty:
        st.caption("None. Every Advisor reply so far was valid JSON that matched the signals.")
    else:
        st.dataframe(rejects.assign(rejected_at=rejects.rejected_at.dt.tz_convert(TZ).dt.strftime("%d %b %H:%M")),
                     hide_index=True, use_container_width=True)
with c6:
    st.subheader("Alerts")
    if alerts.empty:
        st.caption("None. The error workflow writes here when any workflow fails.")
    else:
        st.dataframe(alerts.assign(raised_at=alerts.raised_at.dt.tz_convert(TZ).dt.strftime("%d %b %H:%M")),
                     hide_index=True, use_container_width=True)

st.subheader("dbt builds")
jobs = query("""SELECT job_id, status, requested_at, finished_at, exit_code, summary->'counts' AS counts
                FROM ops.dbt_job ORDER BY job_id DESC LIMIT 20""")
if jobs.empty:
    st.caption("No dbt builds yet. The Analyst queues one every hour.")
else:
    jobs["counts"] = jobs.counts.astype(str)
    st.dataframe(jobs.assign(requested_at=jobs.requested_at.dt.tz_convert(TZ).dt.strftime("%d %b %H:%M"),
                             finished_at=pd.to_datetime(jobs.finished_at, utc=True).dt.tz_convert(TZ).dt.strftime("%d %b %H:%M")),
                 hide_index=True, use_container_width=True)
