"""Schema tests: every fixture event and every normalized record is checked with the reference
`jsonschema` library, and the n8n Code-node validator (n8n/code/lib/jsonschema_lite.js) must agree."""
import json
import subprocess
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = {p.name.replace(".schema.json", ""): json.loads(p.read_text()) for p in (ROOT / "schemas").glob("*.schema.json")}
FORMAT_CHECKER = jsonschema.Draft202012Validator.FORMAT_CHECKER


def replay_events():
    out = subprocess.run(["python3", str(ROOT / "scripts/replay_fixtures.py"), "--print"], capture_output=True, text=True, check=True)
    return out.stdout.strip().split("\n")


def js_verdicts(lines):
    script = """
const { validate } = require('./n8n/code/lib/jsonschema_lite');
const schema = require('./schemas/fares.raw.schema.json');
const lines = require('fs').readFileSync(0, 'utf8').trim().split('\\n');
console.log(JSON.stringify(lines.map((l) => { try { return validate(schema, JSON.parse(l)).length === 0; } catch { return null; } })));
"""
    out = subprocess.run(["node", "-e", script], input="\n".join(lines), capture_output=True, text=True, check=True, cwd=ROOT)
    return json.loads(out.stdout)


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_schema_is_valid_draft_2020_12(name):
    jsonschema.Draft202012Validator.check_schema(SCHEMAS[name])


def test_js_validator_agrees_with_jsonschema_on_every_fixture():
    lines = replay_events()
    verdicts = js_verdicts(lines)
    validator = jsonschema.Draft202012Validator(SCHEMAS["fares.raw"], format_checker=FORMAT_CHECKER)
    valid = 0
    for line, js_ok in zip(lines, verdicts):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            assert js_ok is None
            continue
        py_ok = validator.is_valid(event)
        assert py_ok == js_ok, f"validators disagree on {event.get('event_id')}"
        valid += py_ok
    assert valid == len(lines) - 2  # 01_not_json and 02_bad_envelope are the only envelope failures


def test_normalized_records_match_schema():
    script = """
const fs = require('fs');
const { normalize } = require('./n8n/code/normalizer');
const schemas = { raw: require('./schemas/fares.raw.schema.json'), normalized: require('./schemas/fares.normalized.schema.json') };
const out = [];
for (const l of fs.readFileSync(0, 'utf8').trim().split('\\n')) {
  const r = normalize(l, { baseCurrency: 'BRL', fx: { USD: 5.4 }, schemas });
  if (r.ok) r.messages.forEach(({ departure_date, ...m }) => out.push(m)); else out.push({ __dlq: r.dlq });
}
console.log(JSON.stringify(out));
"""
    res = subprocess.run(["node", "-e", script], input="\n".join(replay_events()), capture_output=True, text=True, check=True, cwd=ROOT)
    records = json.loads(res.stdout)
    norm = jsonschema.Draft202012Validator(SCHEMAS["fares.normalized"], format_checker=FORMAT_CHECKER)
    dlq = jsonschema.Draft202012Validator(SCHEMAS["fares.dlq"], format_checker=FORMAT_CHECKER)
    n_dlq = 0
    for r in records:
        if "__dlq" in r:
            dlq.validate(r["__dlq"])
            n_dlq += 1
        else:
            norm.validate(r)
    assert n_dlq == 4 and len(records) > 900
