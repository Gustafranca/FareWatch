-- Test-only fx rate so the USD Duffel fixture converts. Real rates are yours to maintain in core.fx_rate.
INSERT INTO core.fx_rate (currency, base_currency, valid_from, rate, source)
VALUES ('USD', 'BRL', DATE '2026-01-01', 5.40, 'test-fixture')
ON CONFLICT DO NOTHING;
