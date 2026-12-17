// Runs the Normalizer on every replayed fixture: node --test tests/js/
const test = require('node:test');
const assert = require('node:assert');
const { execFileSync } = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const { normalize } = require('../../n8n/code/normalizer');
const { sha256, requestHash } = require('../../n8n/code/lib/sha256');

const ROOT = path.resolve(__dirname, '../..');
const schemas = {
  raw: JSON.parse(fs.readFileSync(path.join(ROOT, 'schemas/fares.raw.schema.json'))),
  normalized: JSON.parse(fs.readFileSync(path.join(ROOT, 'schemas/fares.normalized.schema.json'))),
};
const ctx = { baseCurrency: 'BRL', fx: { USD: 5.4, EUR: 6.1 }, schemas, workflow: 'test', runId: '00000000-0000-4000-8000-000000000009' };
const lines = execFileSync('python3', [path.join(ROOT, 'scripts/replay_fixtures.py'), '--print'], { encoding: 'utf8', maxBuffer: 1024 * 1024 * 1024 })
  .trim().split('\n');

test('sha256 matches known vectors', () => {
  assert.strictEqual(sha256(''), 'e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855');
  assert.strictEqual(sha256('São Paulo'), require('node:crypto').createHash('sha256').update('São Paulo').digest('hex'));
});

test('JS request_hash equals the Python replay request_hash', () => {
  for (const line of lines) {
    let ev; try { ev = JSON.parse(line); } catch { continue; }
    if (ev.producer && ev.producer.workflow === 'replay_fixtures') {
      assert.strictEqual(requestHash(ev.source, ev.endpoint, ev.params, ev.fetched_at), ev.request_hash);
    }
  }
});

test('good fixtures normalize, malformed ones go to the DLQ at the expected stage', () => {
  const stages = [];
  let quotes = 0, insights = 0, history = 0, candidates = 0;
  for (const line of lines) {
    const r = normalize(line, ctx);
    const isMalformed = line.includes('"note":"malformed"') || !line.startsWith('{"schema_version":"fares.raw.v1","event_id"') || line.includes('"source":"kayak"');
    if (isMalformed) {
      assert.strictEqual(r.ok, false, 'malformed fixture must fail');
      stages.push(r.dlq.stage);
    } else {
      assert.strictEqual(r.ok, true, r.dlq && `${r.dlq.stage}: ${r.dlq.error_message}`);
      quotes += r.counts.quotes; insights += r.counts.insights; history += r.counts.history; candidates += r.counts.candidates;
    }
  }
  assert.deepStrictEqual(stages.sort(), ['currency', 'json_parse', 'payload_shape', 'schema_validation']);
  console.log({ events: lines.length, quotes, insights, history, candidates });
  assert.ok(quotes > 1000 && insights === 150 && candidates > 0);
});

test('USD Duffel offer converts to BRL with the fx table', () => {
  const duffel = lines.map((l) => { try { return JSON.parse(l); } catch { return null; } })
    .find((e) => e && e.source === 'duffel' && !(e.params.note));
  const r = normalize(duffel, ctx);
  const q = r.messages[0].quote;
  assert.strictEqual(q.price_currency, 'USD');
  assert.strictEqual(q.price_base, Math.round(812.4 * 5.4 * 100) / 100);
  assert.strictEqual(r.raw.is_test, true);
});

test('DLQ keeps the original Kafka key (fw-key header), else the event_id', () => {
  const notJson = normalize('{not json', { ...ctx, kafkaKey: 'malformed/01_not_json.raw' });
  assert.strictEqual(notJson.ok, false);
  assert.strictEqual(notJson.key, 'malformed/01_not_json.raw');
  const badEnvelope = normalize(JSON.stringify({ event_id: 'ev-1', request_hash: 'not-a-hash' }), ctx);
  assert.strictEqual(badEnvelope.ok, false);
  assert.strictEqual(badEnvelope.key, 'ev-1');
  assert.strictEqual(normalize('{not json', ctx).key, null); // workflow then falls back to dlq_id
});

test('an empty SerpApi answer is stored without records, a real provider error still goes to the DLQ', () => {
  const cal = lines.map((l) => { try { return JSON.parse(l); } catch { return null; } })
    .find((e) => e && e.params && e.params.engine === 'google_flights_calendar');
  const payload = { search_metadata: { status: 'Success' }, error: "Google Flights Calendar hasn't returned any results for this query." };
  for (const engine of ['google_flights_calendar', 'google_flights']) {
    const r = normalize({ ...cal, params: { ...cal.params, engine }, payload }, ctx);
    assert.strictEqual(r.ok, true, r.dlq && r.dlq.error_message);
    assert.strictEqual(r.messages.length, 0);
    const bad = normalize({ ...cal, params: { ...cal.params, engine }, payload: { error: 'Invalid API key.' } }, ctx);
    assert.strictEqual(bad.ok, false);
  }
});
