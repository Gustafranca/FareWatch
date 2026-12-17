-- ANAC international fares sold, economy, on the watched routes. year/month = month of SALE.
-- Fares outside 100-10,000 USD are dropped: the source has typing errors down to a few cents.
with airports as (select * from {{ airport_codes() }})
select
    f.year, f.month, o.iata as origin, d.iata as destination, f.airline_icao,
    case when f.return_icao is null then 'one_way' else 'round_trip' end as trip_type,
    f.fare_usd, f.seats
from {{ source('core', 'anac_fare_sold') }} f
join airports o on o.icao = f.origin_icao
join airports d on d.icao = f.destination_icao
where f.class_out = 'Y' and f.seats > 0 and f.fare_usd between 100 and 10000
  and exists (select 1 from {{ source('core', 'watchlist') }} w
              where w.active and w.destination = d.iata and o.iata = any(w.origins))
