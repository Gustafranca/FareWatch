"""dbt job runner.

The n8n Analyst workflow inserts a row into ops.dbt_job (status 'queued').
This loop claims one job at a time with FOR UPDATE SKIP LOCKED, runs dbt,
and writes the outcome back to ops.dbt_job and ops.pipeline_runs.
Safe to restart: a job left 'running' by a crash is re-queued on startup.
"""
import json
import os
import pathlib
import subprocess
import time
import uuid

import psycopg2  # installed with dbt-postgres
from psycopg2.extras import Json

POLL_SECONDS = int(os.environ.get("DBT_RUNNER_POLL_SECONDS", "5"))
HEARTBEAT = pathlib.Path("/tmp/runner.heartbeat")
PROJECT_DIR = pathlib.Path(__file__).parent
COMMANDS = {"build": ["build"], "test": ["test"], "source freshness": ["source", "freshness"]}


def connect():
    return psycopg2.connect(
        host=os.environ.get("POSTGRES_HOST", "timescaledb"),
        port=int(os.environ.get("POSTGRES_PORT", "5432")),
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        dbname=os.environ["POSTGRES_DB"],
    )


def claim(conn):
    with conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE ops.dbt_job SET status = 'running', started_at = now()
             WHERE job_id = (SELECT job_id FROM ops.dbt_job WHERE status = 'queued'
                              ORDER BY requested_at LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING job_id, command, requested_by
            """
        )
        return cur.fetchone()


def summarize():
    path = PROJECT_DIR / "target" / "run_results.json"
    if not path.exists():
        return {}
    results = json.loads(path.read_text()).get("results", [])
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    failed = [r["unique_id"] for r in results if r["status"] in ("error", "fail")]
    return {"counts": counts, "failed": failed[:50], "n_nodes": len(results)}


def run_job(conn, job_id, command, requested_by):
    run_id = str(uuid.uuid4())
    with conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ops.pipeline_runs (run_id, agent, details) VALUES (%s, 'dbt', %s)",
            (run_id, Json({"job_id": job_id, "command": command, "requested_by": str(requested_by) if requested_by else None})),
        )
    proc = subprocess.run(["dbt", *COMMANDS[command]], cwd=PROJECT_DIR, capture_output=True, text=True)
    summary = summarize()
    summary["log_tail"] = proc.stdout[-4000:]
    ok = proc.returncode == 0
    errors = sum(v for k, v in summary.get("counts", {}).items() if k in ("error", "fail")) or (0 if ok else 1)
    with conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE ops.dbt_job SET status = %s, finished_at = now(), exit_code = %s, summary = %s WHERE job_id = %s",
            ("success" if ok else "failed", proc.returncode, Json(summary), job_id),
        )
        cur.execute(
            """UPDATE ops.pipeline_runs SET finished_at = now(), status = %s, rows_out = %s, errors = %s
                WHERE run_id = %s""",
            ("success" if ok else "failed", summary.get("n_nodes", 0), errors, run_id),
        )
    print(f"job {job_id} {command}: exit {proc.returncode}", flush=True)


def main():
    conn = None
    while True:
        try:
            if conn is None or conn.closed:
                conn = connect()
                with conn, conn.cursor() as cur:  # recover jobs orphaned by a crash
                    cur.execute("UPDATE ops.dbt_job SET status = 'queued', started_at = NULL WHERE status = 'running'")
            HEARTBEAT.touch()
            job = claim(conn)
            if job:
                run_job(conn, *job)
                continue
        except psycopg2.Error as exc:
            print(f"db error: {exc.__class__.__name__}: {exc}".strip(), flush=True)
            conn = None
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
