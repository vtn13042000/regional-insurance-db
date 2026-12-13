-- Q1  Total premium per plan for northern policyholders, year 2025.
-- Convention (plan 1.5): a policy belongs to 2025 when start_date is in [2025-01-01, 2026-01-01).
-- One template, rendered by ridb/queries.py: {table} becomes the plain table on the reference and
-- on north (the real Q1: local tables only), and all_<table> on the coordinator (comparison only).
-- plan is replicated, so it is always read from the local copy.
SELECT p.plan_code,
       pl.name         AS plan_name,
       pl.line,
       count(*)        AS policies,
       sum(p.premium)  AS total_premium
FROM {policy} p
JOIN {policyholder} h ON h.holder_id = p.holder_id
JOIN plan pl          ON pl.plan_code = p.plan_code
WHERE h.home_region = 'north'
  AND p.start_date >= DATE '2025-01-01'
  AND p.start_date <  DATE '2026-01-01'
GROUP BY p.plan_code, pl.name, pl.line
ORDER BY p.plan_code
