-- Price vs days before departure, per watch (destination), with the best buying window flagged.
-- Combines our own daily minimums, Google's price_history and the weekly calendar sweeps. Prices are indexed to the median of
-- each (watch, departure day) series so different departure days can be averaged together.
{% set bucket = var('lead_time_bucket_days') %}
with calendar as (
    select *, count(*) over (partition by watch_id, departure_date) as n_sweeps
    from {{ ref('stg_calendar_price') }}
),
observations as (
    select watch_id, destination, departure_date, days_to_departure, min_price as price, 'farewatch' as origin_series
    from {{ ref('int_watch_daily_min') }}
    union all
    select watch_id, destination, departure_date, days_to_departure, price_base, 'google_history'
    from {{ ref('stg_price_history') }}
    union all
    -- days seen in too few sweeps would all sit at index 1.0 and flatten the curve
    select watch_id, destination, departure_date, days_to_departure, price_base, 'google_calendar'
    from calendar
    where n_sweeps >= {{ var('lead_time_min_calendar_sweeps') }}
),
-- one value per watch, departure day and lead time: prefer our own observation. Calendar prices cover one
-- origin only, so they stay a separate series with their own median.
dedup as (
    select distinct on (watch_id, departure_date, is_calendar, days_to_departure) *
    from (select *, origin_series = 'google_calendar' as is_calendar from observations) o
    order by watch_id, departure_date, is_calendar, days_to_departure, (origin_series = 'farewatch') desc
),
medians as (
    select watch_id, departure_date, is_calendar, percentile_cont(0.5) within group (order by price) as median_price
    from dedup group by 1, 2, 3
),
indexed as (
    select d.*, d.price / nullif(m.median_price, 0) as price_index
    from dedup d
    join medians m using (watch_id, departure_date, is_calendar)
),
by_day as (
    select
        watch_id,
        destination,
        days_to_departure,
        (days_to_departure / {{ bucket }}) * {{ bucket }} as bucket_start,
        count(*)                                   as n_obs,
        min(price)                                 as min_price,
        avg(price)                                 as avg_price,
        avg(price_index)                           as avg_price_index,
        bool_or(origin_series = 'farewatch')       as has_farewatch_obs
    from indexed
    group by 1, 2, 3
),
buckets as (
    select watch_id, bucket_start, avg(avg_price_index) as bucket_index, sum(n_obs) as bucket_obs
    from by_day group by 1, 2
),
best as (
    select distinct on (watch_id) watch_id, bucket_start
    from buckets
    where bucket_obs >= {{ var('lead_time_min_obs') }}
    order by watch_id, bucket_index, bucket_start
)
select
    md5(b.watch_id::text || '|' || b.days_to_departure::text) as lead_time_curve_id,
    b.watch_id,
    b.destination,
    b.days_to_departure,
    b.bucket_start,
    b.n_obs,
    round(b.min_price, 2)        as min_price,
    round(b.avg_price, 2)        as avg_price,
    round(b.avg_price_index::numeric, 4) as avg_price_index,
    b.has_farewatch_obs,
    (b.bucket_start = bs.bucket_start)               as in_best_window,
    bs.bucket_start                                  as best_window_days_min,
    bs.bucket_start + {{ bucket }} - 1               as best_window_days_max
from by_day b
left join best bs on bs.watch_id = b.watch_id
