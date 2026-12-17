-- Google's own view of each searched day: typical range and price level, latest per fetch.
select
    i.request_hash,
    i.fetched_at,
    (i.fetched_at at time zone 'America/Sao_Paulo')::date as fetched_date,
    i.watch_id,
    w.destination,
    i.departure_date,
    i.lowest_price,
    lower(i.price_level)                                   as price_level,
    i.typical_low,
    i.typical_high,
    i.base_currency
from {{ source('core', 'fact_price_insight') }} i
join {{ source('core', 'watchlist') }} w on w.watch_id = i.watch_id
