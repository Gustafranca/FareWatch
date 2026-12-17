#!/usr/bin/env python3
"""validate-db: connections (app user and farewatch_reader), migrations applied, contract objects
present, append-only raw, read-only reader, quota guard, 24h insight dedupe.

Every mutating check runs inside a transaction that is ROLLED BACK. Nothing is committed.
(Identity sequences are not transactional, so a rolled-back insert still advances them.)
"""
import hashlib
import pathlib
import re
import sys
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
from fwcheck import (FAIL, PASS, SKIP, Suite, check, env, expected_functions,  # noqa: E402
                     expected_hypertables, expected_tables, migration_files, named, pg_connect, REPO)

import psycopg  # noqa: E402
from psycopg import errors  # noqa: E402


def q(conn, sql, *args):
    with conn.cursor() as cur:
        cur.execute(sql, args or None)
        return cur.fetchall() if cur.description else []


def rolled_back(role="app"):
    """Context manager: a connection whose work is always rolled back."""
    class _Ctx:
        def __enter__(self):
            self.conn = pg_connect(role, autocommit=False)
            return self.conn

        def __exit__(self, *exc):
            try:
                self.conn.rollback()
            finally:
                self.conn.close()
    return _Ctx()


@named("db.connect_app")
def connect_app():
    with pg_connect("app", autocommit=True) as c:
        user, ver = q(c, "SELECT current_user, current_setting('server_version')")[0]
        ts = q(c, "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'")
    return PASS("db.connect_app", "psql -U $POSTGRES_USER -c 'select current_user, version'",
                f"user={user} postgres={ver} timescaledb={ts[0][0] if ts else 'MISSING'}")


@named("db.connect_reader")
def connect_reader():
    with pg_connect("reader", autocommit=True) as c:
        user, member = q(c, "SELECT current_user, pg_has_role(current_user, 'farewatch_reader', 'MEMBER')")[0]
    return check("db.connect_reader", member, "psql -U dashboard -c \"select pg_has_role(current_user,'farewatch_reader','MEMBER')\"",
                 f"user={user} member_of_farewatch_reader={member}")


@named("db.migrations_applied")
def migrations_applied():
    with pg_connect("app", autocommit=True) as c:
        rows = dict(q(c, "SELECT version, checksum FROM ops.schema_migrations"))
    out = []
    for f in migration_files():
        v, want = f.stem, hashlib.md5(f.read_bytes()).hexdigest()
        got = rows.get(v)
        out.append(check(f"db.migration.{v}", got == want, "select checksum from ops.schema_migrations",
                         f"recorded={got or 'NOT APPLIED'} file_md5={want}"))
    return out or [FAIL("db.migrations_applied", "ls db/migrations/V*.sql", "no migration files")]


@named("db.tables")
def tables():
    want = expected_tables()
    with pg_connect("app", autocommit=True) as c:
        have = {f"{s}.{t}" for s, t in q(c, "SELECT schemaname, tablename FROM pg_tables WHERE schemaname IN ('raw','core','ops')")}
    missing = [t for t in want if t not in have]
    return check("db.tables", not missing, "select schemaname, tablename from pg_tables",
                 f"{len(want) - len(missing)}/{len(want)} contract tables present" + (f"; missing {missing}" if missing else ""))


@named("db.hypertables")
def hypertables():
    want = expected_hypertables()
    with pg_connect("app", autocommit=True) as c:
        have = {f"{s}.{t}" for s, t in q(c, "SELECT hypertable_schema, hypertable_name FROM timescaledb_information.hypertables")}
    missing = [t for t in want if t not in have]
    return check("db.hypertables", not missing, "select * from timescaledb_information.hypertables",
                 f"{len(want) - len(missing)}/{len(want)} hypertables: {want}" + (f"; missing {missing}" if missing else ""))


@named("db.functions")
def functions():
    want = expected_functions()
    with pg_connect("app", autocommit=True) as c:
        have = {f"{s}.{n}" for s, n in q(c, """SELECT n.nspname, p.proname FROM pg_proc p
                                             JOIN pg_namespace n ON n.oid = p.pronamespace
                                            WHERE n.nspname IN ('raw','core','ops')""")}
    missing = [f for f in want if f not in have]
    return check("db.functions", not missing, "select nspname, proname from pg_proc",
                 f"{len(want) - len(missing)}/{len(want)} functions: {want}" + (f"; missing {missing}" if missing else ""))


