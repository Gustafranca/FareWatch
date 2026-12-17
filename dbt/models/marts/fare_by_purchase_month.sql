-- Which month of the year tickets were sold cheapest (ANAC, economy, watched routes together).
-- Each month's median fare paid (weighted by seats) is compared with the average month of the same year.
-- Only years with all 12 months, outside the pandemic. The flight date is not in the source, so a cheap
-- month can also mean that cheaper (off-season) trips are bought then.
with cumulative as (
    select trip_type, year, month, fare_usd,
           sum(seats) over (partition by trip_type, year, month order by fare_usd) as seats_up_to,
           sum(seats) over (partition by trip_type, year, month) as seats_total
    from {{ ref('stg_fare_sold') }}
    where year not in (2020, 2021)
),
monthly as (
    select trip_type, year, month, min(fare_usd) as median_fare, max(seats_total) as seats
    from cumulative where seats_up_to >= 0.5 * seats_total
    group by 1, 2, 3
),
indexed as (
    select *, median_fare / avg(median_fare) over (partition by trip_type, year) as price_index,
           count(*) over (partition by trip_type, year) as n_months,
           min(seats) over (partition by trip_type, year) as min_seats
    from monthly
)
select
    trip_type || '|' || month                     as fare_by_purchase_month_id,
    trip_type,
    month,
    count(*)                                      as n_years,
    round(avg(price_index), 4)                    as avg_price_index,
    count(*) filter (where price_index < 1)       as years_below_average,
    sum(seats)                                    as seats,
    string_agg(year::text, ', ' order by year)    as years
from indexed
where n_months = 12 and min_seats >= 30
group by trip_type, month
