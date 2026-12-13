-- Q4  Health claims with days_inpatient >= 5 and total item cost > 20,000,000 VND,
--     read from the jsonb column claim.detail only.
-- The type test and the days test are built-in immutable operators, so postgres_fdw sends them
-- to the stations (Remote SQL). The days test is written as a jsonpath predicate on purpose:
-- (detail->>'days_inpatient')::numeric >= 5 means the same, but its text->numeric cast cannot be
-- shipped, so every health claim would travel to the coordinator. The sum over items[] needs a
-- set-returning function, so it is always evaluated on the coordinator.
SELECT c.claim_id,
       (c.detail ->> 'days_inpatient')::integer AS days_inpatient,
       t.total_cost
FROM {claim} c
CROSS JOIN LATERAL (
    SELECT sum((i.item ->> 'cost')::numeric) AS total_cost
    FROM jsonb_array_elements(c.detail -> 'items') AS i(item)
) t
WHERE c.claim_type = 'health'
  AND c.detail @@ '$.days_inpatient >= 5'
  AND t.total_cost > 20000000
ORDER BY c.claim_id
