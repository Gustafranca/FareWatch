"""Shared helpers for the FareWatch validation skills (.claude/skills/validate-*).

Every skill builds a list of check functions. Each check returns a Result (or a list
of Results) with a status (PASS / FAIL / SKIP), the command it ran and the key output
line as evidence. `Suite.main()` prints one line per check, optionally writes the
results as JSON, and exits 1 if any check FAILed.

The pytest suite in tests/ imports the same check functions, so logic lives here once.

Secrets: values are read from .env (or the process environment) and never printed.
Every string that leaves this module goes through `mask()`.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import traceback
from dataclasses import asdict, dataclass, field
from typing import Callable, Iterable

REPO = pathlib.Path(__file__).resolve().parents[2]
SECRET_KEY_RE = re.compile(r"(KEY|TOKEN|PASSWORD|SECRET)", re.I)
NOT_BUILT = "not built yet (Phase {})"


# --------------------------------------------------------------------------- env
def _parse_env_file(path: pathlib.Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path.exists():
        return out
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


_ENV: dict[str, str] | None = None


def env() -> dict[str, str]:
    """.env values, overridden by the real environment. Cached."""
    global _ENV
    if _ENV is None:
        merged = _parse_env_file(REPO / ".env")
        for k, v in os.environ.items():
            if k in merged or k.startswith(("POSTGRES_", "FW_", "DASHBOARD_", "N8N_")):
                merged[k] = v
        _ENV = merged
    return _ENV


def secret_values() -> list[str]:
    return sorted({v for k, v in env().items() if SECRET_KEY_RE.search(k) and len(v) >= 4}, key=len, reverse=True)


def mask(text) -> str:
    s = str(text)
    for v in secret_values():
        s = s.replace(v, "****")
    return s


def is_set(name: str) -> bool:
    return bool(env().get(name, "").strip())


# ------------------------------------------------------------------- connections
def pg_host() -> str:
    # POSTGRES_HOST in .env may be the compose service name; checks run on the host.
    return env().get("FW_PG_HOST", "127.0.0.1")


def pg_port() -> int:
    return int(env().get("FW_PG_PORT") or env().get("POSTGRES_PORT") or 5432)


def set_target(pg_port: int | None = None, kafka: str | None = None) -> dict:
    """Point pg_connect()/kafka_bootstrap() at another stack (e.g. the disposable one). Returns the previous values."""
    e = env()
    prev = {"FW_PG_PORT": e.get("FW_PG_PORT"), "FW_KAFKA_BOOTSTRAP": e.get("FW_KAFKA_BOOTSTRAP")}
    for k, v in (("FW_PG_PORT", pg_port), ("FW_KAFKA_BOOTSTRAP", kafka)):
        if v is None:
            e.pop(k, None)
        else:
            e[k] = str(v)
    return prev


def restore_target(prev: dict) -> None:
    e = env()
    for k, v in prev.items():
        if v is None:
            e.pop(k, None)
        else:
            e[k] = v


def pg_connect(role: str = "app", autocommit: bool = False, dbname: str | None = None):
    """role='app' uses POSTGRES_USER, role='reader' uses the dashboard login (member of farewatch_reader)."""
    import psycopg

    e = env()
    if role == "app":
        user, pw = e.get("POSTGRES_USER", ""), e.get("POSTGRES_PASSWORD", "")
    else:
        user, pw = e.get("FW_READER_USER", "dashboard"), e.get("DASHBOARD_DB_PASSWORD", "")
    return psycopg.connect(
        host=pg_host(), port=pg_port(), user=user, password=pw,
        dbname=dbname or e.get("POSTGRES_DB", ""), autocommit=autocommit, connect_timeout=5,
    )


def kafka_bootstrap() -> str:
    return env().get("FW_KAFKA_BOOTSTRAP", "127.0.0.1:19092")


def sh(cmd: list[str] | str, timeout: int = 60, cwd: pathlib.Path = REPO) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, shell=isinstance(cmd, str), cwd=cwd, capture_output=True, text=True, timeout=timeout)


def wait_until(fn: Callable[[], object], timeout: float, interval: float = 2.0):
    """Poll fn until it returns a truthy value or timeout seconds pass. Returns the last value."""
    deadline = time.monotonic() + timeout
    val = fn()
    while not val and time.monotonic() < deadline:
        time.sleep(interval)
        val = fn()
    return val


# ----------------------------------------------------------------------- results
@dataclass
class Result:
    name: str
    status: str  # PASS | FAIL | SKIP
    cmd: str = ""
    evidence: str = ""
    suite: str = ""
    seconds: float = 0.0
    blocking: bool = True  # with Suite.stop_on_fail, a non-blocking FAIL does not stop later stages

    def line(self) -> str:
        ev = f"  $ {self.cmd}" if self.cmd else ""
        return mask(f"{self.status:<4}  {self.name}{ev}\n        -> {self.evidence}")


def PASS(name, cmd="", evidence=""):
    return Result(name, "PASS", cmd, str(evidence))


def FAIL(name, cmd="", evidence=""):
    return Result(name, "FAIL", cmd, str(evidence))


def SKIP(name, reason, cmd=""):
    return Result(name, "SKIP", cmd, str(reason))


def check(name: str, ok: bool, cmd: str, evidence) -> Result:
    return (PASS if ok else FAIL)(name, cmd, evidence)


Check = Callable[[], "Result | list[Result]"]


def run_check(fn: Check, suite: str = "") -> list[Result]:
    t0 = time.monotonic()
    try:
        out = fn()
        results = out if isinstance(out, list) else [out]
    except Exception as exc:  # a crash in a check is a FAIL with the error as evidence
        tb = traceback.extract_tb(exc.__traceback__)[-1]
        results = [FAIL(getattr(fn, "check_name", fn.__name__), f"{tb.filename.split('/')[-1]}:{tb.lineno}",
                        f"{exc.__class__.__name__}: {str(exc).strip().splitlines()[0] if str(exc).strip() else ''}")]
    dt = round(time.monotonic() - t0, 2)
    for r in results:
        r.suite = suite
        r.seconds = dt
        r.evidence = mask(r.evidence)
        r.cmd = mask(r.cmd)
    return results


@dataclass
class Suite:
    name: str
    checks: list[Check] = field(default_factory=list)
    stop_on_fail: bool = False
    teardown: Callable[[], None] | None = None

    def run(self, quiet: bool = False) -> list[Result]:
        results: list[Result] = []
        if not quiet:
            print(f"== {self.name}")
        try:
            for fn in self.checks:
                for r in run_check(fn, self.name):
                    results.append(r)
                    if not quiet:
                        print(r.line(), flush=True)
                if self.stop_on_fail and any(r.status == "FAIL" and r.blocking for r in results):
                    for rest in self.checks[self.checks.index(fn) + 1:]:
                        r = SKIP(getattr(rest, "check_name", rest.__name__), "previous stage failed")
                        r.suite = self.name
                        results.append(r)
                        if not quiet:
                            print(r.line(), flush=True)
                    break
        finally:
            if self.teardown:
                for r in run_check(self.teardown, self.name):
                    if r.status != "PASS" or not quiet:
                        results.append(r)
                        if not quiet:
                            print(r.line(), flush=True)
        return results

    def main(self, argv: Iterable[str] | None = None) -> int:
        ap = argparse.ArgumentParser(description=f"FareWatch {self.name}")
        ap.add_argument("--json", help="also write results to this JSON file")
        args = ap.parse_args(list(argv) if argv is not None else None)
        results = self.run()
        print_counts(results)
        if args.json:
            write_json(results, args.json)
        return 1 if any(r.status == "FAIL" for r in results) else 0


def counts(results: list[Result]) -> dict[str, int]:
    c = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    for r in results:
        c[r.status] += 1
    return c


def print_counts(results: list[Result]) -> None:
    c = counts(results)
    print(f"-- PASS {c['PASS']}  FAIL {c['FAIL']}  SKIP {c['SKIP']}")


def write_json(results: list[Result], path: str) -> None:
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps([asdict(r) for r in results], indent=2))


def load_skill(name: str):
    """Import .claude/skills/<name>/check.py as a module (the folder names contain dashes)."""
    path = REPO / ".claude" / "skills" / name / "check.py"
    spec = importlib.util.spec_from_file_location(f"skill_{name.replace('-', '_')}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def named(name: str):
    """Decorator: give a check a stable name (used in output and as the pytest id)."""
    def deco(fn):
        fn.check_name = name
        return fn
    return deco


# ------------------------------------------------------------ contract parsing
MIGRATIONS = REPO / "db" / "migrations"


def migration_files() -> list[pathlib.Path]:
    return sorted(MIGRATIONS.glob("V*.sql"))


def migration_sql() -> str:
    return "\n".join(p.read_text() for p in migration_files())


def expected_tables() -> list[str]:
    return sorted(set(re.findall(r"CREATE TABLE IF NOT EXISTS\s+([a-z_]+\.[a-z_]+)", migration_sql(), re.I)))


def expected_hypertables() -> list[str]:
    return sorted(set(re.findall(r"create_hypertable\(\s*'([a-z_]+\.[a-z_]+)'", migration_sql(), re.I)))


def expected_functions() -> list[str]:
    return sorted(set(re.findall(r"CREATE OR REPLACE FUNCTION\s+([a-z_]+\.[a-z_]+)\s*\(", migration_sql(), re.I)))


# ------------------------------------------------------------------ pytest glue
def assert_check(fn: Check, suite: str = "") -> None:
    """Run one check under pytest: FAIL -> test failure with evidence, all-SKIP -> pytest.skip."""
    import pytest

    results = run_check(fn, suite)
    report = "\n".join(r.line() for r in results)
    print(report)
    fails = [r for r in results if r.status == "FAIL"]
    if fails:
        pytest.fail("\n" + "\n".join(r.line() for r in fails), pytrace=False)
    if all(r.status == "SKIP" for r in results):
        pytest.skip("; ".join(r.evidence for r in results))


def check_id(fn) -> str:
    return getattr(fn, "check_name", fn.__name__)
