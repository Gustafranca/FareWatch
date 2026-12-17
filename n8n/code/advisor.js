// FareWatch Advisor helpers: the prompt, strict validation of the model's reply, and a
// deterministic fixture responder used in tests/CI instead of calling the LLM.
// Inlined into n8n/workflows/04_advisor.json by scripts/build_workflows.py.
const { validate } = require('./lib/jsonschema_lite');

const EVIDENCE_KEYS = ['current_min_price', 'typical_low', 'typical_high', 'pctile_vs_history', 'z_vs_typical',
  'drop_pct_24h', 'drop_pct_7d', 'days_to_departure', 'best_window_days_min', 'best_window_days_max', 'n_observations'];

const SYSTEM_PROMPT = `You are FareWatch's flight-fare advisor. You receive ONE JSON object of signals that were
computed in SQL for one route and departure date. Decide whether the traveller should BUY now, WAIT, or WATCH.

Rules:
- Never compute, round, estimate or invent a number. Every number you mention must be copied exactly from the signals.
- "evidence" maps signal names to the exact values you were given. Only these names are allowed:
  ${EVIDENCE_KEYS.join(', ')}.
- "route" and "dates" must be copied from the signals ("route", "departure_date", and return_date null for one-way).
- BUY: the price is low for this route and date (for example below_typical is true, a low pctile_vs_history, or a recent drop).
- WAIT: the price is high versus its history or typical range and there is time left before the best buying window.
- WATCH: the evidence is mixed or thin.
- confidence is your confidence from 0 to 1. Give 1 to 4 short reasons (max 280 characters each) in plain English.

Reply with ONLY this JSON object, no prose and no code fences:
{"route": "GRU-LIS", "dates": {"departure_date": "YYYY-MM-DD", "return_date": null},
 "recommendation": "BUY|WAIT|WATCH", "confidence": 0.0, "reasons": ["..."], "evidence": {"current_min_price": 0}}`;

function userPrompt(signal) {
  const { signal_id, as_of, ...visible } = signal;
  return 'Signals:\n' + JSON.stringify(visible, null, 2) + '\nRespond with the JSON object only.';
}

function numbersEqual(a, b) {
  if (a === null || b === null || a === undefined || b === undefined) return a === b || (a == null && b == null);
  return Math.abs(Number(a) - Number(b)) <= 1e-6 * Math.max(1, Math.abs(Number(b)));
}

// Returns { ok: true, insight } or { ok: false, reason: 'json_parse'|'schema'|'evidence_mismatch', detail }
function validateAdvice(text, signal, schema) {
  let obj;
  try {
    const cleaned = String(text || '').trim().replace(/^```(?:json)?\s*/i, '').replace(/\s*```$/, '');
    obj = JSON.parse(cleaned);
  } catch (e) {
    return { ok: false, reason: 'json_parse', detail: String(e.message).slice(0, 500) };
  }
  const errs = validate(schema, obj);
  if (errs.length) return { ok: false, reason: 'schema', detail: errs.slice(0, 5).map((e) => `${e.path} ${e.message}`).join('; ') };
  if (obj.route !== signal.route) return { ok: false, reason: 'evidence_mismatch', detail: `route ${obj.route} != ${signal.route}` };
  if (obj.dates.departure_date !== signal.departure_date || obj.dates.return_date !== (signal.return_date || null)) {
    return { ok: false, reason: 'evidence_mismatch', detail: 'dates do not match the signal' };
  }
  for (const [k, v] of Object.entries(obj.evidence)) {
    if (!numbersEqual(v, signal[k])) {
      return { ok: false, reason: 'evidence_mismatch', detail: `evidence.${k}=${v} but the signal says ${signal[k]}` };
    }
  }
  return { ok: true, insight: obj };
}

// Deterministic stand-in for the LLM (ADVISOR_MODE=fixture). Same reply format, no network call.
function fixtureResponder(signal) {
  const s = signal;
  let rec = 'WATCH';
  if (s.below_typical || (s.pctile_vs_history !== null && s.pctile_vs_history <= 0.2) || (s.drop_pct_7d !== null && s.drop_pct_7d <= -0.1)) rec = 'BUY';
  else if ((s.z_vs_typical !== null && s.z_vs_typical > 1) || (s.pctile_vs_history !== null && s.pctile_vs_history >= 0.7)) rec = 'WAIT';
  const evidence = {};
  for (const k of ['current_min_price', 'typical_low', 'typical_high', 'pctile_vs_history', 'z_vs_typical', 'drop_pct_7d', 'days_to_departure', 'best_window_days_min', 'best_window_days_max']) {
    if (s[k] !== undefined) evidence[k] = s[k];
  }
  const reasons = {
    BUY: [`The cheapest fare (${s.current_min_price} ${s.base_currency}) is below Google's typical range of ${s.typical_low}–${s.typical_high}.`,
      s.pctile_vs_history ? `Only ${Math.round(s.pctile_vs_history * 100)}% of past observations for this date were cheaper.`
        : 'No past observation for this date was cheaper.'],
    WAIT: [`The cheapest fare (${s.current_min_price} ${s.base_currency}) is above Google's typical range of ${s.typical_low}–${s.typical_high}.`,
      `The best buying window is ${s.best_window_days_min}–${s.best_window_days_max} days before departure; it is ${s.days_to_departure} days now.`],
    WATCH: ['Signals are mixed: the price is inside its typical range with no strong recent move.'],
  }[rec];
  const confidence = rec === 'WATCH' ? 0.5 : (rec === 'BUY' && s.below_typical ? 0.8 : 0.7);
  return JSON.stringify({ route: s.route, dates: { departure_date: s.departure_date, return_date: null },
    recommendation: rec, confidence, reasons, evidence });
}

module.exports = { SYSTEM_PROMPT, userPrompt, validateAdvice, fixtureResponder, EVIDENCE_KEYS };
