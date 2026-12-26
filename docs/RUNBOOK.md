# Defense runbook (D1–D8)

One page for the 12-minute demo. Every command runs **on machine A** (the control device, central's
machine) from the repository root, unless stated otherwise. `<A>` is machine A's `host` from
`deploy.toml` (`make describe` prints it). Expected output is abridged; numbers are from the
`lab` dataset on the k = 2 test pair.

Short note with only the terminal commands and the raw SQL of Q1–Q5: [DEMO_NOTE.md](DEMO_NOTE.md)
([Tiếng Việt](DEMO_NOTE.vi.md)).

## Before the session (not timed)

| Step | Command | Expected |
|---|---|---|
| System up, data loaded | `make all` | ends with `check OK: 127 passed, 0 failed`, then `entry UI : http://<A>:8001/` and `dashboard: http://<A>:8002/` |
| Delay off | `make delay-off` | `delay OFF: ...` |
| Browser | open `http://<A>:8002/`: the web app. Its left navigation has Monitoring (`/`), New contract (`/entry`), Records (`/records`), Queries (`/query`), Figures (`/figures`). For D7, open Monitoring and New contract in two windows side by side. Port 8001 is still the entry service (same New contract page, JSON API for `scripts/demo.py`) | Monitoring: status line "All 4 databases up · all 10 tables match the reference", 4 green tiles (north, central, south, reference), every summary row `=` |
| Look (optional) | sidebar bottom: Theme (Atom One Light, Atom One Dark, Classic); drag the sidebar's right edge to resize, the button next to Theme collapses it to icons | kept by the browser across pages and reloads; all times shown are UTC+7 |
| Optional (extra beyond the assignment) | show it in the browser: `http://<A>:8002/query` (e.g. `?q=3&analyze=1&run=1`) | Q1–Q5 with the retrieval graph and plan tree; Q3 on central: 3 stations, `reference: IDENTICAL` |

## The demo (about 7 minutes of commands; the rest is talking)

| Demo | Command | Expected output (abridged) |
|---|---|---|
| D1 | `make all` | `5/6 ... SKIPPED, data kept (complete lab load ...)`, `check OK: 127 passed, 0 failed`, the station map (`machine A ... north:5434 central:5433 reference:5436 entry:8001 dash:8002`, `machine B ... south:5435`) and both URLs. About 30 s. |
| | `make ps` | `ridb-a-central-1`, `ridb-a-north-1`, `ridb-a-reference-1`, `ridb-a-entry-1`, `ridb-a-dash-1` on A; `ridb-b-south-1` on B; stations `Up ... (healthy)` |
| | dashboard (Monitoring, `http://<A>:8002/`) | 3 green station tiles + reference; per-table counts, e.g. `policyholder` north 7934, central 3389, south 8677 |
| D2 | `make check` | 12 groups (`== Reachability` … `== Queries`), every line `PASS`, last line `check OK: 127 passed, 0 failed` |
| D3 | `make query Q=1 EXPLAIN=1` | plan with only `Seq Scan on public.…`, `stations touched: north; Foreign Scan nodes: 0`, 25 rows, `reference: IDENTICAL (25 rows, ...)` |
| | `make query Q=2` | 3 rows (central 10.179222, north 9.652535, south 9.806620), `reference: IDENTICAL (3 rows, ...)` |
| D4 | `make query Q=3 EXPLAIN=1` | `parameters: office 27 (...), month 2025-01: 135 claims, 14 cross-region [rule]`; 6 `Foreign Scan` nodes with `Remote SQL: ... WHERE ((claim_date >= '2025-01-01')) AND ((claim_date < '2025-02-01')) AND ((office_id = 27))`; `stations touched: central, north, south`; `rows by storing station: north 9, central 5, south 121; cross-region rows: 14`; `reference: IDENTICAL` |
| | `make query Q=3 ON=south` (why central must ask every station) | `121 rows`, `reference: DIFFERENT: reference 135 rows, south 121 rows; missing 14`, the missing rows are the cross-region claims stored on north and central; `query FAILED`, make exits 2 (expected) |
| D5 | `make query Q=4,5` | Q4 and Q5 each `3690 rows`, `reference: IDENTICAL`, then `Q4 claim IDs = Q5 claim IDs: YES (3690 vs 3690)` |
| D6 | `make delay-on` | `delay ON: 30 ms on packets from the central container (eth0) to <B>` |
| | `make query Q=1` then `make query Q=2` then `make query Q=3` | the `N rows in X ms` lines: Q1 about the same as without delay (a few ms, ~6–20 ms on the shared server); Q2 ~2.7–3.2 s instead of ~0.6 s; Q3 ~1.2–1.6 s instead of ~0.13 s (the first run of a session also opens the FDW connections, so it is the slowest) |
| | `make delay-off` | `delay OFF: removed the 30 ms qdisc from the central container (eth0)` |
| | (talk) `results/results.csv`, `docs/RESULTS_NOTES.md` | measured medians and the round-trip explanation |
| D7 | `python3 scripts/demo.py d7` | `[1]` holder written to south (machine B); `[2]` policy on south; `[3]` a north policy's claim filed at southern office 27 in 2025-01, `stored on north ... flagged cross-region`; `[4]` `100 written`; every tile change `PASS ... <= 2.0 s`; `demo d7: OK` |
| | `make query Q=3` | one more row than before (136 after the first D7 on a fresh load): the new cross-region claim, `stored_on north`; `reference: IDENTICAL` |
| | `make check` | `check OK: 127 passed, 0 failed` |
| D8 | `python3 scripts/demo.py d8 --station south` | `south tile red ...`; other tiles keep updating; summary rows `incomplete`; holder, policy and claim writes to south `HTTP 503` (refused, not redirected); `failures only for south`; then `south tile green`, `write to south works again`, `event log shows lost then restored`; `demo d8: OK` |
| | during D8, in a second terminal: `make query Q=1` and `make query Q=2` | while south is down: Q1 prints 25 rows (north is on A); Q2 prints `ERROR (no result): could not connect to server "south" ... Connection timed out` after about 5 s |

