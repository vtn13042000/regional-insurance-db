# Results notes (N1–N5)

What the measured files in `results/` show, figure by figure, and how to explain it in the report
and the oral exam. Every number below is read from these files:

| File | Written by |
|---|---|
| `results/results.csv` | `make bench` (5 runs per query and mode, raw timings and median) |
| `results/metrics.json` | `make bench` (N1–N5, method, deployment) |
| `results/explain/*.txt` | `make bench` (`EXPLAIN (VERBOSE)` and `EXPLAIN (ANALYZE, VERBOSE)` per delay mode) |
| `results/delay-probe-off.txt`, `results/delay-probe-on.txt` | `make bench` (the `make delay-status` probe in each mode) |
| `results/q3_params.json` | `make bench` (the Q3 office and month chosen by the rule) |

Run: dataset `lab`, load `a65ab0f6332f`, k = 2 (machine A: `central`, `north`, `reference`;
machine B: `south`), `delay_ms = 30`, `fdw_fetch_size = 1000`, measured 2026-12-13 16:57–16:58 UTC.
Method (`metrics.json` → `method`): each (query, client station) pair on its own new connection,
5 runs, the first discarded, median of runs 2–5; client wall time of execute + fetch of all rows,
from the tools container on central's machine. Sequence: delay off, measure; delay on, measure;
delay off.

## N1 — rows per fragment

Counts read directly on each station (`metrics.json` → `N1`):

| Table | north | central | south | Sum | Reference | `summary.json` |
|---|---:|---:|---:|---:|---:|---:|
| `policyholder` | 7,934 | 3,389 | 8,677 | 20,000 | 20,000 | 20,000 |
| `policy` | 15,944 | 6,783 | 17,273 | 40,000 | 40,000 | 40,000 |
| `claim` | 23,796 | 10,311 | 25,893 | 60,000 | 60,000 | 60,000 |
| `claim_motor` | 10,784 | 4,639 | 11,532 | 26,955 | 26,955 | 26,955 |
| `claim_motor_part` | 26,962 | 11,574 | 28,757 | 67,293 | 67,293 | 67,293 |
| `claim_health` | 8,124 | 3,591 | 9,148 | 20,863 | 20,863 | 20,863 |
| `claim_health_item` | 20,402 | 8,937 | 22,969 | 52,308 | 52,308 | 52,308 |
| `claim_property` | 4,888 | 2,081 | 5,213 | 12,182 | 12,182 | 12,182 |
| `plan` (replicated) | 25 | 25 | 25 | — | 25 | 25 |
| `office` (replicated) | 30 | 30 | 30 | — | 30 | 30 |

- **Why these proportions.** `policyholder` is split by `home_region`, and the generator draws
  regions with weights 40 / 17 / 43 %. The measured shares are 39.67 / 16.94 / 43.39 %.
- Every other fragmented table is derived from `policyholder` through its parent chain, so it
  follows the same split: `policy` 39.86 / 16.96 / 43.18 %, `claim` 39.66 / 17.19 / 43.15 %.
  The small differences come from the random number of policies per holder and claims per policy.
- **Totals match.** For every fragmented table the sum of the three fragments equals the
  reference and `summary.json` (`sum_equals_reference: true`). Each replica of `plan` and `office`
  equals the reference (`copies_equal_reference: true`).
- `make check` proves more than equal counts: each `all_<table>` view equals the reference
  table as a multiset of full rows (group "Completeness and reconstruction").

## N2 — stations touched per query

From `EXPLAIN (VERBOSE)` (`results/explain/`, summarized in `metrics.json` → `N2`). "Rows" are the
rows fetched by each `Foreign Scan` (from `EXPLAIN ANALYZE`). "Pushed down" is the `WHERE` of the
scan's `Remote SQL`, so the remote station filters before sending.

| Query @ client | Stations | Foreign Scans (rows fetched; pushed-down condition) |
|---|---|---|
| Q1 @ north | north | none: only `Seq Scan` on local `policy`, `policyholder`, `plan` |
| Q1 @ central | central, north, south | `north.policyholder` 7,934 (`home_region = 'north'`); `north.policy` 7,071 and `south.policy` 7,667 (`start_date` in 2025) |
| Q2 @ central | central, north, south | per remote station: `policyholder` twice (no condition), `policy` with `start_date` in 2025, `claim` with `claim_date` in 2025 and `status = 'approved'`, and `policy` again in full (for the claim → policy → holder join) |
| Q3 @ central | central, north, south | `north.claim` 9 and `south.claim` 121 (`claim_date` in 2025-01 and `office_id = 27`); but also `policyholder` (7,934 / 8,677) and `policy` (15,944 / 17,273) in full, with no condition |
| Q4 @ central | central, north, south | `north.claim` 2,783 and `south.claim` 3,246 (`detail @@ '($."days_inpatient" >= 5)'` and `claim_type = 'health'`); the item-cost sum is computed on central |
| Q5 @ central | central, north, south | `claim_health` 2,783 / 3,246 (`days_inpatient >= 5`), and `claim_health_item` 20,402 / 22,969 in full (the join is not pushed down) |

