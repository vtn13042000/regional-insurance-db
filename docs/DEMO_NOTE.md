# Demo note: D1–D8

Run every command from the repo root (the folder with `.git`, `build.sh`, `Makefile`).

## D0 Connection check (before the build)
```sh
make describe DEPLOY=deploy.toml
DEPLOY=deploy.toml scripts/ridb.sh preflight A
DEPLOY=deploy.toml scripts/ridb.sh preflight B
```
- Optional: `make all` runs the same preflight as its stage 2. Run it first to show both machines answer.
- → `make describe`: `k = 2 machines`, one line per machine with its address, stations and ports, then the SSH
  login and key for machine B. It only reads `deploy.toml`.
- → `preflight A` (this machine): `ok` lines for docker, Compose, make, Python and each port.
- → `preflight B`: the same lines, obtained over SSH. If they print, SSH to machine B works with the login and key
  from `deploy.toml`.
- Ports: `ok    port … free` before the build; `ok    port … in use by this project` when the system is already up.
- Works with nothing running. It starts nothing and changes nothing.

## D1 Build on two machines
```sh
make all DEPLOY=deploy.toml
make ps DEPLOY=deploy.toml
```
- → `make all` (~30 s) ends with `check OK: 127 passed, 0 failed`, the station map, `entry UI : http://<A>:8001/`,
  `dashboard: http://<A>:8002/`.
- → `make ps`: `ridb-a-central-1`, `-north-1`, `-reference-1`, `-entry-1`, `-dash-1` on machine A, `ridb-b-south-1`
  on machine B; stations `Up … (healthy)`.
- Browser, `http://<A>:8002/` (Monitoring): 4 green tiles; `policyholder` north 7934, central 3389, south 8677.
- `deploy.toml` lists the machines (address, SSH login, key), which station runs where, and the ports.
  Another layout = another file: `make all DEPLOY=<file>`.
- `make all` is the assignment's command: run everything from clean machines, no manual step. It is the same as
  `./build.sh deploy.toml` and does six stages by itself:
  1. resolve `deploy.toml` and print the station map
  2. preflight each machine: SSH, Docker, Compose, make, python3, ports
  3. sync the code to the other machine (tar over SSH)
  4. start the stations: `make up MACHINE=A`, `make up MACHINE=B`, wait for `SELECT 1` on each
  5. `make data`, `make load`, `make link`, `make check`
  6. `make entry`, `make dash`, print the URLs
- Data already loaded: stage 5 prints `make data, make load: SKIPPED, data kept`, then still links and checks.
- After `make down DEPLOY=deploy.toml` (services stopped, data kept): the same `make all` brings everything back.
- From empty: `./build.sh deploy.toml --reset` is the same build, but it deletes the data volumes first, so stage 5
  also generates and loads (~45 s). Nothing to run after it: it ends with the check and the URLs. Use it before
  the session, or as D1 itself to show a build from empty.
- If asked "what does the build do?": the six stages; 4–6 are the assignment's own make targets, in order.
- If asked "why a build.sh?": `make all` must act on two machines. `build.sh` is what it calls: it runs each
  target on the right machine over SSH, from the one config file.

## D2 Fragmentation rules and keys
```sh
make check DEPLOY=deploy.toml
```
- → 12 groups (`== Reachability` … `== Queries`), 127 `PASS` lines, last line `check OK: 127 passed, 0 failed`.

## D3 Q1 and Q2
```sh
make query Q=1 EXPLAIN=1 DEPLOY=deploy.toml
make query Q=2 DEPLOY=deploy.toml
```
- → Q1 (on north): only `Seq Scan on public.…`, `stations touched: north; Foreign Scan nodes: 0`, 25 rows,
  `reference: IDENTICAL (25 rows, …)`.
- → Q2 (on central): 3 rows, central 10.179222, north 9.652535, south 9.806620; `reference: IDENTICAL (3 rows, …)`.
- Page Queries: "Q1 on north", "Q2 on central". Raw SQL: section "Raw SQL (optional)", block D3.

## D4 Q3 cross-region
```sh
make query Q=3 EXPLAIN=1 DEPLOY=deploy.toml
make query Q=3 ON=south DEPLOY=deploy.toml
```
- → `parameters: office 27 (…), month 2025-01: 135 claims, 14 cross-region [rule]`; 6 `Foreign Scan`;
  `stations touched: central, north, south`; `135 rows`; `rows by storing station: north 9, central 5, south 121`;
  `reference: IDENTICAL`.
