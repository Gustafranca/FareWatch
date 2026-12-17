#!/usr/bin/env python3
"""Replay recorded fixtures into fares.raw, exactly as the Collector would publish them.

No API is called: payloads come from tests/fixtures/. Event ids and request hashes are
deterministic (derived from the fixture), so replaying twice publishes identical events and
the Normalizer must dedupe them.

  python3 scripts/replay_fixtures.py --print          # write the events as JSON lines to stdout
  python3 scripts/replay_fixtures.py --produce        # publish to Redpanda via `docker compose exec redpanda rpk`
  python3 scripts/replay_fixtures.py --produce --only malformed
  python3 scripts/replay_fixtures.py --produce --rebase    # shift fixture time so the newest fetch is today

--rebase moves every fetched_at (and Google price_history timestamps) forward by whole days so the
latest fixture fetch lands on today's date. Prices and departure dates are unchanged. Replaying on
the same day yields the same hashes, so it stays idempotent.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"
NAMESPACE = uuid.UUID("6f1b8f8e-2b8a-4a55-9d0e-2a7f3c1f0f00")
REPLAY_RUN_ID = "00000000-0000-4000-8000-000000000001"


def canonical_json(value) -> str:
    # Must match canonicalJson() in n8n/code/lib/sha256.js
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def request_hash(source: str, endpoint: str, params: dict, fetched_at: str) -> str:
    slot = datetime.fromisoformat(fetched_at).astimezone(timezone.utc).strftime("%Y-%m-%dT%H")
    return hashlib.sha256("|".join([source, endpoint, canonical_json(params), slot]).encode()).hexdigest()


def rebase_days(files) -> int:
    latest = max(datetime.fromisoformat(json.loads(p.read_text())["meta"]["fetched_at"])
                 for p in files if p.suffix == ".json")
    return (datetime.now(timezone.utc).date() - latest.astimezone(timezone.utc).date()).days


def build_event(path: Path, shift_days: int = 0) -> tuple[str, str]:
    """Return (kafka_key, message_text) for one fixture file."""
    rel = path.relative_to(FIXTURES).as_posix()
    if path.suffix == ".raw":  # malformed fixtures are published byte-for-byte
        return rel, path.read_text().strip()
    fx = json.loads(path.read_text())
    meta, payload = fx["meta"], fx["payload"]
    shifted = datetime.fromisoformat(meta["fetched_at"]).astimezone(timezone.utc) + timedelta(days=shift_days)
    fetched_at = shifted.isoformat().replace("+00:00", "Z")
    if shift_days and isinstance(payload, dict) and isinstance(payload.get("price_insights"), dict):
        payload["price_insights"]["price_history"] = [
            [ts + shift_days * 86400, price] for ts, price in payload["price_insights"].get("price_history", [])]
    rh = request_hash(meta["source"], meta["endpoint"], meta["params"], fetched_at)
    event = {
        "schema_version": "fares.raw.v1",
        "event_id": str(uuid.uuid5(NAMESPACE, rel)),
        "source": meta["source"],
        "endpoint": meta["endpoint"],
        "params": meta["params"],
        "request_hash": rh,
        "fetched_at": fetched_at,
        "watch_id": meta.get("watch_id"),
        "http_status": meta["http_status"],
        "is_test": bool(meta.get("is_test", False)),  # true only for provider test modes (Duffel sandbox)
        "payload": payload,
        "producer": {"workflow": "replay_fixtures", "run_id": REPLAY_RUN_ID},
    }
    return rh, json.dumps(event, ensure_ascii=False, separators=(",", ":"))


def fixture_files(only: str | None):
    files = sorted(p for p in FIXTURES.rglob("*") if p.is_file() and p.suffix in (".json", ".raw"))
    if only:
        files = [p for p in files if p.relative_to(FIXTURES).parts[0] == only]
    return files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--print", action="store_true")
    ap.add_argument("--produce", action="store_true")
    ap.add_argument("--only", help="fixture subfolder, e.g. malformed or serpapi_google_flights")
    ap.add_argument("--topic", default="fares.raw")
    ap.add_argument("--rebase", action="store_true", help="shift fixture time so the newest fetch is today")
    args = ap.parse_args()
    files = fixture_files(args.only)
    shift = rebase_days(fixture_files(None)) if args.rebase else 0
    events = [build_event(p, shift) for p in files]
    # The key is also sent as header fw-key: n8n's Kafka Trigger does not expose message keys, so the
    # Normalizer reads this header to keep the original key on fares.dlq.
    lines = "".join(f"{k}\t1\tfw-key\t{k}\t{v}\n" for k, v in events)
    if args.print:
        sys.stdout.write("".join(v + "\n" for _, v in events))
    if args.produce:
        cmd = ["docker", "compose", "exec", "-T", "redpanda", "rpk", "topic", "produce", args.topic,
               "-f", "%k\\t%H\\t%h{%k\\t%v\\t}%v\\n"]
        res = subprocess.run(cmd, input=lines, text=True, cwd=ROOT, capture_output=True)
        if res.returncode != 0:
            sys.exit(f"rpk produce failed: {res.stderr.strip()}")
        print(f"published {len(events)} events to {args.topic}")


if __name__ == "__main__":
    main()