What to say:

- **Q1 runs on one station.** On `north` the plan has no `Foreign Scan` at all. The coordinator
  version (comparison only) shows why Q1 must not run on central. The declared
  `CHECK (home_region = '<station>')` on the foreign `policyholder` prunes `south.policyholder`.
  But `policy` has no region column, so `south.policy` is still fetched with only the date pushed
  down.
- **Q3 reads every station** because a claim is stored with its policy, not at the filing office:
  9 of the 135 rows come from north and 5 from central (`metrics.json` → `N4.q3.stored_on`). The
  claim filter is pushed down, but the joins to `policy` and `policyholder` pull those fragments
  in full.
- **Q4 versus Q5.** Q4 pushes the JSON path filter down and fetches ~6,000 rows. Q5 fetches the
  whole `claim_health_item` fragments, about 43,000 rows. Hence 8 versus 33 round trips to south
  (N3).

## N3 — Q1–Q3 times with and without the 30 ms delay

Medians from `results/results.csv`, deltas from `metrics.json` → `N3`. "RT est" is the estimated
number of round trips to the **delayed** station (south, the only one on another machine). Per
foreign scan, postgres_fdw uses `DECLARE CURSOR`, one `FETCH` per started block of
`fdw_fetch_size` = 1000 rows, and `CLOSE`. Per remote server and query it adds `START TRANSACTION`
and `COMMIT`.

| Query @ client | Off (ms) | On (ms) | Delta (ms) | Delta / 30 ms | RT est | Delta per RT (ms) |
|---|---:|---:|---:|---:|---:|---:|
| Q1 @ north | 6.6 | 6.4 | −0.2 | 0.0 | 0 | — |
| Q1 @ central | 71.7 | 447.5 | 375.8 | 12.5 | 12 | 31.3 |
| Q2 @ central | 581.8 | 2,666.7 | 2,084.9 | 69.5 | 69 | 30.2 |
| Q3 @ central | 124.5 | 1,203.4 | 1,078.8 | 36.0 | 36 | 30.0 |
| Q4 @ central | 144.7 | 380.9 | 236.1 | 7.9 | 8 | 29.5 |
| Q5 @ central | 120.2 | 1,147.4 | 1,027.2 | 34.2 | 33 | 31.1 |
| probe_north @ central (same machine) | 0.8 | 0.7 | −0.1 | 0.0 | 0 | — |
| probe_south @ central (other machine) | 2.1 | 153.0 | 150.9 | 5.0 | 5 | 30.2 |

How to explain it:

- **Q1 is unchanged** (6.6 → 6.4 ms). It runs on `north` and never crosses the delayed link.
- **The delay costs one round trip each.** The increase of every central query is close to
  (round trips to south) × 30 ms: 69 × 30 = 2,070 ms predicted for Q2 against 2,085 ms measured;
  36 × 30 = 1,080 ms for Q3 against 1,079 ms.
- **Same machine versus other machine.** `north` is on central's machine and is not delayed
  (`probe_north` 0.8 → 0.7 ms). `south` is on machine B: the trivial FDW probe takes 5 round trips
  and gains 150.9 ms. So only south's share of round trips counts, even though Q2 and Q3 also read
  north.
- **Why Q2 has the most round trips.** It fetches the most rows from south: `policyholder` twice,
  `policy` twice and `claim`: 8,677 + 8,677 + 7,667 + 17,273 + 12,082 = 54,376 rows. Per scan that is
  9 + 8 + 13 + 9 + 18 = 57 `FETCH` blocks (one per started 1,000 rows), plus `DECLARE`/`CLOSE`
  for each of the 5 scans (10) and `START TRANSACTION`/`COMMIT` (2): 69.
