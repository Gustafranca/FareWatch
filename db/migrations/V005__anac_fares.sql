-- V005: ANAC microdata of international fares SOLD in Brazil (trips starting in Brazil). One row per month of
-- sale, airline, route, class and fare value. year/month are when the ticket was sold: the flight date is
-- not in the source. Fares are nominal USD without airport fees. Loaded with `make load-anac-fares`.
CREATE TABLE IF NOT EXISTS core.anac_fare_sold (
    year             smallint NOT NULL,
    month            smallint NOT NULL CHECK (month BETWEEN 1 AND 12),
    airline_icao     text     NOT NULL,
    origin_icao      text     NOT NULL,
    destination_icao text     NOT NULL,
    return_icao      text,                 -- airport of the way back; NULL = one way (9999 in the source)
    class_out        text,                 -- Y economy, J business, F first; NULL = not reported (May-Jul 2023)
    class_back       text,
    fare_usd         numeric(12,2) NOT NULL,
    seats            integer  NOT NULL
);
CREATE INDEX IF NOT EXISTS anac_fare_sold_route_idx ON core.anac_fare_sold (origin_icao, destination_icao, year, month);
CREATE INDEX IF NOT EXISTS anac_fare_sold_month_idx ON core.anac_fare_sold (year, month);
