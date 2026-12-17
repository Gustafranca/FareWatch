-- Latest fx rate per currency into the base currency. $1 = BASE_CURRENCY
SELECT upper($1::text) AS base_currency,
       coalesce(jsonb_object_agg(currency, rate), '{}'::jsonb) AS fx
FROM (
  SELECT DISTINCT ON (currency) currency, rate
  FROM core.fx_rate
  WHERE base_currency = upper($1::text) AND valid_from <= current_date
  ORDER BY currency, valid_from DESC
) latest;
