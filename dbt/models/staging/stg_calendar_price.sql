-- Every day priced by SerpApi's google_flights_calendar sweeps (weekly, from the watch's calendar_origin).
-- Read from raw because the Normalizer only keeps the two cheapest days as candidates.
select
    e.request_hash,
    e.watch_id,
    w.destination,
    e.params->>'departure_id'                                                     as origin,
    (p.item->>'outbound_date')::date                                              as departure_date,
    e.fetched_at,
    (e.fetched_at at time zone 'America/Sao_Paulo')::date                          as fetched_date,
    (p.item->>'outbound_date')::date
        - (e.fetched_at at time zone 'America/Sao_Paulo')::date                    as days_to_departure,
    (p.item->>'price')::numeric(12, 2)                                            as price_base,
    e.params->>'currency'                                                         as base_currency
from {{ source('raw', 'fare_event') }} e
join {{ source('core', 'watchlist') }} w on w.watch_id = e.watch_id
cross join lateral jsonb_array_elements(
    case when jsonb_typeof(e.payload->'prices') = 'array' then e.payload->'prices' else '[]'::jsonb end) as p(item)
where e.source = 'serpapi_google_flights'
  and e.params->>'engine' = 'google_flights_calendar'
  and not e.is_test
  and jsonb_typeof(p.item->'price') = 'number'
