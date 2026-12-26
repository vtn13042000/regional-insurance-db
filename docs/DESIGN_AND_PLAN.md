# Regional Insurance Database — Design and Implementation Plan

CS5104 Advanced Database Systems · final group project · Topic 5 (Bảo hiểm ba văn phòng vùng)

Vietnamese version: [DESIGN_AND_PLAN.vi.md](DESIGN_AND_PLAN.vi.md)

## About this document

**Objective.** Take a centralized insurance schema and distribute it over **three PostgreSQL 18
stations** (`north`, `central`, `south`) running on **at least two machines on a LAN**. The
system must answer five fixed queries with the same results as a centralized reference database,
accept new data through an entry UI, show its state on a live dashboard, and be measured with and
without a 30 ms network delay. One config file describes the machines, and one script builds the
whole system from it for any number of machines k ≥ 2.

**What this document is.** The single description of what we build and why: the requirements we
must meet (section 0), the distributed design (section 1), how it is deployed and operated
(sections 2–7), and the order in which it is implemented and tested (section 8). It can be read
without any other file. "The brief" always means the course requirements summarized in section 0.

**How to read it.**

| If you want to… | Read |
|---|---|
| Understand the assignment and what is graded | Section 0 |
| Defend the distribution design in the oral exam | Section 1, then section 9 |
| Deploy on your own machines | Sections 2 and 7 (and `README.md` for the commands) |
| Know what the checks and measurements prove | Sections 4 and 6 |
| See what is built, in what order, and how each step is accepted | Section 8 |
| See what is still unproven | Section 10 |

**Terms.** A *station* is one PostgreSQL instance holding one region's data. A *machine* is a
physical host; a machine can run several stations. The *coordinator* is the `central` station,
which also answers global queries through `postgres_fdw`. The *reference* is a separate,
unfragmented copy of the data used only to verify results. A *fragment* is the part of a table
stored on one station. The *control device* is wherever `build.sh` is run.

**Status.** Updated when a phase passes its independent quality check.

| Phase (section 8) | State |
|---|---|
| 0 — Config, build, transport | Done. Verified on two real machines (k = 2) |
| 1 — Schema, load, check | Done. Verified on two real machines (k = 2), mini and lab |
| 2 — Queries, delay, bench | Done. Verified on two real machines (k = 2) |
| 3 — Entry UI, dashboard | Done. Verified on two real machines (k = 2) |
| 4 — Defense readiness | Done on two real machines (k = 2): clean-volume `make all`, runbook, timed rehearsals, README. Left to the group: report, slides, tag `final` |

A real three-machine run (k = 3) has not been done; only the config resolution for it is tested.

---

## 0. The assignment

### 0.1 Scenario and data

An insurer operates in three regions, each with its own offices. A policy is kept at the regional office that issued
it. A policyholder may file a claim at an office in another region; about 5–10% of claims are
filed that way.

| Region / station | Share of policyholders |
|---|---:|
| `north` | 40% |
| `central` (the coordinator) | 17% |
| `south` | 43% |

Data comes only from the instructor's generator, `datagen/de05_insurance/generate.py`, with the
fixed seed **846051**. The file must not be modified. Size `mini` is a few dozen rows for
inspection. Size `lab` is used for measurement: 20,000 policyholders, 40,000 policies, 60,000
claims, 30 offices, 25 plans. The generator writes one CSV per table and a `summary.json` with
row counts per table, per region, cross-region, and per claim type.

### 0.2 Centralized schema

Tables and columns may not be added, removed or renamed. Indexes, `CHECK` constraints and views
may be added.

