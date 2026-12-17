-- Store one validated insight unless the same dedupe_key was stored in the last 24 hours.
-- $1 model, $2 watch_id, $3 departure_date, $4 return_date, $5 recommendation, $6 confidence,
-- $7 reasons (json), $8 evidence (json), $9 full payload (json), $10 signal ids (json array), $11 dedupe_key
SELECT core.insert_insight_dedup($1::text, $2::int, $3::date, nullif($4, '')::date, $5::text, $6::numeric,
                                 $7::jsonb, $8::jsonb, $9::jsonb,
                                 ARRAY(SELECT jsonb_array_elements_text($10::jsonb)::bigint), $11::char(64)) AS insight_id,
       now() AS generated_at;
