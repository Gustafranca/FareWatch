"""A disposable copy of the FareWatch stack for validate-pipeline.

Same images and compose file as the real stack, but a separate compose project
(`farewatch-validation`) with its own volumes and shifted host ports, so replaying fixtures
never touches the main database or topics. `down()` removes its containers AND volumes.

No third-party API can be called from it:
- API keys are blanked for the credential import (only the Normalizer and, once built, the
  insight workflows are activated; the Collector is never activated here);
- COLLECTOR_DRY_RUN=true is set on n8n as a second guard.
"""
from __future__ import annotations

import os
import pathlib
import subprocess
import tempfile

import sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[3] / "scripts" / "validation"))
from fwcheck import REPO, is_set, mask  # noqa: E402

PROJECT = "farewatch-validation"
PG_PORT = 25432
KAFKA_PORT = 29092
N8N_PORT = 25678
SERVICES = ["timescaledb", "redpanda", "n8n", "dbt"]  # migrate + topics run as their dependencies
API_KEYS = ["SERPAPI_API_KEY", "TRAVELPAYOUTS_TOKEN", "DUFFEL_ACCESS_TOKEN", "AERODATABOX_API_KEY", "ANTHROPIC_API_KEY"]
# Workflows to activate here. The Collector (FwCollector00001) is deliberately absent.
ACTIVATE = {
    "02": "FwNormalizer0001",
}

OVERRIDE = f"""
services:
  timescaledb:
    ports: !override ["127.0.0.1:{PG_PORT}:5432"]
  redpanda:
    command: !override
      - redpanda
      - start
      - --mode=dev-container
      - --smp=1
      - --kafka-addr=internal://0.0.0.0:9092,external://0.0.0.0:19092
      - --advertise-kafka-addr=internal://redpanda:9092,external://localhost:{KAFKA_PORT}
    ports: !override ["127.0.0.1:{KAFKA_PORT}:19092"]
  n8n:
    ports: !override ["127.0.0.1:{N8N_PORT}:5678"]
    environment:
      COLLECTOR_DRY_RUN: "true"
  dbt:
    image: farewatch-dbt
  redpanda-console:
    ports: !override []
  dashboard:
    image: farewatch-dashboard
    ports: !override []
"""


class Stack:
    def __init__(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="fw-validation-"))
        (self.dir / "override.yml").write_text(OVERRIDE)
        self.env = dict(os.environ)
        self.env["COMPOSE_PROJECT_NAME"] = PROJECT
        self.env["COMPOSE_FILE"] = os.pathsep.join([str(REPO / "docker-compose.yml"), str(self.dir / "override.yml")])

    def compose(self, *args: str, timeout: int = 600, input: str | None = None, extra_env: dict | None = None):
        env = {**self.env, **(extra_env or {})}
        return subprocess.run(["docker", "compose", *args], cwd=REPO, env=env, input=input,
                              capture_output=True, text=True, timeout=timeout)

    @staticmethod
    def last(p: subprocess.CompletedProcess) -> str:
        lines = [ln for ln in (p.stdout + "\n" + p.stderr).splitlines() if ln.strip()]
        return mask(lines[-1].strip() if lines else f"exit {p.returncode}")

    def up(self):
        return self.compose("up", "-d", "--wait", *SERVICES, timeout=900)

    def seed(self):
        p = self.compose("run", "--rm", "-T", "seed", timeout=300)
        if p.returncode != 0:
            return p
        # Test-only FX rate so the USD Duffel fixture converts (tests/seed/fx_test.sql), into this stack only.
        return self.compose("exec", "-T", "timescaledb", "sh", "-c",
                            'psql -v ON_ERROR_STOP=1 -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
                            input=(REPO / "tests" / "seed" / "fx_test.sql").read_text())

    def import_n8n(self, built: list[str]):
        ids = [ACTIVATE[k] for k in ACTIVATE if k in built]
        script = ("set -eu; T=$(mktemp -d); node /home/node/farewatch/scripts/render_credentials.js > $T/c.json; "
                  "n8n import:credentials --input=$T/c.json; rm -rf $T; "
                  "n8n import:workflow --separate --input=/home/node/farewatch/workflows; "
                  + "".join(f"n8n publish:workflow --id={i}; " for i in ids))
        blank = {k: "" for k in API_KEYS}
        if is_set("ANTHROPIC_API_KEY") and "04" in built:
            blank.pop("ANTHROPIC_API_KEY")  # the Advisor may use the real model only when a key is set
        flags = [x for k, v in blank.items() for x in ("-e", f"{k}={v}")]
        p = self.compose("run", "--rm", "-T", *flags, "--entrypoint", "sh", "n8n-import", "-c", script, timeout=600)
        if p.returncode == 0:
            # Make sure the running n8n loads the newly active workflows.
            r = self.compose("restart", "n8n", timeout=300)
            if r.returncode != 0:
                return r
            return self.compose("up", "-d", "--wait", "n8n", timeout=600)
        return p

    def down(self):
        return self.compose("--profile", "tools", "down", "-v", "--remove-orphans", timeout=300)

    def remove_tempdir(self):
        try:
            for f in self.dir.iterdir():
                f.unlink()
            self.dir.rmdir()
        except OSError:
            pass

    def leftovers(self) -> list[str]:
        out = []
        for kind in ("ps", "volume ls", "network ls"):
            cmd = ["docker", *kind.split(), "-q", "--filter", f"label=com.docker.compose.project={PROJECT}"]
            if kind == "ps":
                cmd.insert(2, "-a")
            p = subprocess.run(cmd, capture_output=True, text=True)
            out += [f"{kind.split()[0]}:{x}" for x in p.stdout.split()]
        return out