- → on south alone: `121 rows`, `reference: DIFFERENT: … missing 14`, `query FAILED`, make exits 2 (intended).
- Page Queries: "Q3 on central + ANALYZE", "Q3 on south". Raw SQL: block D4.

## D5 Q4 = Q5
```sh
make query Q=4,5 DEPLOY=deploy.toml 2>&1 | grep -E "rows in|reference|Q4 claim"
```
- → twice `3690 rows in … ms` and `reference: IDENTICAL`, then `Q4 claim IDs = Q5 claim IDs: YES (3690 vs 3690)`.
- Page Queries: "Q4 on central", "Q5 on central", "Q4 = Q5?". Raw SQL: block D5.

## D6 Delay 30 ms
```sh
make delay-on DEPLOY=deploy.toml
for q in 1 2 3; do make query Q=$q DEPLOY=deploy.toml 2>&1 | grep "rows in"; done
make delay-off DEPLOY=deploy.toml
make delay-status DEPLOY=deploy.toml 2>&1 | head -n 1
```
- → `delay ON: 30 ms on packets from the central container (eth0) to <B>`.
- → Q1 ~18 ms (as without delay), Q2 ~3.2 s (without: ~0.7 s), Q3 ~1.6 s (without: ~0.19 s).
- → `delay OFF: removed the 30 ms qdisc from the central container (eth0)`, then
  `delay: off (configured delay_ms = 30; …)`.
- The switch exists only in the terminal. With the delay on, page Queries shows the same slowdown. Raw SQL: block D6.

## D7 Inserts (these commands write rows)
```sh
DEPLOY=deploy.toml python3 scripts/demo.py d7
make query Q=3 DEPLOY=deploy.toml 2>&1 | grep -E "rows in|reference"
make check DEPLOY=deploy.toml 2>&1 | tail -n 1
```
- → `[1]` holder on south (machine B), `[2]` policy on south, `[3]` claim `stored on north … flagged cross-region`,
  `[4]` `100 written`; every tile `PASS … <= 2.0 s`; `demo d7: OK`; the `RESULT` line gives `holder=`, `cross_claim=`.
- → `136 rows` (135 + the new claim), `reference: IDENTICAL`; `check OK: 127 passed, 0 failed`.
- Page New contract does the same by hand. Raw SQL, where a row is stored: block D7.

## D8 Station outage
```sh
make stop STATION=south DEPLOY=deploy.toml
make query Q=1 DEPLOY=deploy.toml 2>&1 | tail -n 3
make query Q=2 DEPLOY=deploy.toml 2>&1 | tail -n 4
curl -s -w '\nHTTP %{http_code}\n' -X POST -H 'Content-Type: application/json' \
  -d '{"full_name":"Demo Down","birth_year":1980,"home_region":"south"}' \
  "$(python3 ridb/config.py --deploy deploy.toml app-url entry)api/holder"
make start STATION=south DEPLOY=deploy.toml
make query Q=2 DEPLOY=deploy.toml 2>&1 | tail -n 4
```
- → `ridb: south stopped on machine B`; page Monitoring: the south tile turns red.
- → Q1 still works: `25 rows in … ms`, `reference: IDENTICAL` (north is on machine A).
- → Q2 fails after ~4 s: `query FAILED: Q2 failed: could not connect to server "south" … Connection timed out`.
- → the `curl` asks the entry service (its URL comes from `deploy.toml`) to insert a holder for south: `HTTP 503`,
  `south (machine B, …) is unreachable … Nothing was written; the write is not redirected to another station.`
  Run it only while south is stopped: with south up it writes a holder.
- → `ridb: south ready: SELECT 1 on <B>:5435`; the tile turns green; Q2 gives its 3 rows, `reference: IDENTICAL`.
- All in one command (it writes rows): `DEPLOY=deploy.toml python3 scripts/demo.py d8 --station south` →
  `south tile red`, writes `HTTP 503`, `failures only for south`, `south tile green`, `demo d8: OK`.