D7 and D8 can also be done by hand in the browser, on New contract (`http://<A>:8002/entry`), tab
"Single rows · advanced": "Holder only" with region `south` → the result's **Next: add a policy for
holder N →** → "Policy only" → **Next: file a claim on policy N →** → the Claim form. For the
cross-region claim use the Claim tab: "policy stored on" `north`, "Pick a random policy only",
office 27, date in 2025-01 (the form proposes a date inside the policy's period and says which;
type 2025-01-15 if it proposed another one, so that the claim falls in the Q3 month). For D8 `make stop STATION=south`, try the same holder form (red result,
HTTP 503, the path stops at the station, nothing written), `make query Q=1` (works), `make query
Q=2` (fails), `make start STATION=south`, `make query Q=2` (works).

### D7 in the browser: one record in, where it is stored, and that it is nowhere else

Extra demo point. The D7 commands above stay the reference. All on `http://<A>:8002/entry`.

| Step | In the browser | Expected |
|---|---|---|
| 1 Write a contract for one region | tab **Contract**: "Fill with random data" with region `south` (or type the customer), **Save contract** | result `✓ WRITTEN · contract · HTTP 200`; the path: Form → Entry service `home_region = south → station south` → Station south (machine B, its address) with the statements `BEGIN … INSERT INTO policyholder ✓ … INSERT INTO policy ✓ … COMMIT` → Rows written: `policyholder` and `policy`, both keys `mod 3 = 2 → south's sequence` → Reference mirror applied |
| 2 The record as stored | same result, "As stored on south" | the `policyholder` row and the `policy` row read back from south: one record became 2 rows in 2 tables |
| 3 Find it | **Find it** → **Check all** (or one button per station) | `south … ✓ 1 row · it is stored here`; `north … 0 rows · not on north`; `central … 0 rows · not on central`; `through central … ✓ 1 row · stored_on = south`; `reference … ✓ 1 row in the reference copy`; each card shows the SQL that ran |
| 4 A claim on it | the result's **Next: file a claim on policy N →**, then **File claim** | Claim form opens with the policy id and the right type; result: one claim became rows in `claim` + `claim_motor` + `claim_motor_part` (or the health / property tables); "As stored" shows the `claim.detail` **jsonb** document beside the **relational** rows |
| 5 One transaction, with real input | tab **Claim**: example "health claim with the item code DRUG twice", **File claim** | `✕ ROLLED BACK · HTTP 422`; statements: `INSERT INTO claim ✓`, `INSERT INTO claim_health ✓`, item SURG ✓, item DRUG ✓, second DRUG `✗ duplicate key value violates unique constraint "claim_health_item_pkey"`, `ROLLBACK`; Find it → Check all: 0 rows everywhere, detail tables 0; Monitoring counts unchanged. Then "Remove the duplicate item and send the same claim again →": all ✓, `COMMIT`, found on its station |
| 6 The same record again | press **File claim** once more on a claim just written | `✕ REFUSED · same record again · HTTP 409`, names the existing claim; nothing written. "Write it anyway … (allow_duplicate = 1)" is the deliberate repeat |
| 7 All-or-nothing for a contract | tab **Contract**: example "use plan code PL99", **Save contract** | `✕ ROLLED BACK · HTTP 422` at `INSERT INTO policy`; the customer row is not on any station (Find it: 0 rows everywhere) |
| 8 Look it up later | **Records** (`/records`): search by name (accents and case ignored), birth year, region; open the customer | `stored_on` south, each station's answer (`0 rows` on north and central), contracts and claims; "Search on: north only" for that customer gives `0 rows on north`. Tab **Browse tables**: database, table, category → row count and rows |

