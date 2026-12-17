// Advisor validation: node --test tests/js/
const test = require('node:test');
const assert = require('node:assert');
const { validateAdvice, fixtureResponder } = require('../../n8n/code/advisor');
const schema = require('../../schemas/advisor_output.schema.json');

const signal = { signal_id: 7, watch_id: 1, route: 'GRU-LIS', departure_date: '2027-08-18', return_date: null,
  current_min_price: 3080, base_currency: 'BRL', typical_low: 3510, typical_high: 4370, pctile_vs_history: 0.0167,
  z_vs_typical: -2, drop_pct_24h: -0.0032, drop_pct_7d: -0.1743, days_to_departure: 244,
  best_window_days_min: 245, best_window_days_max: 251, below_typical: true, n_observations: 120 };

test('fixture responder output passes validation and recommends BUY', () => {
  const r = validateAdvice(fixtureResponder(signal), signal, schema);
  assert.strictEqual(r.ok, true, r.detail);
  assert.strictEqual(r.insight.recommendation, 'BUY');
});

test('WAIT when the price is above the typical range', () => {
  const s = { ...signal, current_min_price: 8310, typical_low: 5940, typical_high: 7390, z_vs_typical: 2.269,
    pctile_vs_history: 0.8917, drop_pct_7d: 0.0736, below_typical: false };
  assert.strictEqual(validateAdvice(fixtureResponder(s), s, schema).insight.recommendation, 'WAIT');
});

test('rejects non-JSON, schema violations and invented numbers', () => {
  assert.strictEqual(validateAdvice('Sure! I think you should buy.', signal, schema).reason, 'json_parse');
  const good = JSON.parse(fixtureResponder(signal));
  assert.strictEqual(validateAdvice(JSON.stringify({ ...good, recommendation: 'SELL' }), signal, schema).reason, 'schema');
  assert.strictEqual(validateAdvice(JSON.stringify({ ...good, extra: 1 }), signal, schema).reason, 'schema');
  const invented = { ...good, evidence: { ...good.evidence, current_min_price: 2999 } };
  assert.strictEqual(validateAdvice(JSON.stringify(invented), signal, schema).reason, 'evidence_mismatch');
  const unknownKey = { ...good, evidence: { savings_pct: 12 } };
  assert.strictEqual(validateAdvice(JSON.stringify(unknownKey), signal, schema).reason, 'schema');
});

test('accepts a reply wrapped in a ```json fence', () => {
  assert.strictEqual(validateAdvice('```json\n' + fixtureResponder(signal) + '\n```', signal, schema).ok, true);
});
