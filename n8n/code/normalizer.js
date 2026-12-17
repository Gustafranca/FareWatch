// FareWatch Normalizer: one fares.raw message in, typed records (or one DLQ message) out.
// Pure function, no I/O: n8n nodes around it do the Postgres writes and Kafka publishes.
// Inlined into n8n/workflows/02_normalizer.json by scripts/build_workflows.py; unit-tested in tests/.
//
// Response formats (checked 17 Dec 2026):
//   SerpApi Google Flights:          https://serpapi.com/google-flights-api
//   SerpApi price insights:          https://serpapi.com/google-flights-price-insights
//   SerpApi Google Flights Calendar: https://serpapi.com/google-flights-calendar-api
//   Travelpayouts Data API v3:       https://support.travelpayouts.com/hc/en-us/articles/203956163
//   Duffel offer requests (v2):      https://duffel.com/docs/api/offer-requests

const { validate } = require('./lib/jsonschema_lite');
const { sha256, uuid4 } = require('./lib/sha256');

class StageError extends Error {
  constructor(stage, code, message, validationErrors) {
    super(message);
    this.stage = stage;
    this.code = code;
    this.validationErrors = validationErrors || [];
  }
}

const CABINS = { 1: 'economy', 2: 'premium_economy', 3: 'business', 4: 'first' };
const round2 = (x) => Math.round(x * 100) / 100;
const isNum = (x) => typeof x === 'number' && Number.isFinite(x);

function shape(cond, code, message) {
  if (!cond) throw new StageError('payload_shape', code, message);
}

// "2027-08-18 23:30" or "2027-08-18T23:30:00+01:00" -> "2027-08-18T23:30" (local wall clock)
function localWallClock(s) {
  const m = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2})/.exec(String(s || ''));
  return m ? `${m[1]}T${m[2]}` : null;
}

function makeConverter(ctx) {
  return (amount, currency) => {
    const cur = String(currency || '').toUpperCase();
    if (!/^[A-Z]{3}$/.test(cur)) throw new StageError('currency', 'FX_CURRENCY_INVALID', `invalid currency "${currency}"`);
    const rate = cur === ctx.baseCurrency ? 1 : Number(ctx.fx[cur]);
    if (!rate) throw new StageError('currency', 'FX_RATE_MISSING', `no fx_rate ${cur}->${ctx.baseCurrency}`);
    return { price_currency: cur, fx_rate: rate, price_base: round2(amount * rate), base_currency: ctx.baseCurrency };
  };
}