@named("db.reader_grants")
def reader_grants():
    with pg_connect("app", autocommit=True) as c:
        rows = q(c, """SELECT schemaname||'.'||tablename,
                              has_table_privilege('farewatch_reader', schemaname||'.'||tablename, 'SELECT'),
                              has_table_privilege('farewatch_reader', schemaname||'.'||tablename, 'INSERT,UPDATE,DELETE,TRUNCATE')
                         FROM pg_tables WHERE schemaname IN ('core','ops') ORDER BY 1""")
    no_select = [t for t, s, _ in rows if not s]
    can_write = [t for t, _, w in rows if w]
    return check("db.reader_grants", not no_select and not can_write,
                 "select has_table_privilege('farewatch_reader', t, ...) for core/ops tables",
                 f"{len(rows)} tables: SELECT granted on {len(rows) - len(no_select)}, write granted on {len(can_write)}"
                 + (f"; no SELECT on {no_select}" if no_select else "") + (f"; WRITE on {can_write}" if can_write else ""))


def _seed_tables() -> list[str]:
    seed_dir = REPO / "db" / "seed"
    names = set()
    for f in sorted(seed_dir.glob("*.sql")):
        names |= set(re.findall(r"INSERT INTO\s+([a-z_]+\.[a-z_]+)", f.read_text(), re.I))
    return sorted(names)


@named("db.seed_loaded")
def seed_loaded():
    out = []
    with pg_connect("app", autocommit=True) as c:
        for t in _seed_tables():
            n = q(c, f"SELECT count(*) FROM {t}")[0][0]
            out.append(check(f"db.seed.{t}", n > 0, f"select count(*) from {t}", f"{n} rows"))
    return out or [SKIP("db.seed_loaded", "no seed files found")]


def _insert_test_fare_event(conn) -> int:
    h = hashlib.sha256(f"fw-validation-{uuid.uuid4()}".encode()).hexdigest()
    return q(conn, """INSERT INTO raw.fare_event (event_id, source, endpoint, params, request_hash, http_status,
                                                  is_test, fetched_at, payload)
                      VALUES (gen_random_uuid(), 'travelpayouts', 'fw_validation', '{}', %s, 200, true, now(), '{}')
                      RETURNING raw_id""", h)[0][0]


@named("db.raw_append_only")
def raw_append_only():
    out = []
    with rolled_back() as c:
        raw_id = _insert_test_fare_event(c)
        for verb, sql in (("UPDATE", "UPDATE raw.fare_event SET http_status = 500 WHERE raw_id = %s"),
                          ("DELETE", "DELETE FROM raw.fare_event WHERE raw_id = %s")):
            q(c, "SAVEPOINT sp")
            try:
                q(c, sql, raw_id)
                out.append(FAIL(f"db.raw_append_only.{verb.lower()}", f"{verb} raw.fare_event (rolled back)", "statement succeeded"))
            except psycopg.Error as e:
                msg = (e.diag.message_primary or str(e)).strip()
                out.append(check(f"db.raw_append_only.{verb.lower()}", "append-only" in msg,
                                 f"{verb} raw.fare_event (rolled back)", f"rejected: {msg}"))
            q(c, "ROLLBACK TO SAVEPOINT sp")
    return out


@named("db.reader_cannot_write")
def reader_cannot_write():
    out = []
    stmts = {
        "insert": "INSERT INTO ops.alerts (workflow, message) VALUES ('fw_validation', 'reader write test')",
        "update": "UPDATE core.watchlist SET priority = priority WHERE false",
        "delete": "DELETE FROM ops.pipeline_runs WHERE false",
        "ddl": "CREATE TABLE core.fw_validation_reader_test (x int)",
    }
    with rolled_back("reader") as c:
        for k, sql in stmts.items():
            q(c, "SAVEPOINT sp")
            try:
                q(c, sql)
                out.append(FAIL(f"db.reader_cannot_write.{k}", f"as dashboard: {sql[:50]}...", "statement succeeded"))
            except (errors.InsufficientPrivilege, errors.ReadOnlySqlTransaction) as e:
                out.append(PASS(f"db.reader_cannot_write.{k}", f"as dashboard: {sql[:50]}...",
                                f"{e.sqlstate} {e.diag.message_primary}"))
            q(c, "ROLLBACK TO SAVEPOINT sp")
    return out