| Table | Columns | Keys |
|---|---|---|
| `plan` | `plan_code text`, `name text`, `line text` (motor, health, property) | PK `plan_code` |
| `office` | `office_id integer`, `name text`, `region text` | PK `office_id` |
| `policyholder` | `holder_id integer`, `full_name text`, `birth_year smallint`, `home_region text` | PK `holder_id` |
| `policy` | `policy_id integer`, `holder_id integer`, `plan_code text`, `start_date date`, `end_date date`, `premium numeric` | PK `policy_id`; FK `holder_id → policyholder`, `plan_code → plan` |
| `claim` | `claim_id integer`, `policy_id integer`, `office_id integer`, `claim_date date`, `claim_type text` (motor, health, property), `amount numeric`, `status text` (pending, approved, rejected), `detail jsonb` | PK `claim_id`; FK `policy_id → policy`, `office_id → office` |
| `claim_motor` | `claim_id integer`, `plate text`, `damage_level text` (light, medium, heavy), `garage text` | PK `claim_id`; FK `claim_id → claim` |
| `claim_motor_part` | `claim_id integer`, `part text` | PK `(claim_id, part)`; FK `claim_id → claim_motor` |
| `claim_health` | `claim_id integer`, `hospital text`, `days_inpatient smallint` | PK `claim_id`; FK `claim_id → claim` |
| `claim_health_item` | `claim_id integer`, `code text`, `cost numeric` | PK `(claim_id, code)`; FK `claim_id → claim_health` |
| `claim_property` | `claim_id integer`, `damaged_area_m2 numeric`, `cause text`, `photos_count smallint` | PK `claim_id`; FK `claim_id → claim` |

`claim.detail` holds the same information as the claim's relational detail rows. Its shape
depends on `claim_type`:

| Type | JSON | Relational equivalent |
|---|---|---|
| `motor` | `plate`, `damage_level`, `garage`: strings. `parts`: array of strings | `claim_motor`; one `claim_motor_part` row per element of `parts` |
| `health` | `hospital`: string. `days_inpatient`: number. `items`: array of `{code: string, cost: number}` | `claim_health`; one `claim_health_item` row per element of `items` |
| `property` | `damaged_area_m2`, `photos_count`: numbers. `cause`: string | `claim_property` |

### 0.3 The five queries

| | Query |
|---|---|
| Q1 | Total premium per plan for northern policyholders, year 2025 |
| Q2 | Claim ratio per region, year 2025, across all three stations: approved `amount` divided by total premium |
| Q3 | Claims filed at one southern office in one month, including policyholders from other regions |
| Q4 | Health claims with `days_inpatient ≥ 5` and total item cost > 20 million VND, from the `jsonb` column |
| Q5 | The same as Q4, from `claim_health` and `claim_health_item` |

### 0.4 Hard constraints

1. Each station keeps its own region's data. Data may not be collected on one station.
2. Every fragmented table must be complete, reconstructible and disjoint.
3. Q1 runs entirely on one station; its `EXPLAIN` has no `Foreign Scan`.
4. The coordinator answers Q1–Q5 with results identical to the centralized reference.
5. Every primary and foreign key is either enforced or checkable by a query.
6. The schema is not changed (see 0.2).

Deployment: machine A runs the coordinator, the entry UI and the dashboard; machine B runs at
least one station. A `deploy.toml` records station → machine, address and port. PostgreSQL ports
are published on the LAN, cross-station queries use `postgres_fdw`, and the coordinator has a view
`all_<table>` for every fragmented table. Required make targets: `up MACHINE=A|B`, `data`, `load`,
`link`, `check`, `bench`, `delay-on`, `delay-off`, `entry`, `dash`, `all`, `down`.

Entry UI: add a main object and a dependent row, including a cross-region one; show the right
fields for the chosen `jsonb` type; write directly to the correct station, `jsonb` and relational
rows in one transaction; say which station and machine was written; on an unreachable station
report an error and never write elsewhere; offer "add N random rows".

Dashboard: one tile per station with machine, address, green/red state and per-table row counts,
read directly from each station (not through `postgres_fdw`); a summary against the reference; an
event log (new rows, connection lost, connection restored); refresh within 2 seconds.

### 0.5 What must be demonstrated and explained

