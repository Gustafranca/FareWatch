-- V003: purchase-timing study. One fixed departure day per watch, searched once a day at a rotating
-- hour, so weekday-of-purchase and hour-of-purchase can be compared on the SAME flight date.
-- (Tracked candidate days change whenever a cheaper day is found, which would bias that comparison.)
CREATE TABLE IF NOT EXISTS core.study_panel (
    watch_id        integer NOT NULL REFERENCES core.watchlist(watch_id),
    departure_date  date    NOT NULL,
    pinned_price    numeric(12,2) NOT NULL,   -- calendar price when the day was chosen
    pinned_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (watch_id, departure_date)
);
