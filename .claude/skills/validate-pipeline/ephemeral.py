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
DASHBOARD_PORT = 28501
SERVICES = ["timescaledb", "redpanda", "n8n", "dbt", "dashboard"]  # migrate + topics run as their dependencies
API_KEYS = ["SERPAPI_API_KEY", "TRAVELPAYOUTS_TOKEN", "DUFFEL_ACCESS_TOKEN", "AERODATABOX_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"]
LLM_KEY = {"anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}
COLLECTOR_ID = "FwCollector00001"  # never activated or executed here
ANALYST_ID = "FwAnalyst0000001"


def activation_ids() -> list[str]:
    """The ids `make seed` publishes (n8n/scripts/import.sh, in its order), minus the Collector."""
    import re
    txt = (REPO / "n8n" / "scripts" / "import.sh").read_text()
    m = re.search(r"for id in ([^;]+);", txt)
    ids = m.group(1).split() if m else re.findall(r"publish:workflow --id=(\w+)", txt)
    return [i for i in ids if i != COLLECTOR_ID]


def llm_provider() -> str:
    from fwcheck import env
    return (env().get("LLM_PROVIDER") or "gemini").strip().lower()  # docker-compose.yml default


def llm_key() -> str:
    return LLM_KEY.get(llm_provider(), "ANTHROPIC_API_KEY")


def advisor_mode() -> str:
    """The Advisor calls the real model only when the key for LLM_PROVIDER is set; otherwise its fixture stand-in."""
    return "live" if is_set(llm_key()) else "fixture"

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
      - --advertise-kafka-addr=internal://redpanda:9092,external://127.0.0.1:{KAFKA_PORT}
    ports: !override ["127.0.0.1:{KAFKA_PORT}:19092"]
  n8n:
    ports: !override ["127.0.0.1:{N8N_PORT}:5678"]
    environment:
      COLLECTOR_DRY_RUN: "true"
      ADVISOR_MODE: "{{ADVISOR_MODE}}"
  dbt:
    image: farewatch-dbt
  redpanda-console:
    ports: !override []
  dashboard:
    image: farewatch-dashboard
    ports: !override ["127.0.0.1:{DASHBOARD_PORT}:8501"]
"""


class Stack:
    def __init__(self):
        self.dir = pathlib.Path(tempfile.mkdtemp(prefix="fw-validation-"))
        (self.dir / "override.yml").write_text(OVERRIDE.replace("{ADVISOR_MODE}", advisor_mode()))
        self.env = dict(os.environ)
        self.env["COMPOSE_PROJECT_NAME"] = PROJECT
        self.env["COMPOSE_FILE"] = os.pathsep.join([str(REPO / "docker-compose.yml"), str(self.dir / "override.yml")])

    def compose(self, *args: str, timeout: int = 600, input: str | None = None, extra_env: dict | None = None):
        env = {**self.env, **(extra_env or {})}
        return subprocess.run(["docker", "compose", *args], cwd=REPO, env=env, input=input,
                              capture_output=True, text=True, timeout=timeout)

    @staticmethod
    def last(p: subprocess.CompletedProcess) -> str:
        lines = [ln.strip() for ln in (p.stdout + "\n" + p.stderr).splitlines() if ln.strip()]
        noise = ("Container ", "Network ", "Volume ")
        useful = [ln for ln in lines if not ln.startswith(noise)]
        errs = [ln for ln in useful if "error" in ln.lower() or "fail" in ln.lower()]
        pick = (errs or useful or lines or [f"exit {p.returncode}"])[-1]
        return mask(f"exit {p.returncode}: {pick}" if p.returncode else pick)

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
        ids = activation_ids()
        script = ("set -eu; T=$(mktemp -d); node /home/node/farewatch/scripts/render_credentials.js > $T/c.json; "
                  "n8n import:credentials --input=$T/c.json; rm -rf $T; "
                  "n8n import:workflow --separate --input=/home/node/farewatch/workflows; "
                  + "".join(f"n8n publish:workflow --id={i}; " for i in ids))
        blank = {k: "" for k in API_KEYS}
        if advisor_mode() == "live":
            blank.pop(llm_key())  # the Advisor may use the real model only when its provider's key is set
        flags = [x for k, v in blank.items() for x in ("-e", f"{k}={v}")]
        # The import is idempotent (fixed ids). It is retried because the one-off CLI container and the
        # running n8n can contend for n8n's database lock; every attempt's error is kept for the report.
        self.import_errors = []
        for _ in range(3):
            p = self.compose("run", "--rm", "-T", *flags, "--entrypoint", "sh", "n8n-import", "-c", script, timeout=600)
            if p.returncode == 0:
                break
            self.import_errors.append(self.last(p))
        if p.returncode == 0:
            # Make sure the running n8n loads the newly active workflows.
            r = self.compose("restart", "n8n", timeout=300)
            if r.returncode != 0:
                return r
            return self.compose("up", "-d", "--wait", "n8n", timeout=600)
        return p

    def run_workflow(self, wf_id: str, timeout: int = 900):
        """Execute one workflow once with the n8n CLI (one-off container on the disposable DB)."""
        assert wf_id != COLLECTOR_ID, "the Collector is never executed by validation"
        blank = [x for k in API_KEYS if not (k == llm_key() and advisor_mode() == "live")
                 for x in ("-e", f"{k}=")]
        return self.compose("run", "--rm", "-T", *blank, "-e", f"ADVISOR_MODE={advisor_mode()}",
                            "-e", "COLLECTOR_DRY_RUN=true", "--entrypoint", "n8n", "n8n-import",
                            "execute", f"--id={wf_id}", timeout=timeout)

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
