-- gustavo's watchlist (17 Dec 2026): one-way, any stops, cheapest day from 1 Aug 2027.
INSERT INTO core.watchlist (destination, origins, calendar_origin, window_start, window_end, trip_length_days, max_stops, priority)
SELECT d, ARRAY['GRU','CNF','GIG']::char(3)[], 'GRU', DATE '2027-08-01', NULL, NULL, NULL, 2
FROM unnest(ARRAY['LIS','MAD','FCO','CDG','PVG']) d
ON CONFLICT DO NOTHING;