| Demo | Action | Must show |
|---|---|---|
| D1 | `make all` on ≥ 2 machines | 3 stations running, fragment counts as expected, 3 green tiles |
| D2 | `make check` | The three fragmentation rules hold; PKs and FKs hold system-wide |
| D3 | Q1, Q2 | Same results as the reference; Q1 has no `Foreign Scan` |
| D4 | Q3 | Correct result; which stations it touches and why |
| D5 | Q4, Q5 | `jsonb` and relational versions agree |
| D6 | Delay on/off, rerun Q1–Q3 | Q1 almost unchanged; Q2, Q3 slower; explain the increase |
| D7 | Insert one row on machine B's station, one cross-region row, 100 random rows | Correct tile changes within 2 s; Q3 sees the new row; D2 still passes |
| D8 | Stop a station on machine B, then start it | Tile red then green; entry reports an error while it is down; Q1 still runs; Q2 fails, then works again |

| Figure | To explain |
|---|---|
| N1 | Rows per fragment: why those proportions, and that totals match the reference |
| N2 | Stations touched per query, from `EXPLAIN (VERBOSE)`: the `Foreign Scan` nodes and which conditions are pushed down |
| N3 | Q1–Q3 times with and without 30 ms delay, explained by round trips and remote stations, same-machine versus other-machine |
| N4 | Share of cross-region rows; why they force Q3 over the network; a prediction for 30% |
| N5 | Size of `jsonb` versus the relational form, with and without a GIN index |

Measurement method: each query 5 times, discard the first, take the median. Save
`results/results.csv` and the `EXPLAIN` output of Q1–Q5.

Deliverables: a report (PDF, A4, at most 10 pages), the GitHub repository tagged `final` with a
`README.md` that shows how to rebuild the system and discloses AI assistance, slides, and a live
25-minute defense (12 minutes of demo D1–D8). Grading: design 1.5, working system 3.5, figures
and report 2.5, oral 2.5. Running on one machine only caps the system score at half.

---

## 1. Distributed design

### 1.1 Fragmentation and allocation

The system always has three stations, `north`, `central` and `south`, because the brief fixes
them. Only the number of machines varies.

| Table | Fragmentation | Predicate or parent | Enforced by |
|---|---|---|---|
| `policyholder` | Primary horizontal | `home_region = '<station>'` | `CHECK (home_region IS NOT NULL AND home_region = '<station>')` |
| `policy` | Derived horizontal | follows `policyholder` via `holder_id` | local FK, `CHECK (holder_id IS NOT NULL)` |
| `claim` | Derived horizontal | follows `policy` via `policy_id` | local FK, `CHECK (policy_id IS NOT NULL)`, JSONB `CHECK` |
| `claim_motor`, `claim_health`, `claim_property` | Derived horizontal | follow `claim` | local FK from the schema |
| `claim_motor_part`, `claim_health_item` | Derived horizontal | follow their subtype table | local FK from the schema |
| `plan`, `office` | Replicated to every station | full copy | loaded from the same CSV, compared by `make check` |

**The five options, and which we use.** The brief offers five choices per table. We use three:
one primary horizontal fragmentation (`policyholder`), seven derived horizontal fragmentations,
and two replicated tables (`plan`, `office`). The other two are not used:

- **Vertical fragmentation** (and hybrid): no query needs only some columns of a table at a
  different place than the rest, so a column cut would add a join to rebuild every row and gain
  nothing. The `jsonb` column and the `claim_*` tables hold the same information in two forms on
  the same station; that is not vertical fragmentation.
- **Kept at one station:** no table is used by one site only. Every table is either needed by all
  stations (so it is copied) or belongs to regions (so it is split). In particular nothing is
  stored only on `central`: as a station it holds just its own region's fragment, and as
  coordinator its foreign tables and `all_<table>` views hold no rows. The reference database does
  hold all data unsplit, but it is a verification tool outside the distributed design.

A claim is stored with its policy, not at the office where it was filed. `claim.office_id` records
the filing office. A cross-region claim is therefore a row whose `office.region` differs from the
station that stores it. That is the row that forces Q3 across the network.

Why the three correctness rules hold:

