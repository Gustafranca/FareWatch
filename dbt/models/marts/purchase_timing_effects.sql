-- When to BUY: price by weekday and time of day of the search, for the fixed study day of each watch.
-- Each search is indexed to the median of the searches of the same flight day within +/- 14 days, which
-- removes the slow drift of the fare. index < 1 means cheaper than usual. Searches without enough
-- neighbours are left out, so the table stays empty for about the first week.
with searches as (
    select q.watch_id, q.destination, q.departure_date, q.fetched_at,
           q.fetched_at at time zone 'America/Sao_Paulo' as searched_local,
           min(q.price_base) as price
    from {{ ref('stg_fare_quote') }} q
    join {{ source('core', 'study_panel') }} p
      on p.watch_id = q.watch_id and p.departure_date = q.departure_date
    where q.source = 'serpapi_google_flights'
    group by 1, 2, 3, 4
),
indexed as (
    select s.*, s.price / nullif(m.median_price, 0) as price_index
    from searches s
    cross join lateral (
        select percentile_cont(0.5) within group (order by n.price) as median_price, count(*) as n_window
        from searches n
        where n.watch_id = s.watch_id and n.departure_date = s.departure_date
          and n.searched_local::date between s.searched_local::date - 14 and s.searched_local::date + 14
    ) m
    where m.n_window >= {{ var('purchase_timing_min_window') }}
),
labelled as (
    select *, extract(isodow from searched_local)::int as purchase_dow,
           case when extract(hour from searched_local) < 6 then 'night'
                when extract(hour from searched_local) < 12 then 'morning'
                when extract(hour from searched_local) < 18 then 'afternoon' else 'evening' end as purchase_time_of_day
    from indexed
)
select
    md5(watch_id::text || '|' || purchase_dow::text || '|' || purchase_time_of_day) as effect_id,
    watch_id,
    destination,
    purchase_dow,
    purchase_time_of_day,
    count(*)                             as n_searches,
    round(avg(price_index)::numeric, 4)  as avg_price_index,
    round(min(price), 2)                 as min_price,
    max(fetched_at)                      as last_fetched_at
from labelled
group by 1, 2, 3, 4, 5
