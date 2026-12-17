-- Every price the marts are built from must be positive. Returns the offending rows (test fails if any).
select 'stg_fare_quote' as model, watch_id, departure_date, price_base as price from {{ ref('stg_fare_quote') }} where price_base <= 0
union all
select 'stg_price_history', watch_id, departure_date, price_base from {{ ref('stg_price_history') }} where price_base <= 0
union all
select 'fare_daily_min', watch_id, departure_date, min_price from {{ ref('fare_daily_min') }} where min_price <= 0
