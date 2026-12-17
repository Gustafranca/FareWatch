-- Google's price_history series, with days before departure at each observation.
select
    h.watch_id,
    w.destination,
    h.departure_date,
    h.observed_at,
    (h.observed_at at time zone 'America/Sao_Paulo')::date                    as observed_date,
    h.departure_date - (h.observed_at at time zone 'America/Sao_Paulo')::date  as days_to_departure,
    h.price_base,
    h.base_currency
from {{ source('core', 'fact_price_history_point') }} h
join {{ source('core', 'watchlist') }} w on w.watch_id = h.watch_id
where h.departure_date >= (h.observed_at at time zone 'America/Sao_Paulo')::date
