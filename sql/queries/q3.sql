-- Q3  Claims filed at one southern office in one month, including policyholders of other regions.
-- Parameters: :office_id (must be a 'south' office) and :'month_start' (first day of the month).
-- A claim is stored with its policy (on the holder's station), not at the filing office, so a
-- claim filed at a southern office by a north or central holder lives on north or central:
-- the coordinator must read every station (cross_region = true marks those rows).
SELECT c.claim_id,
       c.claim_date,
       c.claim_type,
       c.amount,
       c.status,
       c.policy_id,
       h.holder_id,
       h.home_region,
       o.region                    AS office_region,
       (h.home_region <> o.region) AS cross_region
FROM {claim} c
JOIN office o         ON o.office_id = c.office_id
JOIN {policy} p       ON p.policy_id = c.policy_id
JOIN {policyholder} h ON h.holder_id = p.holder_id
WHERE c.office_id = :office_id
  AND o.region = 'south'
  AND c.claim_date >= DATE :'month_start'
  AND c.claim_date <  (DATE :'month_start' + INTERVAL '1 month')::date
ORDER BY c.claim_id