## Browser route for D3–D6 and N1–N5 (alternative to the commands)

Extra beyond the assignment; the commands above remain the reference.

| Step | In the browser (`http://<A>:8002/`, navigation: Queries, Figures) | Expected |
|---|---|---|
| D3 | `/query`, demo guide: "Q1 on north", then "Q2 on central" | ✓ marks: `Foreign Scan nodes 0, IDENTICAL`; `IDENTICAL (3 rows)` |
| D4 | "Q3 on central + ANALYZE", then "Q3 on south — DIFFERENT is intended"; open "EXPLAIN (ANALYZE, VERBOSE) — raw plan text" | ✓ `IDENTICAL, stations touched: central, north, south`; ✓ `DIFFERENT, as intended`; raw plan with 6 highlighted Foreign Scans and "same plan as the tree ✓" |
| D5 | "Q4 on central", "Q5 on central", "Q4 = Q5?" | ✓ `YES: Q4 N rows = Q5 N rows, same claim_id set` (3690 on a fresh load) |
| D6 | type `make delay-on` in a terminal, then "Q1 on north", "Q2 on central", "Q3 on central"; `make delay-off` at the end | badge `delay 30 ms: ON`; each run's time next to the saved no-delay median (Q1 about the same, Q2 and Q3 several times slower) |
| N1–N5 | `/figures` (N2: "compute now"; N3: "measure now" in the current delay state) | one card per figure: the assignment's wording, the numbers, "live, read now" or "measured by make bench on …" on each block |

## Which station to stop in D8


| k | Stop | Why |
|---|---|---|
| 2 | `south` (machine B) | Q1 runs on `north`, which is on machine A, so Q1 keeps working while Q2 fails |
| 3 | `south` (machine C) | `north` has its own machine B; stopping it would break Q1. Stopping south keeps Q1 working |

The command is the same: `python3 scripts/demo.py d8 --station south` (or `make stop STATION=south`
/ `make start STATION=south`). Run it on the control device: only it has SSH keys for the other
machines.

## Recovery

| Problem | Fix |
|---|---|
| A machine got a new address (e.g. the backup hotspot) | Edit its `host` (and `ssh`) in `deploy.toml`, then `./build.sh deploy.toml`. The data is kept (the load is skipped); `make link` rebuilds the FDW servers with the new address, the UIs restart, `make check` runs. About 30 s |
| Delay left on (Q2/Q3 slow) | `make delay-off`, check with `make delay-status` (`delay: off`) |
| A station stopped and not back | `make start STATION=<s>` (waits for `SELECT 1`). A whole machine: `make up MACHINE=<m>` |
| Entry UI or dashboard not answering | `make entry` / `make dash` (recreates the container and waits for `/healthz`). New contract shows "The entry service is not reachable" while only the entry service is down, and recovers by itself after `make entry` |
| `make check` fails after hand-made SQL changes | `make load` (reloads all four databases from empty, ~6 s) then `make link`, or the clean rebuild below |
| Anything else / start from zero | `./build.sh deploy.toml --reset`: deletes all station volumes on every machine and rebuilds, generates, loads, links, checks, starts the UIs. About 45 s with images built |
| `make ps` shows an image ID instead of `ridb-station:18` | The image was rebuilt under another project name. `make up MACHINE=<m>`; the data volumes are kept |
