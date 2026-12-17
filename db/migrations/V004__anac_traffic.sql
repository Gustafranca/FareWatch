-- V004: ANAC monthly air traffic statistics ("Base 10 anos"): one row per airline, month, airport pair,
-- nature and flight group. Volumes only, the source has NO prices. Loaded with `make load-anac`.
CREATE TABLE IF NOT EXISTS core.anac_traffic_monthly (
    airline_icao text NOT NULL, airline_name text, airline_nationality text,
    year smallint NOT NULL, month smallint NOT NULL CHECK (month BETWEEN 1 AND 12),
    origin_icao text, origin_name text, origin_state text, origin_region text, origin_country text, origin_continent text,
    destination_icao text, destination_name text, destination_state text, destination_region text, destination_country text, destination_continent text,
    nature text NOT NULL, flight_group text NOT NULL,
    paid_passengers integer, free_passengers integer,
    paid_cargo_kg bigint, free_cargo_kg bigint, mail_kg bigint,
    ask bigint, rpk bigint, atk bigint, rtk bigint,
    fuel_liters bigint, distance_km bigint, departures integer,
    paid_cargo_km bigint, free_cargo_km bigint, mail_km bigint,
    seats integer, payload bigint, hours_flown numeric(10,3), baggage_kg bigint,
    -- a few source rows have no airport: kept, with NULLs comparing equal so duplicates are still refused
    UNIQUE NULLS NOT DISTINCT (airline_icao, year, month, origin_icao, destination_icao, nature, flight_group)
);
CREATE INDEX IF NOT EXISTS anac_traffic_route_idx ON core.anac_traffic_monthly (origin_icao, destination_icao, year, month);
