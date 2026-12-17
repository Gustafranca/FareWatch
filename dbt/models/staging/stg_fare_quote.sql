-- Real (non-test) fare quotes with route, local fetch date and calendar attributes.
select
    q.quote_id,
    q.fetched_at,
    (q.fetched_at at time zone 'America/Sao_Paulo')::date       as fetched_date,
    q.source,
    q.result_group,
    q.watch_id,
    q.route_id,
    r.origin,
    r.destination,
    r.origin || '-' || r.destination                              as route,
    q.departure_date,
    q.departure_local,
    q.departure_hour,
    q.departure_dow,
    q.days_to_departure,
    case
        when q.days_to_departure <= 7  then '0-7'
        when q.days_to_departure <= 14 then '8-14'
        when q.days_to_departure <= 30 then '15-30'
        when q.days_to_departure <= 60 then '31-60'
        when q.days_to_departure <= 90 then '61-90'
        else '91+'
    end                                                           as dtd_bucket,
    q.airline_iata,
    coalesce(a.name, q.airline_iata)                              as airline_name,
    q.flight_numbers,
    q.stops,
    q.duration_min,
    q.cabin,
    q.price_base,
    q.base_currency
from {{ source('core', 'fact_fare_quote') }} q
join {{ source('core', 'dim_route') }} r on r.route_id = q.route_id
left join {{ source('core', 'dim_airline') }} a on a.iata = q.airline_iata
where not q.is_test