- **Complete.** Every holder has exactly one of three regions, and every dependent row has exactly
  one parent chain ending at a holder. The loader fails on an unknown region or a missing parent.
- **Disjoint.** The three predicates on `home_region` are mutually exclusive, and derived fragments
  inherit that through a single-valued FK.
- **Reconstructible.** `all_<table>` is the `UNION ALL` of the three fragments. `make check`
  compares it to the reference as a multiset of full rows, not as a row count.

### 1.2 Keys

- Generator IDs are kept unchanged.
- New `holder_id`, `policy_id` and `claim_id` values come from one sequence per table per station,
  with `INCREMENT 3`. The start is the first value above the generated maximum with
  `id mod 3 = offset`, where the offset is 0 for north, 1 for central and 2 for south.
- Sequences are not tables or columns, so the schema rule is respected. The entry application calls
  `nextval` explicitly.
- Detail tables inherit the globally unique `claim_id`.

### 1.3 Foreign keys

| FK | Parent and child on the same station? | Handling |
|---|---|---|
| `policy.holder_id → policyholder` | Yes, by derivation | Real FK on each station |
| `policy.plan_code → plan` | Yes, `plan` is replicated | Real FK on each station |
| `claim.policy_id → policy` | Yes, by derivation | Real FK on each station |
| `claim.office_id → office` | Yes, `office` is replicated | Real FK on each station |
| Five detail-table FKs | Yes | Real FK on each station |

No FK crosses stations. The only cross-station integrity condition is that the catalog replicas
stay identical, and `make check` verifies it by query.

### 1.4 JSONB constraint

One `CHECK` on `claim`, selected by `claim_type`, wrapped in `COALESCE(..., false)` so a missing
key fails instead of passing as SQL NULL:

- `motor`: `plate`, `damage_level`, `garage` are strings, `damage_level` is one of
  light/medium/heavy, `parts` is an array whose members are all strings.
- `health`: `hospital` is a string, `days_inpatient` is a number, `items` is an array of objects
  each with a string `code` and a numeric `cost`.
- `property`: `damaged_area_m2` and `photos_count` are numbers, `cause` is a string.

Array members are validated with `jsonb_path_exists`, which is immutable and allowed in a `CHECK`.
Agreement between `detail` and the relational rows cannot be a `CHECK` because it spans tables.
The entry application writes both from one validated input in one transaction, and `make check`
verifies agreement.

### 1.5 Query conventions

The brief does not define "year 2025" for a policy or a claim. We fix it once and use the same
definition in the reference and distributed versions, and label it as our convention in the report.

| Query | Definition | Runs on |
|---|---|---|
| Q1 | Sum of `premium` by plan for `north` holders, policies with `start_date` in [2025-01-01, 2026-01-01) | `north` directly. A coordinator version exists for comparison only. |
| Q2 | Per holder region: sum of approved `amount` with `claim_date` in 2025, divided by sum of `premium` with `start_date` in 2025. The two sums are computed separately and then joined. NULL when the denominator is zero. | `central` through `all_*` views |
| Q3 | Claims with a given southern `office_id` and `claim_date` in a given month, with the holder's `home_region` shown | `central` |
| Q4 | Health claims with `detail->>'days_inpatient' >= 5` and sum of `items[].cost` > 20,000,000, from JSONB | `central` |
| Q5 | Same result from `claim_health` and `claim_health_item` | `central` |

Q3 parameters are chosen by a fixed rule from the lab data: the southern office and month with the
most cross-region claims, ties broken by lowest office ID then earliest month. The chosen values
are printed and recorded in `results/`. They can be overridden for the demo.

Each query is one SQL template. The same file is rendered against plain table names for the
reference and for local Q1, and against `all_<table>` for the coordinator. This removes the risk
of two hand-written versions drifting apart.

---

## 2. Deployment for k ≥ 2 machines

### 2.1 Config file

`deploy.toml` is the single source for hosts, placement and ports. This is the file the brief
requires, and it is also the argument to `build.sh`.

