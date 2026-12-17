---
name: validate-infra
description: Use to check that the FareWatch Docker stack is up — every compose service running and healthy, ports reachable, n8n /healthz, Redpanda Console and dashboard HTTP 200.
---

# validate-infra

Run from the repository root after `make up`:

```bash
python3 .claude/skills/validate-infra/check.py            # add --json out.json to save results
```

Checks (one PASS/FAIL/SKIP line each, with the command and the key output line):

- `infra.docker_available`: the Docker daemon answers.
- `infra.service.<name>`: every service from `docker compose config`. Long-running services must be `running` and `healthy`; one-shot jobs (no healthcheck, no restart policy: `migrate`, `topics`) must have exited 0.
- `infra.port.<service>.<port>`: every published port accepts a TCP connection.
- `infra.n8n_healthz`: `GET :5678/healthz` returns 200 `{"status":"ok"}`.
- `infra.redpanda_console.*`: `GET :8080/admin/health` and `GET :8080/` return 200.
- `infra.dashboard_*`: `GET :8501/_stcore/health` returns `ok` and `GET :8501/` returns 200.

Exit code is 1 if any check FAILs. Read-only: it changes nothing.

Reading failures: `state=exited` or `health=unhealthy` → `docker compose logs <service>`; a closed port with a healthy service usually means the port mapping changed in `docker-compose.yml`.
A failing check is a finding: report it, do not change application code to make it pass.