## Raw SQL (optional)
- Only to type raw SQL in D3–D7; the `make query` lines above need none of this. Paste once per terminal:
```sh
sql() { DEPLOY=deploy.toml scripts/ridb.sh sql "$@"; }
each() { for s in north central south; do echo "-- $s"; sql $s -c "$1"; done; }
read -r -d '' Q1 <<'SQL'
SELECT p.plan_code, pl.name AS plan_name, pl.line, count(*) AS policies, sum(p.premium) AS total_premium
FROM policy p JOIN policyholder h ON h.holder_id = p.holder_id JOIN plan pl ON pl.plan_code = p.plan_code
WHERE h.home_region = 'north' AND p.start_date >= DATE '2025-01-01' AND p.start_date < DATE '2026-01-01'
GROUP BY p.plan_code, pl.name, pl.line ORDER BY p.plan_code
SQL
read -r -d '' Q2 <<'SQL'
WITH premium AS (
    SELECT h.home_region AS region, sum(p.premium) AS total_premium
    FROM all_policy p JOIN all_policyholder h ON h.holder_id = p.holder_id
    WHERE p.start_date >= DATE '2025-01-01' AND p.start_date < DATE '2026-01-01' GROUP BY h.home_region
), approved AS (
    SELECT h.home_region AS region, sum(c.amount) AS approved_amount
    FROM all_claim c JOIN all_policy p ON p.policy_id = c.policy_id
    JOIN all_policyholder h ON h.holder_id = p.holder_id
    WHERE c.status = 'approved' AND c.claim_date >= DATE '2025-01-01' AND c.claim_date < DATE '2026-01-01'
    GROUP BY h.home_region
)
SELECT coalesce(pr.region, a.region) AS region, coalesce(a.approved_amount, 0) AS approved_amount,
       coalesce(pr.total_premium, 0) AS total_premium,
       round(coalesce(a.approved_amount, 0) / nullif(pr.total_premium, 0), 6) AS claim_ratio
FROM premium pr FULL JOIN approved a ON a.region = pr.region ORDER BY region
SQL
read -r -d '' Q3 <<'SQL'
SELECT c.claim_id, c.claim_date, c.claim_type, c.amount, c.status, c.policy_id, h.holder_id, h.home_region,
       o.region AS office_region, (h.home_region <> o.region) AS cross_region
FROM all_claim c JOIN office o ON o.office_id = c.office_id
JOIN all_policy p ON p.policy_id = c.policy_id JOIN all_policyholder h ON h.holder_id = p.holder_id
WHERE c.office_id = 27 AND o.region = 'south'
  AND c.claim_date >= DATE '2025-01-01' AND c.claim_date < (DATE '2025-01-01' + INTERVAL '1 month')::date
ORDER BY c.claim_id
SQL
read -r -d '' Q4 <<'SQL'
SELECT c.claim_id, (c.detail ->> 'days_inpatient')::integer AS days_inpatient, t.total_cost
FROM all_claim c CROSS JOIN LATERAL (
    SELECT sum((i.item ->> 'cost')::numeric) AS total_cost
    FROM jsonb_array_elements(c.detail -> 'items') AS i(item)
) t
WHERE c.claim_type = 'health' AND c.detail @@ '$.days_inpatient >= 5' AND t.total_cost > 20000000
ORDER BY c.claim_id
SQL
read -r -d '' Q5 <<'SQL'
SELECT ch.claim_id, ch.days_inpatient::integer AS days_inpatient, sum(i.cost) AS total_cost
FROM all_claim_health ch JOIN all_claim_health_item i ON i.claim_id = ch.claim_id
WHERE ch.days_inpatient >= 5
GROUP BY ch.claim_id, ch.days_inpatient HAVING sum(i.cost) > 20000000 ORDER BY ch.claim_id
SQL
echo "${#Q1} ${#Q2} ${#Q3} ${#Q4} ${#Q5}"
```
- → `375 935 517 372 293`: the five queries are loaded. They are the text the system runs (`sql/queries/q*.sql`;
  Q3 with its default office 27, month 2025-01). `all_<table>` is central's view over the three stations.
- `sql <station> -c "<SQL>"` runs psql against that station, at the address `deploy.toml` gives; station = `north`,
  `central`, `south`, `reference`. `each "<SQL>"` asks north, central and south in turn.
- One station alone, or the reference: `"${Q3//all_/}"`. Plan instead of rows: `"EXPLAIN (VERBOSE) $Q3"`.
- Block D3:
```sh
sql north -c "$Q1" | tail -n 2
sql north -c "EXPLAIN (VERBOSE) $Q1" | grep "Scan on"
sql central -c "$Q2"
sql reference -c "${Q2//all_/}"
```
- → `(25 rows)`; 3 plan lines, all `Seq Scan on public.…`; the same 3 rows from central and from the reference.
- Block D4:
```sh
sql central -c "$Q3" | tail -n 2
sql central -c "EXPLAIN (VERBOSE) $Q3" | grep -E "Foreign Scan on|Remote SQL.*WHERE"
each "${Q3//all_/}" | grep -E "^-- |rows\)"
```
- → `(135 rows)`; 6 `Foreign Scan on north.…`/`south.…`, the two claim scans with
  `WHERE ((claim_date >= '2025-01-01')) AND ((claim_date < '2025-02-01')) AND ((office_id = 27))`;
  each station alone: north `(9 rows)`, central `(5 rows)`, south `(121 rows)`.