```toml
[project]
size = "lab"            # mini | lab
delay_ms = 30
fdw_fetch_size = 1000

[machines.A]
host          = "192.168.10.234"   # address the control device AND the other machines can reach
ssh           = "local"            # the machine build.sh runs on
dir           = "~/regional-insurance-db"

[machines.B]
host          = "192.168.10.235"
ssh           = "asus@192.168.10.235"   # real user@address (or a bare address), never an ssh alias
identity_file = "~/.ssh/ttu-server"     # optional: private key on the device running build.sh
ssh_port      = 22                      # optional
dir           = "~/regional-insurance-db"

# [placement]  optional override: central / north / south / reference = "<machine>"
# [ports]      optional override: central north south reference entry dash
```

SSH access is described completely by the config, so a fresh clone on any device works without
`~/.ssh/config` aliases. Every SSH call (preflight, tar sync, forwarded make targets) goes through
one helper that adds `-o BatchMode=yes`, a connect timeout and keepalives, plus
`-i <identity_file> -o IdentitiesOnly=yes` and `-p <ssh_port>` when they are set.
`identity_file` is expanded and checked only on the device that actually opens the SSH
connection. A remote machine that receives the synced config therefore does not need that key. It
fails with a clear message only if it has to forward a command over SSH itself. A `ssh` value
without `user@` that is not an address gives a warning, because it is probably an alias.

The number of `[machines.*]` tables is k. Placement is derived from k, in file order:

| k | Machine 1 | Machine 2 | Machine 3 | Machine 4 |
|---|---|---|---|---|
| 2 | central, north, reference, entry UI, dashboard | south | | |
| 3 | central, reference, entry UI, dashboard | north | south | |
| ≥ 4 | central, entry UI, dashboard | north | south | reference |

Rules the resolver enforces:

- k ≥ 2, and the three stations span at least two machines.
- `host` is never loopback, and no two machines share a host.
- The entry UI and dashboard always run on central's machine, as the brief requires.
- A fifth or later machine hosts nothing, because only three stations and one reference exist.
  The resolver prints a warning rather than inventing a role for it.

With k = 2, Q1 still runs when machine B is stopped, because `north` is on A. With k = 3, `north`
is on its own machine, so "stop a station on machine B" in D8 must target `south` if Q1 is to keep
working. The runbook states which station to stop for each k.

### 2.2 `build.sh`

```
./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
```

Runs on any device that can reach every `host` by SSH. That device may be machine A itself or a
separate laptop. Steps:

1. Resolve and print the placement. Fail on config errors before touching any machine.
2. Preflight each machine: SSH reachable, `docker compose` present, configured ports free or owned
   by this project.
3. Sync the checkout to each remote machine with `tar` over SSH, write the config there as
   `deploy.toml`, and record the machine's own name in `.deploy/self`.
4. On each machine run `make up MACHINE=<name>`. Wait for a real `SELECT 1` on every station.
5. On central's machine run `make data load link check`.
6. Start the entry UI and dashboard, then print their URLs and the station map.

`make all` calls `./build.sh $(DEPLOY)`, so the brief's "from a clean machine, no manual steps"
is the same code path as the build script. SSH key access to the other machines is the one
prerequisite, and preflight reports it clearly if missing.

### 2.3 Runtime layout

- Everything runs in Docker Compose. Hosts need only Docker, `make`, `bash`, `ssh` and any
  Python 3 for the config resolver. The generator requires Python ≥ 3.11 and the lab server has
  3.10, so the generator and all project Python run in a `python:3.12` tools container.
- One compose file serves all machines. Per machine, the resolver writes `.deploy/<machine>.env`
  with ports and a project name `ridb-<machine>`, and only the services placed on that machine are
  started.
- Station image: `postgres:18` plus `iproute2` for the delay. Database `insurance` on every
  station. The reference is a fourth, separate PostgreSQL instance.
- **Every database connection uses the machine's LAN address and published port**, including
  central to a station on the same machine. Placement can then change without changing any
  connection code, and no container alias or loopback path can hide a LAN problem.
- The password lives in `.env`, which is not committed. `.env.example` is.

