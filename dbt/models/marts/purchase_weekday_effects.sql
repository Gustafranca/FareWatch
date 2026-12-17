-- Weekday to BUY: daily prices of the same flight day, compared by the weekday they were seen on.
-- Google's price_history gives one price per day and reaches back before FareWatch started; our own study
-- searches fill days it does not cover. Each day is indexed to the median of the same flight day within
-- +/- 14 days, so slow fare drift does not count as a weekday effect. index < 1 means cheaper than usual.
with daily as (
    -- Google stamps a day at midnight of some time zone: +12h lands on the right date for any of them
    select watch_id, departure_date, ((observed_at + interval '12 hours') at time zone 'UTC')::date as seen_on,
           price_base as price, 1 as preference
    from {{ source('core', 'fact_price_history_point') }}
    union all
    select m.watch_id, m.departure_date, m.fetched_date, m.min_price, 2
    from {{ ref('int_watch_daily_min') }} m
    join {{ source('core', 'study_panel') }} p on p.watch_id = m.watch_id and p.departure_date = m.departure_date
),
one_per_day as (
    select distinct on (watch_id, departure_date, seen_on) *
    from daily order by watch_id, departure_date, seen_on, preference
),
indexed as (
    select d.*, d.price / nullif(m.median_price, 0) as price_index
    from one_per_day d
    cross join lateral (
        select percentile_cont(0.5) within group (order by n.price) as median_price, count(*) as n_window
        from one_per_day n
        where n.watch_id = d.watch_id and n.departure_date = d.departure_date
          and n.seen_on between d.seen_on - 14 and d.seen_on + 14
    ) m
    where m.n_window >= {{ var('purchase_timing_min_window') }}
)
select
    i.watch_id::text || '|' || extract(isodow from i.seen_on)::int  as effect_id,
    i.watch_id,
    w.destination,
    extract(isodow from i.seen_on)::int                             as purchase_dow,
    count(*)                                                        as n_days,
    round(avg(i.price_index)::numeric, 4)                           as avg_price_index,
    min(i.seen_on)                                                  as first_day,
    max(i.seen_on)                                                  as last_day
from indexed i
join {{ source('core', 'watchlist') }} w on w.watch_id = i.watch_id
group by i.watch_id, w.destination, extract(isodow from i.seen_on)::int
