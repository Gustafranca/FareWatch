-- Cheapest live Google Flights fare (SerpApi) per watch, departure day and fetch day, across all origins.
-- Only the live source is used: cached Travelpayouts prices for the same day would otherwise
-- show up as fake drops or jumps whenever a discovery sweep runs. Travelpayouts still feeds
-- fare_daily_min (best prices) and the weekday/hour effects.
with ranked as (
    select
        q.*,
        row_number() over (partition by watch_id, departure_date, fetched_date
                           order by price_base, stops, fetched_at desc) as rn,
        count(*)     over (partition by watch_id, departure_date, fetched_date) as n_quotes
    from {{ ref('stg_fare_quote') }} q
    where watch_id is not null and source = 'serpapi_google_flights'
)
select
    watch_id,
    destination,
    departure_date,
    fetched_date,
    departure_date - fetched_date as days_to_departure,
    price_base                    as min_price,
    base_currency,
    origin                        as cheapest_origin,
    airline_iata                  as cheapest_airline,
    stops                         as cheapest_stops,
    source                        as cheapest_source,
    n_quotes
from ranked
where rn = 1
