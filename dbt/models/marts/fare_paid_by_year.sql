-- What people paid per destination and year of sale (ANAC, economy, nominal USD, no airport fees).
with cumulative as (
    select destination, trip_type, year, fare_usd,
           sum(seats) over (partition by destination, trip_type, year order by fare_usd) as seats_up_to,
           sum(seats) over (partition by destination, trip_type, year) as seats_total
    from {{ ref('stg_fare_sold') }}
)
select
    destination || '|' || trip_type || '|' || year                        as fare_paid_by_year_id,
    destination,
    trip_type,
    year,
    max(seats_total)                                                      as seats,
    min(fare_usd) filter (where seats_up_to >= 0.10 * seats_total)        as p10_fare_usd,
    min(fare_usd) filter (where seats_up_to >= 0.25 * seats_total)        as p25_fare_usd,
    min(fare_usd) filter (where seats_up_to >= 0.50 * seats_total)        as median_fare_usd
from cumulative
group by destination, trip_type, year
having max(seats_total) >= 100
