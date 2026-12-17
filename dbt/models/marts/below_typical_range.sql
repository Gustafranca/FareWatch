-- Our daily minimum per watch and departure day versus Google's typical price range for that day.
-- position_in_range: 0 = at typical_low, 1 = at typical_high, < 0 = below the typical range.
with insight as (
    select distinct on (watch_id, departure_date, fetched_date) *
    from {{ ref('stg_price_insight') }}
    order by watch_id, departure_date, fetched_date, fetched_at desc
)
select
    md5(d.watch_id::text || '|' || d.departure_date::text || '|' || d.fetched_date::text) as below_typical_id,
    d.watch_id,
    d.destination,
    d.departure_date,
    d.fetched_date,
    d.days_to_departure,
    d.min_price,
    i.typical_low,
    i.typical_high,
    i.price_level,
    (d.min_price < i.typical_low)                                              as is_below_typical,
    round(((d.min_price - i.typical_low) / nullif(i.typical_low, 0))::numeric, 4) as pct_vs_typical_low,
    round(((d.min_price - i.typical_low) / nullif(i.typical_high - i.typical_low, 0))::numeric, 4) as position_in_range,
    d.cheapest_origin,
    d.cheapest_airline
from {{ ref('int_watch_daily_min') }} d
join insight i
  on i.watch_id = d.watch_id and i.departure_date = d.departure_date and i.fetched_date = d.fetched_date
where i.typical_low is not null and i.typical_high is not null