### 2.4 Coordinator objects (`make link`)

On `central`, for each of the two other stations:

- A `postgres_fdw` server with `connect_timeout`, `tcp_user_timeout` and `fetch_size`, plus a user
  mapping.
- A schema named after the station, filled by `IMPORT FOREIGN SCHEMA` limited to the eight
  fragmented tables.
- A `CHECK (home_region = '<station>')` declared on the foreign `policyholder`, so the planner can
  prune fragments that cannot match a region filter.

Then eight views, `all_<table>`, each a `UNION ALL` of the local table and the two foreign tables.
`plan` and `office` are read from central's local copy and are never unioned. `make link` is
idempotent: it drops the foreign servers with `CASCADE` and rebuilds.

### 2.5 The 30 ms delay

`make delay-on` adds a `tc netem` qdisc inside the **central container**, with a filter that
matches only the addresses of machines other than central's own. Consequences:

- Only coordinator-to-remote-station traffic is delayed. The laptop's network, SSH and the
  dashboard are untouched.
- A station on central's machine is not delayed, which gives the same-machine versus other-machine
  contrast that N3 asks for.
- Q1 runs directly on `north` and never crosses the delayed link.
- The delay is one-way on packets leaving central, so each request/response round trip gains about
  30 ms. The bench records a trivial FDW probe per remote server in both modes as evidence.

`make delay-off` deletes the qdisc. `make down` also clears it.

---

## 3. Data pipeline

| Target | What it does |
|---|---|
| `make data` | Runs the instructor's `generate.py` unchanged (seed 846051) in the tools container, output to `data/<size>/`. The file's SHA-256 is checked against the vendored copy. |
| `make load` | Loads the reference from the original CSVs with `COPY ... WITH (FORMAT csv, HEADER true)`. Splits the CSVs by the parent chain into `data/<size>/fragments/<station>/`, then loads each station: schema, station constraints, catalogs, fragments, sequences, `ANALYZE`. |

`schema_central.sql` contains exactly the ten tables of Figure 5.1 with their PKs and FKs. Stations
apply the same file, then `station_constraints.sql` with the region substituted.

`make load` rebuilds from empty every time: it drops and recreates the ten tables (`CASCADE`) on
each target, so a second run cannot append duplicates. It prints fragment counts next to
`summary.json` and fails on any mismatch. Each database is stamped with the load's size and id.
`build.sh` (and so `make all`) skips `make data` and `make load` when all four databases already
carry the same complete load of the requested size, so a rerun keeps rows added since; `--reset`
deletes the volumes and reloads.

---

## 4. Verification (`make check`)

Exits nonzero if any check fails or any station is unreachable.

| Group | Check |
|---|---|
| Completeness and reconstruction | For each of the 8 fragmented tables, `all_<table>` equals the reference table as a multiset of full rows |
| Disjointness | No PK value appears in more than one fragment |
| Placement | Every holder is on the station of its region. Every policy, claim and detail row has its parent on the same station |
| Global PK and FK | PK unique across the system. Every FK resolves when checked through `all_*` and the catalogs |
| Catalog replicas | `plan` and `office` on each station equal the reference |
| JSONB consistency | Exactly the subtype row matching `claim_type` exists. Scalar fields agree. `parts[]` equals `claim_motor_part`. `items[]` equals `claim_health_item` |
| Baseline counts | Rows with generator IDs match `summary.json`, including per-region and cross-region counts |
| Queries | Q1 on north = Q1 on reference. Q1 plan on north has no `Foreign Scan`. Q2–Q5 on central = reference. Q4 IDs = Q5 IDs |

To keep D2 passing after the D7 inserts, the entry application replays each committed write into
the reference database. The comparison is then still exact. The summary-count check is limited to
generator IDs, so it stays meaningful after inserts.

---

## 5. Applications on central's machine

### 5.1 Entry UI (`make entry`)

- Forms: new policyholder, new policy for a holder, new claim for a policy. Selecting a claim type
  shows that type's fields.