// SerpApi reports "Google ... hasn't returned any results" as `error` on a Success search. It is a valid
// (and billed) empty answer: keep the raw event, produce no records.
const isEmptyResult = (p) => !!(p && p.search_metadata && p.search_metadata.status === 'Success'
  && /hasn't returned any results/i.test(String(p.error || '')));
const emptyParse = () => ({ quotes: [], insights: [], history: [], candidates: [] });

// ---------------------------------------------------------------- SerpApi google_flights
function parseSerpapiFlights(ev, conv) {
  const p = ev.payload;
  shape(p && typeof p === 'object', 'PAYLOAD_NOT_OBJECT', 'payload is not an object');
  if (isEmptyResult(p)) return emptyParse();
  shape(!p.error, 'PROVIDER_ERROR', `provider error: ${p.error}`);
  const params = ev.params;
  const currency = params.currency || 'USD'; // SerpApi default currency is USD
  const cabin = CABINS[Number(params.travel_class || 1)] || 'economy';
  const groups = [['best', p.best_flights || []], ['other', p.other_flights || []]];
  const quotes = [];
  for (const [group, list] of groups) {
    shape(Array.isArray(list), 'FLIGHTS_NOT_ARRAY', `${group}_flights is not an array`);
    list.forEach((it, i) => {
      if (it.price === undefined) return; // Google sometimes omits a price: no quote, not an error
      shape(isNum(it.price) && it.price > 0, 'PRICE_NOT_NUMBER', `${group}_flights[${i}].price is not a positive number`);
      shape(Array.isArray(it.flights) && it.flights.length > 0, 'NO_LEGS', `${group}_flights[${i}] has no flights[]`);
      const first = it.flights[0];
      const last = it.flights[it.flights.length - 1];
      const dep = localWallClock(first.departure_airport && first.departure_airport.time);
      shape(dep, 'BAD_TIME', `${group}_flights[${i}] departure time unreadable`);
      const flightNumbers = it.flights.map((f) => String(f.flight_number || '').replace(/\s+/g, ' ').trim());
      const carrier = (flightNumbers[0].split(' ')[0] || '').toUpperCase();
      quotes.push({
        watch_id: ev.watch_id,
        origin: first.departure_airport.id,
        destination: last.arrival_airport.id,
        departure_date: dep.slice(0, 10),
        return_date: null,
        trip_type: String(params.type) === '1' ? 'round_trip' : 'one_way',
        departure_local: dep,
        arrival_local: localWallClock(last.arrival_airport.time),
        airline_iata: /^[A-Z0-9]{2,3}$/.test(carrier) ? carrier : null,
        airline_name: first.airline || null,
        flight_numbers: flightNumbers,
        stops: Array.isArray(it.layovers) ? it.layovers.length : it.flights.length - 1,
        duration_min: isNum(it.total_duration) ? it.total_duration : null,
        cabin,
        price_amount: it.price,
        ...conv(it.price, currency),
        result_group: group,
        _offer_key: `${flightNumbers.join('/')}|${dep}`,
      });
    });
  }
  const out = { quotes, insights: [], history: [], candidates: [] };
  const pi = p.price_insights;
  if (pi && ev.watch_id) {
    const range = Array.isArray(pi.typical_price_range) ? pi.typical_price_range : [null, null];
    const c = (x) => (isNum(x) ? conv(x, currency).price_base : null);
    out.insights.push({ watch_id: ev.watch_id, lowest_price: c(pi.lowest_price), price_level: pi.price_level || null,
      typical_low: c(range[0]), typical_high: c(range[1]), base_currency: conv(1, currency).base_currency,
      _departure_date: params.outbound_date });
    (pi.price_history || []).forEach((pt) => {
      if (Array.isArray(pt) && isNum(pt[0]) && isNum(pt[1])) {
        out.history.push({ watch_id: ev.watch_id, observed_at: new Date(pt[0] * 1000).toISOString(),
          price_base: c(pt[1]), base_currency: conv(1, currency).base_currency, _departure_date: params.outbound_date });
      }
    });
  }
  return out;
}

// ---------------------------------------------------------------- SerpApi google_flights_calendar
function parseSerpapiCalendar(ev, conv) {
  const p = ev.payload;
  if (isEmptyResult(p)) return emptyParse();
  shape(p && Array.isArray(p.prices), 'NO_PRICES', 'calendar payload has no prices[]');
  const currency = ev.params.currency || 'USD';
  const rows = p.prices.filter((x) => isNum(x.price) && /^\d{4}-\d{2}-\d{2}$/.test(x.outbound_date || ''));
  rows.sort((a, b) => a.price - b.price || a.outbound_date.localeCompare(b.outbound_date));
  return { quotes: [], insights: [], history: [],
    candidates: rows.slice(0, 2).map((x) => ({ watch_id: ev.watch_id, departure_date: x.outbound_date,
      return_date: x.return_date || null, discovered_price: conv(x.price, currency).price_base,
      base_currency: conv(1, currency).base_currency, discovered_by: 'serpapi_calendar' })) };
}

// ---------------------------------------------------------------- Travelpayouts v3
function parseTravelpayouts(ev, conv) {
  const p = ev.payload;
  shape(p && p.success === true, 'PROVIDER_ERROR', `travelpayouts success=${p && p.success}: ${p && p.error}`);
  const data = Array.isArray(p.data) ? p.data : Object.values(p.data || {});
  const currency = p.currency || ev.params.currency;
  const quotes = data.map((o, i) => {
    shape(isNum(o.price) && o.price > 0, 'PRICE_NOT_NUMBER', `data[${i}].price is not a positive number`);
    const dep = localWallClock(o.departure_at);
    shape(dep, 'BAD_TIME', `data[${i}].departure_at unreadable`);
    const carrier = String(o.airline || '').toUpperCase();
    return {
      watch_id: ev.watch_id,
      origin: (o.origin_airport || ev.params.origin || '').toUpperCase(),
      destination: (o.destination_airport || ev.params.destination || '').toUpperCase(),
      departure_date: dep.slice(0, 10), return_date: null, trip_type: 'one_way',
      departure_local: dep, arrival_local: null,
      airline_iata: /^[A-Z0-9]{2,3}$/.test(carrier) ? carrier : null, airline_name: null,
      flight_numbers: o.flight_number ? [`${carrier} ${o.flight_number}`] : [],
      stops: Number.isInteger(o.transfers) ? o.transfers : 0,
      duration_min: isNum(o.duration_to) && o.duration_to > 0 ? o.duration_to : (isNum(o.duration) && o.duration > 0 ? o.duration : null),
      cabin: 'economy', price_amount: o.price, ...conv(o.price, currency), result_group: 'cached',
      _offer_key: `${carrier}${o.flight_number}|${dep}|${o.origin_airport}`,
    };
  });
  let candidates = [];
  if (ev.endpoint.endsWith('/grouped_prices') && ev.watch_id) {
    candidates = [...quotes].sort((a, b) => a.price_base - b.price_base).slice(0, 2).map((q) => ({
      watch_id: ev.watch_id, departure_date: q.departure_date, return_date: null,
      discovered_price: q.price_base, base_currency: q.base_currency, discovered_by: 'travelpayouts' }));
  }
  return { quotes, insights: [], history: [], candidates };
}

// ---------------------------------------------------------------- Duffel (test mode)
function parseIsoDuration(s) {
  const m = /^P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?$/.exec(String(s || ''));
  return m ? (Number(m[1] || 0) * 1440 + Number(m[2] || 0) * 60 + Number(m[3] || 0)) || null : null;
}

function parseDuffel(ev, conv) {
  const d = ev.payload && ev.payload.data;
  shape(d && Array.isArray(d.offers), 'NO_OFFERS', 'duffel payload has no data.offers[]');
  const quotes = d.offers.map((o, i) => {
    const amount = Number(o.total_amount);
    shape(amount > 0, 'PRICE_NOT_NUMBER', `offers[${i}].total_amount is not a positive number`);
    const sl = (o.slices || [])[0];
    shape(sl && Array.isArray(sl.segments) && sl.segments.length, 'NO_LEGS', `offers[${i}] has no segments`);
    const seg0 = sl.segments[0];
    const segN = sl.segments[sl.segments.length - 1];
    const dep = localWallClock(seg0.departing_at);
    const fns = sl.segments.map((s) => `${s.marketing_carrier.iata_code} ${s.marketing_carrier_flight_number}`);
    return {
      watch_id: ev.watch_id, origin: seg0.origin.iata_code, destination: segN.destination.iata_code,
      departure_date: dep.slice(0, 10), return_date: null, trip_type: 'one_way', departure_local: dep,
      arrival_local: localWallClock(segN.arriving_at),
      airline_iata: (o.owner && o.owner.iata_code) || null, airline_name: (o.owner && o.owner.name) || null,
      flight_numbers: fns, stops: sl.segments.length - 1, duration_min: parseIsoDuration(sl.duration),
      cabin: d.cabin_class || 'economy', price_amount: amount, ...conv(amount, o.total_currency),
      result_group: 'other', _offer_key: `${o.id}`,
    };
  });
  return { quotes, insights: [], history: [], candidates: [] };
}

// ---------------------------------------------------------------- entry point
function normalize(messageText, ctx) {
  // ctx: { baseCurrency, fx: {CUR: rate}, schemas: {raw, normalized}, workflow, runId, now }
  let ev = null;
  try {
    try {
      ev = typeof messageText === 'string' ? JSON.parse(messageText) : messageText;
    } catch (e) {
      throw new StageError('json_parse', 'NOT_JSON', `message is not valid JSON: ${e.message}`);
    }
    const errs = validate(ctx.schemas.raw, ev);
    if (errs.length) throw new StageError('schema_validation', 'SCHEMA_INVALID', `${errs.length} schema error(s): ${errs[0].path} ${errs[0].message}`, errs);

    const conv = makeConverter(ctx);
    let parsed;
    if (ev.source === 'serpapi_google_flights') {
      parsed = ev.params.engine === 'google_flights_calendar' ? parseSerpapiCalendar(ev, conv) : parseSerpapiFlights(ev, conv);
    } else if (ev.source === 'travelpayouts') parsed = parseTravelpayouts(ev, conv);
    else if (ev.source === 'duffel') parsed = parseDuffel(ev, conv);
    else parsed = { quotes: [], insights: [], history: [], candidates: [] }; // aerodatabox: raw only for now

    const base = { schema_version: 'fares.normalized.v1', request_hash: ev.request_hash, source: ev.source,
      fetched_at: ev.fetched_at, is_test: ev.is_test };
    const messages = [];
    for (const q of parsed.quotes) {
      const { _offer_key, ...quote } = q;
      messages.push({ ...base, record_type: 'fare_quote', record_id: sha256(`${ev.request_hash}|${_offer_key}`), quote });
    }
    for (const ins of parsed.insights) {
      const { _departure_date, ...insight } = ins;
      messages.push({ ...base, record_type: 'price_insight', record_id: sha256(`${ev.request_hash}|insight`), insight,
        departure_date: _departure_date });
    }
    for (const h of parsed.history) {
      const { _departure_date, ...point } = h;
      messages.push({ ...base, record_type: 'price_history_point',
        record_id: sha256(`hist|${point.watch_id}|${_departure_date}|${point.observed_at}`), point,
        departure_date: _departure_date });
    }
    for (const m of messages) {
      const { departure_date, ...checked } = m; // departure_date is a DB-only helper on insight/history records
      const e2 = validate(ctx.schemas.normalized, checked);
      if (e2.length) throw new StageError('payload_shape', 'NORMALIZED_INVALID', `normalized ${m.record_type}: ${e2[0].path} ${e2[0].message}`, e2);
    }
    return {
      ok: true,
      request_hash: ev.request_hash,
      raw: { event_id: ev.event_id, source: ev.source, endpoint: ev.endpoint, params: ev.params,
        request_hash: ev.request_hash, watch_id: ev.watch_id, http_status: ev.http_status, is_test: ev.is_test,
        fetched_at: ev.fetched_at, payload: ev.payload },
      messages,
      candidates: parsed.candidates,
      counts: { quotes: parsed.quotes.length, insights: parsed.insights.length, history: parsed.history.length,
        candidates: parsed.candidates.length },
    };
  } catch (e) {
    if (!(e instanceof StageError)) e = new StageError('payload_shape', 'PARSER_EXCEPTION', String(e && e.message || e));
    return {
      ok: false,
      dlq: { schema_version: 'fares.dlq.v1', dlq_id: uuid4(), failed_at: ctx.now || new Date().toISOString(),
        stage: e.stage, error_code: e.code, error_message: String(e.message).slice(0, 2000),
        validation_errors: e.validationErrors.slice(0, 20), original_topic: 'fares.raw',
        original_partition: null, original_offset: null,
        original_message: ev !== null ? ev : messageText, workflow: ctx.workflow || 'normalizer', run_id: ctx.runId || uuid4() },
      // fares.dlq keeps the original Kafka key (passed in as ctx.kafkaKey from the fw-key header,
      // because n8n's Kafka Trigger does not expose keys); else the event_id; else the dlq_id.
      key: (typeof ctx.kafkaKey === 'string' && ctx.kafkaKey) || (ev && typeof ev.event_id === 'string' && ev.event_id) || null,
    };
  }
}

module.exports = { normalize, StageError };
