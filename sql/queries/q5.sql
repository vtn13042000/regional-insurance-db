-- Q5  The same as Q4, from the relational tables claim_health and claim_health_item.
SELECT ch.claim_id,
       ch.days_inpatient::integer AS days_inpatient,
       sum(i.cost)                AS total_cost
FROM {claim_health} ch
JOIN {claim_health_item} i ON i.claim_id = ch.claim_id
WHERE ch.days_inpatient >= 5
GROUP BY ch.claim_id, ch.days_inpatient
HAVING sum(i.cost) > 20000000
ORDER BY ch.claim_id
