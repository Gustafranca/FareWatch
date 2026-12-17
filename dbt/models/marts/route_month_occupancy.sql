-- How full regular flights are in each calendar month, per destination, from ANAC's traffic statistics.
-- Occupancy (RPK / ASK) is a stand-in for demand: the source has no prices. Only outbound flights from the
-- watched origins, and only complete years outside the pandemic, so every month is compared fairly.
with airports as (select * from {{ airport_codes() }}),
monthly as (
    select d.iata as destination, t.year, t.month,
           sum(t.paid_passengers) as passengers, sum(t.seats) as seats,
           sum(t.rpk)::numeric / nullif(sum(t.ask), 0) as occupancy
    from {{ source('core', 'anac_traffic_monthly') }} t
    join airports o on o.icao = t.origin_icao
    join airports d on d.icao = t.destination_icao
    where t.nature = 'INTERNACIONAL' and t.flight_group = 'REGULAR' and t.year not in (2020, 2021)
      and exists (select 1 from {{ source('core', 'watchlist') }} w
                  where w.active and w.destination = d.iata and o.iata = any(w.origins))
    group by 1, 2, 3
),
complete as (
    select *, avg(occupancy) over (partition by destination, year) as year_occupancy,
           rank() over (partition by destination, year order by occupancy) as emptiness_rank,
           count(occupancy) over (partition by destination, year) as n_months
    from monthly
)
select
    destination || '|' || month                              as route_month_id,
    destination,
    month,
    count(*)                                                 as n_years,
    round(avg(occupancy), 4)                                 as avg_occupancy,
    round(avg(occupancy - year_occupancy), 4)                as vs_year_average,
    count(*) filter (where emptiness_rank = 1)               as years_emptiest,
    round(avg(passengers))                                   as avg_passengers,
    round(avg(seats))                                        as avg_seats,
    min(year)                                                as first_year,
    max(year)                                                as last_year
from complete
where n_months = 12
group by destination, month
