-- Q2  Claim ratio per region, year 2025, across the three stations.
-- Region = the policyholder's home_region (= the station that stores the policy and its claims).
-- Numerator:   sum(amount) of claims with status 'approved' and claim_date in 2025.
-- Denominator: sum(premium) of policies with start_date in 2025.
-- The two sums are computed separately and joined afterwards, so a policy's premium is never
-- repeated once per claim (no double counting). claim_ratio is NULL when the denominator is 0.
WITH premium AS (
    SELECT h.home_region AS region, sum(p.premium) AS total_premium
    FROM {policy} p
    JOIN {policyholder} h ON h.holder_id = p.holder_id
    WHERE p.start_date >= DATE '2025-01-01' AND p.start_date < DATE '2026-01-01'
    GROUP BY h.home_region
), approved AS (
    SELECT h.home_region AS region, sum(c.amount) AS approved_amount
    FROM {claim} c
    JOIN {policy} p       ON p.policy_id = c.policy_id
    JOIN {policyholder} h ON h.holder_id = p.holder_id
    WHERE c.status = 'approved'
      AND c.claim_date >= DATE '2025-01-01' AND c.claim_date < DATE '2026-01-01'
    GROUP BY h.home_region
)
SELECT coalesce(pr.region, a.region)              AS region,
       coalesce(a.approved_amount, 0)             AS approved_amount,
       coalesce(pr.total_premium, 0)              AS total_premium,
       round(coalesce(a.approved_amount, 0) / nullif(pr.total_premium, 0), 6) AS claim_ratio
FROM premium pr
FULL JOIN approved a ON a.region = pr.region
ORDER BY region