@named("db.quota_guard")
def quota_guard():
    out = []
    cmd = "reserve_quota/settle_quota on a synthetic source (rolled back)"
    with rolled_back() as c:
        src = f"fw_validation_{uuid.uuid4().hex[:8]}"
        q(c, "INSERT INTO ops.quota_plan (source, monthly_limit, reserve) VALUES (%s, 3, 1)", src)  # usable = 2
        first = q(c, "SELECT ops.reserve_quota(%s, 2, NULL, NULL)", src)[0][0]
        refused = q(c, "SELECT ops.reserve_quota(%s, 1, NULL, NULL)", src)[0][0]
        used_full = q(c, "SELECT used FROM ops.quota_budget WHERE source = %s", src)[0][0]
        out.append(check("db.quota.reserve_within_limit", first is not None, cmd, f"reserve 2 of 2 usable -> ledger_id={first}"))
        out.append(check("db.quota.refuse_past_limit", refused is None, cmd, f"reserve 1 more -> {refused} (used={used_full})"))
        q(c, "SELECT ops.settle_quota(%s, 'cached')", first)
        used_after = q(c, "SELECT used FROM ops.quota_budget WHERE source = %s", src)[0][0]
        outcome = q(c, "SELECT outcome FROM ops.quota_ledger WHERE ledger_id = %s", first)[0][0]
        out.append(check("db.quota.settle_refunds", used_after == 0 and outcome == "cached", cmd,
                         f"settle(cached): used {used_full} -> {used_after}, ledger outcome={outcome}"))
        q(c, "SELECT ops.settle_quota(%s, 'cached')", first)  # idempotent
        used_again = q(c, "SELECT used FROM ops.quota_budget WHERE source = %s", src)[0][0]
        out.append(check("db.quota.settle_idempotent", used_again == 0, cmd, f"second settle: used={used_again}"))

        # The real SerpApi budget row, pushed to its limit inside the same rolled-back transaction.
        plan = q(c, "SELECT monthly_limit, reserve FROM ops.quota_plan WHERE source = 'serpapi_google_flights'")
        if plan:
            lim, res = plan[0]
            q(c, """INSERT INTO ops.quota_budget (source, month, monthly_limit, reserve, used)
                    VALUES ('serpapi_google_flights', date_trunc('month', now())::date, %s, %s, %s)
                    ON CONFLICT (source, month) DO UPDATE SET used = EXCLUDED.used""", lim, res, lim - res)
            r = q(c, "SELECT ops.reserve_quota('serpapi_google_flights', 1, NULL, NULL)")[0][0]
            out.append(check("db.quota.serpapi_refused_at_limit", r is None,
                             "reserve_quota('serpapi_google_flights',1) with used=limit-reserve (rolled back)",
                             f"limit={lim} reserve={res} used={lim - res} -> {r}"))
        else:
            out.append(SKIP("db.quota.serpapi_refused_at_limit", "ops.quota_plan has no serpapi_google_flights row (run make seed)"))
    return out


@named("db.insight_dedup")
def insight_dedup():
    cmd = "core.insert_insight_dedup() twice with one dedupe_key (rolled back)"
    with rolled_back() as c:
        w = q(c, "SELECT watch_id FROM core.watchlist ORDER BY watch_id LIMIT 1")
        if not w:
            return SKIP("db.insight_dedup", "core.watchlist is empty (run make seed)")
        key = hashlib.sha256(f"fw-validation-{uuid.uuid4()}".encode()).hexdigest()
        args = ("fw_validation", w[0][0], "2027-08-15", None, "WATCH", 0.5, '["validation"]', "{}", "{}", [], key)
        sql = ("SELECT core.insert_insight_dedup(%s::text, %s::int, %s::date, %s::date, %s::text, %s::numeric,"
               " %s::jsonb, %s::jsonb, %s::jsonb, %s::bigint[], %s::char(64))")
        first = q(c, sql, *args)[0][0]
        second = q(c, sql, *args)[0][0]
        n = q(c, "SELECT count(*) FROM core.insights WHERE dedupe_key = %s", key)[0][0]
    return [check("db.insight_dedup.first_insert", first is not None, cmd, f"first -> {first}"),
            check("db.insight_dedup.duplicate_blocked", second is None and n == 1, cmd,
                  f"second within 24h -> {second}; rows with key = {n}")]


CHECKS = [connect_app, connect_reader, migrations_applied, tables, hypertables, functions, reader_grants,
          seed_loaded, raw_append_only, reader_cannot_write, quota_guard, insight_dedup]
SUITE = Suite("validate-db", CHECKS)

if __name__ == "__main__":
    sys.exit(SUITE.main())
