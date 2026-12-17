-- Weekday x departure-hour price effects per watch (destination).
-- Each quote is indexed to the median price of its (watch, fetch day) so days with different
-- overall price levels can be compared. index < 1 means cheaper than usual.
with base as (
    select * from {{ ref('stg_fare_quote') }}
    where departure_hour is not null and watch_id is not null
),
medians as (
    select watch_id, fetched_date, percentile_cont(0.5) within group (order by price_base) as median_price
    from base group by 1, 2
),
q as (
    select b.watch_id, b.destination, b.departure_dow, b.departure_hour, b.price_base,
           b.price_base / nullif(m.median_price, 0) as price_index
    from base b
    join medians m using (watch_id, fetched_date)
)
select
    md5(watch_id::text || '|' || departure_dow::text || '|' || departure_hour::text) as effect_id,
    watch_id,
    destination,
    departure_dow,
    (array['Mon','Tue','Wed','Thu','Fri','Sat','Sun'])[departure_dow] as dow_name,
    departure_hour,
    case when departure_hour < 6 then 'night' when departure_hour < 12 then 'morning'
         when departure_hour < 18 then 'afternoon' else 'evening' end as time_of_day,
    count(*)                    as n_quotes,
    round(avg(price_base), 2)   as avg_price,
    round(min(price_base), 2)   as min_price,
    round(avg(price_index)::numeric, 4)  as avg_price_index
from q
group by 1, 2, 3, 4, 5, 6, 7