- Routing: a holder goes to the station of its `home_region`. A policy or claim goes to the station
  that holds the parent, found by asking each station directly. If the parent is not found and a
  station is unreachable, the write is refused, since the parent may be there.
- A claim, its `detail`, its subtype row and its child rows are written in one transaction on the
  owner station.
- The result message names the station, machine and address, and flags a cross-region claim.
- If the target is unreachable the write fails with an error. It is never redirected.
- If the connection drops during commit, the UI reports an unknown outcome and checks for the key
  after reconnecting. It does not retry blindly.
- "Add N random rows" creates N random claims on random existing policies, about 7% of them
  cross-region. Rows destined for an unreachable station are reported as failed.

### 5.2 Dashboard (`make dash`)

- One poller thread per station and one for the reference, each with its own direct connection,
  a 1 s connect timeout and a statement timeout. A dead station cannot stall the others.
- One tile per station: machine, address, green or red, and the row count of all ten tables.
- Summary table: per table, the sum of fragments against the reference. If a station is down the
  total is shown as incomplete, not as a number.
- Event log: new rows (from count changes), connection lost, connection restored.
- The page refreshes every second.

---

## 6. Measurement (`make bench`)

Sequence: delay off, measure; delay on, measure; delay off. Each query runs 5 times on one open
connection, the first run is discarded, and the median of the other four is reported.

| Output | Content |
|---|---|
| `results/results.csv` | Query, client station, dataset, delay mode, five raw timings, median, row count, parameters |
| `results/explain/` | `EXPLAIN (VERBOSE)` for Q1 on north, and Q1–Q5 on central |
| `results/metrics.json` | N1 fragment counts, N2 stations touched and remote SQL per query, N4 cross-region rate, N5 sizes |

N5 method: on the reference, compare the storage of `(claim_id, detail)` with the five detail
tables, reporting heap plus TOAST and indexes separately, then the size of a GIN index on `detail`.
The comparison uses temporary copies so the schema is not altered.

N3 explanation uses round trips: rows fetched divided by `fdw_fetch_size`, per foreign scan, per
delayed server. `fdw_fetch_size` is a config value so the group can show its effect.

---

## 7. Make targets

| Target | Runs where | Action |
|---|---|---|
| `make up MACHINE=X` | on machine X | Start the services placed on X, wait for SQL readiness |
| `make data`, `load`, `link`, `check`, `bench` | central's machine | Sections 3, 2.4, 4, 6 |
| `make delay-on`, `delay-off` | central's machine | Section 2.5 |
| `make entry`, `make dash` | central's machine | Start the UI containers |
| `make all` | control device | `./build.sh $(DEPLOY)` |
| `make down` | control device | Stop every machine's services. `MACHINE=X` limits it to one |
| `make stop STATION=s`, `make start STATION=s` | anywhere | For D8. Dispatches to the station's machine |

A target invoked on the wrong machine forwards itself over SSH to the right one, using the config.
`DEPLOY=<file>` selects a config other than `deploy.toml`.

---

## 8. Implementation phases

Each phase ends with a gate. Do not start the next phase until the gate passes.

### Phase 0 — Config, build and transport

Build: config resolver, compose file, images, `build.sh` through step 4, `make up/down/stop/start`,
a minimal `make link` with one probe table.

Gate:
- `build.sh` with a k = 2 config and a k = 3 config starts the right stations on the right machines.
- From central, a query through FDW returns a row from a station on another machine.
- Stop that station: the same query on the same open session fails within a few seconds. Start it:
  the query succeeds again without rerunning `make link`.

### Phase 1 — Schema, load, check on `mini`

Build: `schema_central.sql`, station constraints, `make data`, `make load`, full `make link`,
`make check` without the query group.

Gate:
- `mini` loads from empty and passes every check. A second `make load` gives the same state.
- Negative tests are rejected: wrong-region holder, orphan policy, each kind of invalid JSONB,
  a duplicate key across stations.

### Phase 2 — Queries, delay, bench

Build: Q1–Q5 templates, query group in `make check`, `make delay-on/off`, `make bench`.