- Block D5:
```sh
sql central -c "$Q4" | tail -n 2
sql central -c "$Q4" | cksum; sql central -c "$Q5" | cksum
```
- → `(3690 rows)`; two equal lines `828124503 147695`: jsonb and relational give the same output.
- Block D6, while the delay is on:
```sh
sql central -c '\timing on' -c "$Q2" | tail -n 1
```
- → `Time: ~3100 ms` (without delay: ~640 ms).
- Block D7. Use the ids of the `RESULT` line of `demo.py d7`; the two below are rows of the fresh load:
```sh
ID=306
H=1
each "SELECT claim_id, policy_id, office_id, claim_date, claim_type FROM claim WHERE claim_id = $ID"
sql central -c "SELECT claim_id, policy_id, office_id, claim_type FROM all_claim WHERE claim_id = $ID"
each "SELECT holder_id, full_name, home_region FROM policyholder WHERE holder_id = $H"
sql north -c "SELECT claim_type, jsonb_pretty(detail) FROM claim WHERE claim_id = $ID"
sql north -c "SELECT * FROM claim_health WHERE claim_id = $ID"
sql north -c "SELECT * FROM claim_health_item WHERE claim_id = $ID"
```
- → claim 306: north `(1 row)` (`306 | 23169 | 27 | 2025-01-13 | health`), central `(0 rows)`, south `(0 rows)`;
  through central's view `all_claim`: `(1 row)`.
- → holder 1: north `(0 rows)`, central `(0 rows)`, south `(1 row)` (`1 | Lê Ngọc Hương | south`).
- → jsonb: `hospital` BV Bạch Mai, `days_inpatient` 2, items DRUG 11800000 and BED 2600000; relational: the same
  in `claim_health` (1 row) and `claim_health_item` (2 rows). Other types: `claim_motor`, `claim_motor_part`,
  `claim_property`.
- The same with psql inside the station's own container. These read no config; the names are those of `make ps`:
```sh
docker exec ridb-a-north-1 psql -U postgres -d insurance -c "SELECT count(*) FROM claim"
docker exec ridb-a-central-1 psql -U postgres -d insurance -c "SELECT count(*) FROM all_claim"
DEPLOY=deploy.toml scripts/ridb.sh on B \
  docker exec ridb-b-south-1 psql -U postgres -d insurance -c "SELECT count(*) FROM claim"
```
- → `23796`, `60000`, `25893`.
- Pasting: every block here can be pasted whole. A line of your own with `docker exec -i`, `docker run -i` or `ssh`
  needs `</dev/null` at its end: in bash 5.0 and older it otherwise swallows the lines pasted after it.

## Before the session, recovery
- From empty (deletes every row added since the load, ~45 s, see D1): `./build.sh deploy.toml --reset`
- Delay left on: `make delay-off DEPLOY=deploy.toml`
- A station not back: `make start STATION=south DEPLOY=deploy.toml`
- A whole machine not back: `make up MACHINE=B DEPLOY=deploy.toml`
- Web app or entry service not answering: `make dash DEPLOY=deploy.toml`, `make entry DEPLOY=deploy.toml`
- Other cases: [RUNBOOK.md](RUNBOOK.md), section Recovery.

## Environment (optional)
- Needed on the control device: `bash`, `python3` ≥ 3.8, `make`, `tar`, `ssh`. Docker runs on the machines.
- With conda, if you prefer: `bash scripts/setup_conda_env.sh`, then `conda activate ridb` (python 3.10 + make;
  Docker, ssh and tar are only checked).

## Where things are
- `<A>`, `<B>`: each machine's `host` in `deploy.toml`. `make describe DEPLOY=deploy.toml` prints the map.
- The config file: `make … DEPLOY=<file>`; `./build.sh <file>`; `DEPLOY=<file> scripts/ridb.sh …` and
  `DEPLOY=<file> python3 scripts/demo.py …` (environment variable); `python3 ridb/config.py --deploy <file> …`.
  Left out, each of them reads `deploy.toml`.
- Web app `http://<A>:8002/`: Monitoring `/`, New contract `/entry`, Records `/records`, Queries `/query`,
  Figures `/figures`. Entry service: `http://<A>:8001/`.
- → values are from a fresh `lab` load on two machines. Full runbook: [RUNBOOK.md](RUNBOOK.md).
  Tiếng Việt: [DEMO_NOTE.vi.md](DEMO_NOTE.vi.md).
