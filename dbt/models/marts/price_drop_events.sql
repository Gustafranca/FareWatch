-- Price drops per watch and departure day: day-over-day (24h) and versus 7 days earlier.
with s as (
    select
        d.*,
        lag(min_price)  over w                          as prev_price,
        lag(fetched_date) over w                        as prev_date,
        (select x.min_price from {{ ref('int_watch_daily_min') }} x
          where x.watch_id = d.watch_id and x.departure_date = d.departure_date
            and x.fetched_date between d.fetched_date - 8 and d.fetched_date - 6
          order by abs((d.fetched_date - 7) - x.fetched_date), x.fetched_date
          limit 1)                                      as price_7d_ago
    from {{ ref('int_watch_daily_min') }} d
    window w as (partition by watch_id, departure_date order by fetched_date)
),
events as (
    select *, '24h' as drop_window, prev_price as price_before,
           (min_price - prev_price) / nullif(prev_price, 0) as drop_pct
    from s where prev_date = fetched_date - 1
    union all
    select *, '7d', price_7d_ago, (min_price - price_7d_ago) / nullif(price_7d_ago, 0)
    from s where price_7d_ago is not null
)
select
    md5(watch_id::text || '|' || departure_date::text || '|' || fetched_date::text || '|' || drop_window) as drop_event_id,
    watch_id,
    destination,
    departure_date,
    fetched_date,
    days_to_departure,
    drop_window,
    price_before,
    min_price                    as price_after,
    round(drop_pct::numeric, 4)  as drop_pct,
    cheapest_origin,
    cheapest_airline
from events
where (drop_window = '24h' and drop_pct <= {{ var('drop_24h_threshold') }})
   or (drop_window = '7d'  and drop_pct <= {{ var('drop_7d_threshold') }})
