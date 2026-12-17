-- Reference data. Idempotent: safe to run on every `make seed`.
INSERT INTO core.dim_airport (iata, name, city, country, tz) VALUES
  ('GRU','São Paulo/Guarulhos International','São Paulo','BR','America/Sao_Paulo'),
  ('CNF','Belo Horizonte/Confins International','Belo Horizonte','BR','America/Sao_Paulo'),
  ('GIG','Rio de Janeiro/Galeão International','Rio de Janeiro','BR','America/Sao_Paulo'),
  ('LIS','Lisbon Humberto Delgado','Lisbon','PT','Europe/Lisbon'),
  ('MAD','Madrid Barajas','Madrid','ES','Europe/Madrid'),
  ('FCO','Rome Fiumicino','Rome','IT','Europe/Rome'),
  ('CDG','Paris Charles de Gaulle','Paris','FR','Europe/Paris'),
  ('PVG','Shanghai Pudong International','Shanghai','CN','Asia/Shanghai')
ON CONFLICT (iata) DO UPDATE SET name = EXCLUDED.name, city = EXCLUDED.city, country = EXCLUDED.country, tz = EXCLUDED.tz;

-- Carriers commonly seen on these routes. The Normalizer adds unknown ones on the fly.
INSERT INTO core.dim_airline (iata, name) VALUES
  ('LA','LATAM Airlines'), ('G3','GOL'), ('AD','Azul'), ('TP','TAP Air Portugal'),
  ('IB','Iberia'), ('UX','Air Europa'), ('AZ','ITA Airways'), ('AF','Air France'),
  ('KL','KLM'), ('LH','Lufthansa'), ('LX','SWISS'), ('BA','British Airways'),
  ('EK','Emirates'), ('QR','Qatar Airways'), ('TK','Turkish Airlines'), ('ET','Ethiopian Airlines'),
  ('MU','China Eastern'), ('CA','Air China'), ('AA','American Airlines'), ('DL','Delta Air Lines'), ('UA','United Airlines')
ON CONFLICT (iata) DO UPDATE SET name = EXCLUDED.name;

-- 15 origin-destination pairs: {GRU, CNF, GIG} x {LIS, MAD, FCO, CDG, PVG}.
INSERT INTO core.dim_route (origin, destination)
SELECT o, d FROM unnest(ARRAY['GRU','CNF','GIG']) o CROSS JOIN unnest(ARRAY['LIS','MAD','FCO','CDG','PVG']) d
ON CONFLICT (origin, destination) DO NOTHING;

-- Monthly quota plan (docs/PLAN.md section 5).
INSERT INTO ops.quota_plan (source, monthly_limit, reserve, unit_note) VALUES
  ('serpapi_google_flights', 250, 25, 'searches; shared by google_flights and google_flights_calendar; cached/failed refunded'),
  ('travelpayouts',         3000,  0, 'requests; self-imposed, provider has per-minute limits only'),
  ('duffel',                 150,  0, 'offer requests, test mode only'),
  ('aerodatabox',            400, 100, 'API.market units; status = 2, delay stats = 6')
ON CONFLICT (source) DO UPDATE SET monthly_limit = EXCLUDED.monthly_limit, reserve = EXCLUDED.reserve, unit_note = EXCLUDED.unit_note;
