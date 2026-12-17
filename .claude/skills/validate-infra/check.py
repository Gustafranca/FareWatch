#!/usr/bin/env python3
"""validate-infra: every compose service is up and healthy, published ports answer,
n8n /healthz is OK, Redpanda Console is up, the dashboard returns HTTP 200."""
import json
import pathlib
import socket
import sys
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
from fwcheck import FAIL, PASS, SKIP, Suite, check, named, sh  # noqa: E402

# Local URLs: never go through an outbound proxy.
_HTTP = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(url: str, timeout: float = 5.0) -> tuple[int, str]:
    try:
        with _HTTP.open(url, timeout=timeout) as r:
            return r.status, r.read(2000).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(500).decode("utf-8", "replace")


def compose_config() -> dict:
    p = sh(["docker", "compose", "config", "--format", "json"])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "docker compose config failed")
    return json.loads(p.stdout)


def compose_ps() -> dict[str, dict]:
    p = sh(["docker", "compose", "ps", "-a", "--format", "json"])
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip())
    rows = [json.loads(line) for line in p.stdout.splitlines() if line.strip().startswith("{")]
    return {r["Service"]: r for r in rows if "oneoff=True" not in r.get("Labels", "")}


@named("infra.docker_available")
def docker_available():
    p = sh(["docker", "info", "--format", "{{.ServerVersion}}"])
    return check("infra.docker_available", p.returncode == 0, "docker info --format {{.ServerVersion}}",
                 f"server {p.stdout.strip()}" if p.returncode == 0 else p.stderr.strip()[:200])


@named("infra.services")
def services():
    cfg, ps = compose_config()["services"], compose_ps()
    out = []
    for name, svc in sorted(cfg.items()):
        n = f"infra.service.{name}"
        cmd = f"docker compose ps -a {name}"
        row = ps.get(name)
        if row is None:
            out.append(FAIL(n, cmd, "no container (service never started)"))
            continue
        state, health, code = row.get("State"), row.get("Health") or "-", row.get("ExitCode")
        if svc.get("healthcheck") or svc.get("restart"):
            ok = state == "running" and (health == "healthy" or not svc.get("healthcheck"))
            out.append(check(n, ok, cmd, f"state={state} health={health}"))
        else:  # one-shot job (migrate, topics): must have finished cleanly
            out.append(check(n, state == "exited" and code == 0, cmd, f"one-shot state={state} exit={code}"))
    return out


@named("infra.ports")
def ports():
    out = []
    for name, svc in sorted(compose_config()["services"].items()):
        for p in svc.get("ports", []):
            host, port = p.get("host_ip") or "127.0.0.1", int(p["published"])
            n = f"infra.port.{name}.{port}"
            try:
                with socket.create_connection((host, port), timeout=3):
                    out.append(PASS(n, f"tcp connect {host}:{port}", "open"))
            except OSError as e:
                out.append(FAIL(n, f"tcp connect {host}:{port}", f"{e.__class__.__name__}: {e}"))
    return out or [SKIP("infra.ports", "no published ports in compose config")]


@named("infra.n8n_healthz")
def n8n_healthz():
    url = "http://127.0.0.1:5678/healthz"
    code, body = http_get(url)
    ok = code == 200 and '"ok"' in body.replace(" ", "")
    return check("infra.n8n_healthz", ok, f"GET {url}", f"HTTP {code} {body.strip()[:80]}")


@named("infra.redpanda_console")
def redpanda_console():
    out = []
    for url in ("http://127.0.0.1:8080/admin/health", "http://127.0.0.1:8080/"):
        code, body = http_get(url)
        out.append(check(f"infra.redpanda_console{'.health' if 'admin' in url else '.ui'}", code == 200,
                         f"GET {url}", f"HTTP {code}"))
    return out


@named("infra.dashboard_http")
def dashboard_http():
    out = []
    code, body = http_get("http://127.0.0.1:8501/_stcore/health")
    out.append(check("infra.dashboard_health", code == 200 and body.strip() == "ok",
                     "GET http://127.0.0.1:8501/_stcore/health", f"HTTP {code} {body.strip()[:40]}"))
    code, body = http_get("http://127.0.0.1:8501/")
    out.append(check("infra.dashboard_http", code == 200, "GET http://127.0.0.1:8501/", f"HTTP {code}"))
    return out


CHECKS = [docker_available, services, ports, n8n_healthz, redpanda_console, dashboard_http]
SUITE = Suite("validate-infra", CHECKS, stop_on_fail=False)

if __name__ == "__main__":
    sys.exit(SUITE.main())
