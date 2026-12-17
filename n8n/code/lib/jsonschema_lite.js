// Minimal JSON Schema (draft 2020-12) validator for the keywords FareWatch's schemas use.
// n8n has no JSON Schema node and Code nodes cannot load npm packages by default, so this
// file is inlined into the Normalizer's Code node by scripts/build_workflows.py.
// tests/test_validator.py checks it against the reference `jsonschema` library on every fixture.
// Supported: type, const, enum, required, properties, additionalProperties, propertyNames,
// minProperties, items, minItems, maxItems, minLength, maxLength, pattern, minimum, maximum,
// exclusiveMinimum, oneOf, $ref (local "#/$defs/..." and absolute $id refs), format (date, date-time, uuid).

const FORMATS = {
  date: (s) => /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(Date.parse(s + 'T00:00:00Z')),
  'date-time': (s) => /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})$/i.test(s) && !Number.isNaN(Date.parse(s)),
  uuid: (s) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s),
};

function typeOf(v) {
  if (v === null) return 'null';
  if (Array.isArray(v)) return 'array';
  if (typeof v === 'number') return Number.isInteger(v) ? 'integer' : 'number';
  return typeof v;
}

function typeMatches(expected, v) {
  const t = typeOf(v);
  return expected === t || (expected === 'number' && t === 'integer');
}

function resolveRef(ref, root, registry) {
  if (ref.startsWith('#/')) {
    return ref.slice(2).split('/').reduce((node, key) => node[key], root);
  }
  if (registry && registry[ref]) return registry[ref];
  throw new Error('unresolvable $ref ' + ref);
}

function validate(schema, value, opts = {}) {
  const root = opts.root || schema;
  const registry = opts.registry || {};
  const errors = [];
  walk(schema, value, '', root);
  return errors;

  function err(path, message) {
    errors.push({ path: path || '/', message });
  }

  function walk(s, v, path, rootNow) {
    if (s === true || s === undefined) return;
    if (s === false) return err(path, 'not allowed');
    if (s.$ref) {
      const target = resolveRef(s.$ref, rootNow, registry);
      const nextRoot = s.$ref.startsWith('#/') ? rootNow : target;
      walk(target, v, path, nextRoot);
    }
    if (s.type !== undefined) {
      const types = Array.isArray(s.type) ? s.type : [s.type];
      if (!types.some((t) => typeMatches(t, v))) return err(path, `expected ${types.join('|')}, got ${typeOf(v)}`);
    }
    if ('const' in s && JSON.stringify(s.const) !== JSON.stringify(v)) err(path, `must equal ${JSON.stringify(s.const)}`);
    if (s.enum && !s.enum.some((e) => JSON.stringify(e) === JSON.stringify(v))) err(path, `must be one of ${JSON.stringify(s.enum)}`);
    const t = typeOf(v);
    if (t === 'string') {
      if (s.minLength !== undefined && v.length < s.minLength) err(path, `shorter than ${s.minLength}`);
      if (s.maxLength !== undefined && v.length > s.maxLength) err(path, `longer than ${s.maxLength}`);
      if (s.pattern && !new RegExp(s.pattern, 'u').test(v)) err(path, `does not match ${s.pattern}`);
      if (s.format && FORMATS[s.format] && !FORMATS[s.format](v)) err(path, `not a valid ${s.format}`);
    }
    if (t === 'number' || t === 'integer') {
      if (s.minimum !== undefined && v < s.minimum) err(path, `below minimum ${s.minimum}`);
      if (s.maximum !== undefined && v > s.maximum) err(path, `above maximum ${s.maximum}`);
      if (s.exclusiveMinimum !== undefined && v <= s.exclusiveMinimum) err(path, `must be > ${s.exclusiveMinimum}`);
    }
    if (t === 'array') {
      if (s.minItems !== undefined && v.length < s.minItems) err(path, `fewer than ${s.minItems} items`);
      if (s.maxItems !== undefined && v.length > s.maxItems) err(path, `more than ${s.maxItems} items`);
      if (s.items) v.forEach((item, i) => walk(s.items, item, `${path}/${i}`, rootNow));
    }
    if (t === 'object') {
      const keys = Object.keys(v);
      (s.required || []).forEach((k) => { if (!(k in v)) err(`${path}/${k}`, 'is required'); });
      if (s.minProperties !== undefined && keys.length < s.minProperties) err(path, `fewer than ${s.minProperties} properties`);
      const props = s.properties || {};
      keys.forEach((k) => {
        if (s.propertyNames) walk(s.propertyNames, k, `${path}/${k}`, rootNow);
        if (k in props) walk(props[k], v[k], `${path}/${k}`, rootNow);
        else if (s.additionalProperties === false) err(`${path}/${k}`, 'is not allowed');
        else if (typeof s.additionalProperties === 'object') walk(s.additionalProperties, v[k], `${path}/${k}`, rootNow);
      });
    }
    if (s.oneOf) {
      const passing = s.oneOf.filter((sub) => validate(sub, v, { root: rootNow, registry }).length === 0).length;
      if (passing !== 1) err(path, `must match exactly one schema in oneOf (matched ${passing})`);
    }
  }
}

module.exports = { validate };