Gate:
- Q1–Q5 match the reference on `mini` and on `lab`. Q1 on north has no `Foreign Scan`.
- With delay on, the FDW probe to a remote machine slows by about one round trip and Q1 on north
  does not change.
- With a remote station stopped, Q1 on north works and Q2 errors. After restart Q2 works.

### Phase 3 — Entry UI and dashboard

Build: section 5.

Gate:
- D7: a holder and policy on a remote station, one cross-region claim, then 100 random rows. The
  right tile changes within 2 s, Q3 returns the cross-region claim, `make check` passes.
- D8: tile goes red, a write to the stopped station errors and writes nothing elsewhere, then
  everything recovers.
- A forced detail-row error leaves no claim header behind.

### Phase 4 — Defense readiness

- `make all` from clean volumes on the real machines, for the k the group will present.
- Runbook with the exact D1–D8 commands, expected output, and recovery steps, including changing
  a machine's address on the backup hotspot.
- Two timed rehearsals against the 12-minute window.
- README with rebuild steps and the AI-assistance disclosure. Tag `final`.
- Report (10 pages, A4) and slides, written from the measured `results/`.

---

## 9. Decision record

The choices below go beyond what the brief dictates. Each is a likely oral-exam question.

| Decision | Alternative considered | Why this one |
|---|---|---|
| A claim is stored with its policy; `office_id` only records where it was filed | Store the claim at the filing office | Every FK stays on one station and the claim, `jsonb` and detail rows are written in one local transaction. The cost is that an office report (Q3) must read all stations, which the brief expects anyway. Filing-office storage would leave 5–10% of claims pointing at a policy on another station. |
| `plan` and `office` are copied to every station | Keep them only on the coordinator | They are small and static, and copies make the two catalog FKs local. Global queries read one copy and never union the copies. |
| Placement is derived from the k machines listed in `deploy.toml` | A fixed two-machine layout | The same build works for k = 2 and k = 3 without code changes. |
| SSH target, key file and port are config values | Rely on the operator's SSH aliases | A fresh clone on any device works once the config is written. |
| `make all` is `build.sh <config>` | Separate orchestration for the make target | One code path, so what is rehearsed is what is demonstrated. |
| Every database connection uses the LAN address and published port, even on the same machine | Container names or loopback for co-located stations | Placement can change without changing connection code, and a LAN problem cannot hide. |
| The delay is `tc netem` inside the coordinator's container, filtered by remote machine address | Delay on the host interface, or a proxy | Needs no host privileges, cannot affect SSH or the dashboard, and leaves same-machine stations undelayed, which is the contrast N3 asks for. |
| The entry UI replays each committed write into the reference | Rebuild the reference after the demo | The exact full-row comparison in `make check` stays valid after D7 with no manual step. |
| All project Python runs in a container | Python on the host | The generator needs Python ≥ 3.11; hosts only need Docker, make, bash, ssh and any Python 3. |
| Foreign `policyholder` tables carry a declared region `CHECK` | No constraint on foreign tables | The planner can skip fragments that cannot match a region filter, which makes N2 easier to show. |
| "Year 2025" means policy `start_date` and claim `claim_date` in 2025 | Policy active at any time in 2025 | The brief does not define it. One simple rule, applied identically to the reference and the distributed queries, and labelled as our convention. |

---

## 10. Open items

- **Three machines.** k = 3 is tested at config level only. A real run needs a third host.
- **Year convention for Q1/Q2.** Section 1.5 is our choice. Confirm with the instructor if possible.
- **A new control device.** The first SSH connection to each machine must be made once by hand
  to accept its host key. Preflight reports this case.
- **macOS or Windows laptops.** The plan assumes Linux hosts with Docker. Docker Desktop should
  work for the stations, but the netem delay inside its VM needs a test before relying on it.
- **bash 3.2** (the macOS default) is targeted by the host scripts but has not been run.
- **Firewall and Wi-Fi client isolation** on the defense network, and the hotspot fallback.
