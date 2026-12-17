-- Cheapest fare per route (origin-destination), departure day and fetch day.
with ranked as (
    select
        q.*,
        row_number() over (partition by route_id, departure_date, fetched_date
                           order by price_base, stops, fetched_at desc) as rn,
        count(*)               over (partition by route_id, departure_date, fetched_date) as n_quotes,
        max(fetched_at)        over (partition by route_id, departure_date, fetched_date) as last_fetched_at
    from {{ ref('stg_fare_quote') }} q
)
select
    md5(route_id::text || '|' || departure_date::text || '|' || fetched_date::text) as fare_daily_min_id,
    route_id,
    route,
    origin,
    destination,
    watch_id,
    departure_date,
    fetched_date,
    days_to_departure,
    price_base           as min_price,
    base_currency,
    airline_iata         as cheapest_airline,
    airline_name         as cheapest_airline_name,
    stops                as cheapest_stops,
    departure_local      as cheapest_departure_local,
    duration_min         as cheapest_duration_min,
    source               as cheapest_source,
    n_quotes,
    last_fetched_at
from ranked
where rn = 1