- **Direct check of the delay** (`results/delay-probe-on.txt`): a direct `SELECT 1` from the
  central container to south takes 30.5 ms. The same from machine A's host takes 0.5 ms, because
  only the central container's packets to machine B are delayed. SSH is not delayed.
- A larger `fdw_fetch_size` would reduce the `FETCH` round trips. This is a config value
  (`[project] fdw_fetch_size`), but it was not measured with another value.

## N4 — cross-region rows

From `metrics.json` → `N4`. A cross-region claim is a claim whose filing office's region differs
from the holder's `home_region`. It is stored on the holder's station.

| | Value |
|---|---|
| Cross-region claims | 4,264 of 60,000 = **7.11 %** (`summary.json` says the same) |
| Per storing station | north 1,695 / 23,796 (7.12 %), central 714 / 10,311 (6.92 %), south 1,855 / 25,893 (7.16 %) |
| Claims filed at southern offices | 25,243: 24,038 stored on south, 841 on north, 364 on central, so **1,205 (4.77 %) outside south** |
| Q3 (office 27, 2025-01) | 135 rows: 121 on south, 9 on north, 5 on central, so **14 outside south** |

**Why this forces Q3 over the network.** Q3 asks about one southern office. If claims were stored
at the filing office, the claim rows of Q3 would all be on south (Q3 as written also joins `policy`
and `policyholder` to print `home_region`, so the 14 cross-region rows would still need the other
stations). They are stored with their policy, which keeps
every FK and every claim transaction on one station. So the 14 rows on north and central can only
be found by asking those stations. Even with 0 % cross-region claims the coordinator would have to
ask them, because it cannot know there are none. The plan in N2 always touches all three stations.

**Prediction for 30 % cross-region — a PREDICTION, not measured** (`metrics.json` →
`N4.prediction_30pct`). Model: every cross-region count scales by 0.30 / 0.0711 = ×4.22, with the
same spread over regions and the same number of claims per office.

| | Measured (7.11 %) | Predicted (30 %) |
|---|---:|---:|
| Southern-office claims stored outside south | 1,205 (4.77 %) | 5,087 (20.15 %) |
| Q3 rows stored outside south (of 135) | 14 | 59 |

Expected effect on Q3 (also a prediction): the stations touched do not change. The cost is
dominated by fetching the `policy` and `policyholder` fragments, which does not depend on the
cross-region rate. The 59 claim rows from north and central are still below one `fdw_fetch_size`
block, so the number of round trips, and therefore the delay penalty, should stay about the same.
The main change is in correctness pressure: a design that stored claims at the filing office would
now leave about 20 % of southern-office claims pointing at a policy on another station.

## N5 — `jsonb` versus the relational form

From `metrics.json` → `N5`. Measured on the reference with temporary copies (fresh, no bloat), so
the schema is not altered. The `jsonb` side is `(claim_id, detail)` for all 60,000 claims with a
PK. The relational side is the five detail tables with their PKs (179,601 rows).

| Bytes | `jsonb` side | Relational side |
|---|---:|---:|
| Heap | 11,010,048 (10.50 MiB) | 10,485,760 (10.00 MiB) |
| TOAST | 8,192 | 40,960 |
| Indexes (PKs) | 1,359,872 (1.30 MiB) | 4,923,392 (4.70 MiB) |
| **Total** | **12,378,112 (11.80 MiB)** | **15,450,112 (14.73 MiB)** |
| + GIN `jsonb_ops` on `detail` (3,309,568 = 3.16 MiB) | 15,687,680 (14.96 MiB) | — |
| + GIN `jsonb_path_ops` on `detail` (2,498,560 = 2.38 MiB) | 14,876,672 (14.19 MiB) | — |

- Without an index, `jsonb` is about 20 % smaller in total (ratio 0.801). The heaps are almost the
  same size. The difference is the indexes: one PK on `claim_id` against five PKs, two of them
  composite (`(claim_id, part)` and `(claim_id, code)`) on the large child tables.
- The stored JSON values themselves are 8,626,275 bytes, about 144 bytes per claim. Each value
  repeats its key names (`"plate"`, `"items"`, `"code"`, …), which the relational rows do not.
- With the default GIN index (`jsonb_ops`) the `jsonb` side becomes 1.5 % larger than the
  relational side. With `jsonb_path_ops` it stays 3.7 % smaller. A GIN index serves containment
  (`@>`) and path-existence searches. Its size was measured, but its effect on query times was
  not: no GIN index exists in the deployed schema, and Q4 (a range condition `>= 5` plus a sum
  over the `items` array) was only timed without one.
