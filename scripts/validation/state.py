"""Row and topic counts used to prove a run left the stack as it found it.

Excluded on purpose, because the running system writes them on its own schedule (the hourly
Collector, dry run included) and they are history, not test residue:
- ops.pipeline_runs: every run;
- ops.quota_ledger rows that carry a run_id (Collector reservations; validation never sets one);
- ops.quota_budget: the month row the Collector creates on its first reservation of a month;
- ops.dbt_job rows that carry requested_by (queued by the hourly Analyst run).
"""
from fwcheck import kafka_bootstrap, pg_connect

EXCLUDED = {"ops.pipeline_runs", "ops.quota_budget"}
FILTERED = {"ops.quota_ledger": "run_id IS NULL", "ops.dbt_job": "requested_by IS NULL"}
TOPICS = ("fares.raw", "fares.normalized", "fares.dlq", "insights.generated")


def snapshot() -> dict:
    out = {}
    with pg_connect("app", autocommit=True) as c, c.cursor() as cur:
        cur.execute("SELECT schemaname||'.'||tablename FROM pg_tables WHERE schemaname IN ('raw','core','ops') ORDER BY 1")
        for (t,) in cur.fetchall():
            if t not in EXCLUDED:
                where = f" WHERE {FILTERED[t]}" if t in FILTERED else ""
                cur.execute(f"SELECT count(*) FROM {t}{where}")
                out[f"table:{t}"] = cur.fetchone()[0]
    from confluent_kafka import Consumer, TopicPartition
    from confluent_kafka.admin import AdminClient

    md = AdminClient({"broker.address.family": "v4", "bootstrap.servers": kafka_bootstrap()}).list_topics(timeout=10)
    out["topics"] = sorted(t for t in md.topics if not t.startswith("_"))
    c = Consumer({"broker.address.family": "v4", "bootstrap.servers": kafka_bootstrap(), "group.id": "fw-validation-state"})
    try:
        for t in TOPICS:
            if t in md.topics:
                out[f"topic:{t}"] = sum(c.get_watermark_offsets(TopicPartition(t, p), timeout=10)[1]
                                        for p in md.topics[t].partitions)
    finally:
        c.close()
    return out


def diff(before: dict, after: dict) -> dict:
    return {k: (before.get(k), after.get(k)) for k in sorted(set(before) | set(after)) if before.get(k) != after.get(k)}


def render(before: dict, after: dict) -> str:
    lines = []
    for k in sorted(set(before) | set(after)):
        b, a = before.get(k), after.get(k)
        if k == "topics":
            b, a = len(b or []), len(a or [])
            k = "topics (count)"
        lines.append(f"  {'  ' if b == a else '!!'} {k:<42} {b!s:>8} -> {a!s:<8}")
    return "\n".join(lines)
