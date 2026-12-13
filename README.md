# Regional Insurance Database

A distributed PostgreSQL 18 database for an insurer with three regional offices.
CS5104 Advanced Database Systems, final group project, Topic 5 (Bảo hiểm ba văn phòng vùng).

Tiếng Việt: [README.vi.md](README.vi.md)

The system takes the instructor's centralized insurance schema and splits it over three
PostgreSQL stations, `north`, `central` and `south`, on k ≥ 2 machines of a LAN. Each station
keeps only its own region's data. `central` is also the coordinator: it answers global queries
through `postgres_fdw`. A fourth, unfragmented PostgreSQL instance (the *reference*) holds the
same data in one place and is used only to verify results. One config file, `deploy.toml`,
describes the machines; one script, `build.sh`, builds the whole system from it. An entry UI and
a live dashboard run next to the coordinator. The design and its reasoning are in
[docs/DESIGN_AND_PLAN.md](docs/DESIGN_AND_PLAN.md)
([Tiếng Việt](docs/DESIGN_AND_PLAN.vi.md)).

## Status

| Phase (plan section 8) | Scope | State |
|---|---|---|
| 0 | Config resolver, Docker images, `build.sh` (start-up part), `make up/down/stop/start`, SSH transport, FDW probe | **Done.** Verified on two real machines (k = 2) by an independent QC run |
| 1 | Schema, `make data`, `make load`, `make link`, `make check` | Done, verified at k = 2. Sections below still label it "planned" until the final README update |
| 2 | Queries Q1–Q5, `make delay-on/off`, `make bench` | Done, verified at k = 2. Sections below still label it "planned" until the final README update |
| 3 | Entry UI (`make entry`), dashboard (`make dash`) | Done, verified at k = 2. Sections below still label it "planned" until the final README update |
| 4 | Clean-machine rebuild, runbook, report, tag `final` | Planned |

In this README, **available** means the command exists in the committed code and was run on the
two-machine test setup. **Planned** means the design is fixed in the plan but the code is not
committed yet. A real three-machine run (k = 3) has not been done; only its config resolution is
tested.

| Available now | Planned |
|---|---|
| `./build.sh` steps 1–4: resolve config, preflight, sync, start stations, transport check | `build.sh` steps 5–6: data, load, link, check, entry UI, dashboard |
| `make all up down reset stop start ps ping probe describe sync help` | `make data load link check bench delay-on delay-off entry dash` |
| `scripts/ridb.sh` helper commands, `scripts/outage_test.sh` | A command to run one query and print it (name not fixed yet) |
| Config validation tests: `bash tests/config/run.sh` | `results/` output of `make bench` |

---

## Contents

1. [Architecture at a glance](#1-architecture-at-a-glance)
2. [Prerequisites](#2-prerequisites)
3. [Quick start](#3-quick-start)
4. [Config reference (`deploy.toml`)](#4-config-reference-deploytoml)
5. [Command reference](#5-command-reference)
6. [Data](#6-data)
7. [Queries Q1–Q5](#7-queries-q1q5)
8. [Verification, measurement, entry UI and dashboard](#8-verification-measurement-entry-ui-and-dashboard)
9. [Demo map D1–D8](#9-demo-map-d1d8)
10. [Repository layout](#10-repository-layout)
11. [Troubleshooting](#11-troubleshooting)
12. [Limits and unverified items](#12-limits-and-unverified-items)
13. [AI assistance](#13-ai-assistance)
14. [Team and task assignment](#14-team-and-task-assignment)

---

## 1. Architecture at a glance

| Component | What it is | Where it runs |
|---|---|---|
| `north`, `central`, `south` | One PostgreSQL 18 instance per region, database `insurance` | Placed by `deploy.toml` (see 4.3) |
| Coordinator | The `central` station. It has `postgres_fdw` links to the two other stations and one view `all_<table>` per fragmented table (planned, phase 1) | With `central` |
| Reference | A fourth PostgreSQL instance with all data, unfragmented. Used by `make check` and `make bench`, by the dashboard summary, and as the replay target of the entry UI, which copies every committed write into it (all planned) | Machine 1 for k ≤ 3, machine 4 for k ≥ 4 |
| Entry UI | Web form that writes new rows directly to the right station (planned, phase 3) | Always on central's machine |
| Dashboard | Web page with one tile per station, read directly from each station (planned, phase 3) | Always on central's machine |
| Tools container | `python:3.12` image that runs all project Python (generator, loader, checks, UIs) | Built and used on central's machine |

Every database connection goes to a machine's **LAN address and published port**, also between
two services on the same machine. Placement can change without code changes, and a LAN problem
cannot hide behind a container alias.

### k = 2 (the tested setup)

```mermaid
flowchart LR
  subgraph MA["Machine A · 192.168.1.10"]
    C[("central :5433<br/>coordinator")]
    N[("north :5434")]
    R[("reference :5436")]
    E["entry UI :8001"]
    D["dashboard :8002"]
  end
  subgraph MB["Machine B · 192.168.1.11"]
    S[("south :5435")]
  end
  C -- "postgres_fdw, same machine, never delayed" --> N
  C -- "postgres_fdw over the LAN, 30 ms when delay is on" --> S
  E -- "direct writes" --> C
  E --> N
  E --> S
  D -. "direct reads" .-> C
  D -.-> N
  D -.-> S
  D -.-> R
  E -. "replay" .-> R
```

### k = 3 (config resolution tested, no real run yet)

```mermaid
flowchart LR
  subgraph MA["Machine A · 192.168.1.10"]
    C[("central :5433<br/>coordinator")]
    R[("reference :5436")]
    E["entry UI :8001"]
    D["dashboard :8002"]
  end
  subgraph MB["Machine B · 192.168.1.11"]
    N[("north :5434")]
  end
  subgraph MC["Machine C · 192.168.1.12"]
    S[("south :5435")]
  end
  C -- "postgres_fdw over the LAN" --> N
  C -- "postgres_fdw over the LAN" --> S
  E --> C
  E --> N
  E --> S
  D -.-> C
  D -.-> N
  D -.-> S
  D -.-> R
  E -. "replay" .-> R
```

With k = 3, `north` has its own machine, so Q1 no longer runs on central's machine. For demo D8
(stop a station on another machine, Q1 must keep working) stop `south` in both layouts.

### Fragmentation

| Table | How it is split | Where it lives | Enforced by |
|---|---|---|---|
| `policyholder` | Primary horizontal, `home_region = '<station>'` | The station of the holder's region | `CHECK (home_region IS NOT NULL AND home_region = '<station>')` on each station |
| `policy` | Derived horizontal, follows `policyholder` via `holder_id` | With its holder | Local FK, `CHECK (holder_id IS NOT NULL)` |
| `claim` | Derived horizontal, follows `policy` via `policy_id` | With its policy, not at the filing office | Local FK, `CHECK (policy_id IS NOT NULL)`, a JSONB `CHECK` on `detail` per `claim_type` |
| `claim_motor`, `claim_health`, `claim_property` | Derived horizontal, follow `claim` | With their claim | Local FK from the schema |
| `claim_motor_part`, `claim_health_item` | Derived horizontal, follow their subtype table | With their parent row | Local FK from the schema |
| `plan`, `office` | Replicated | Full copy on every station | Loaded from the same CSV; `make check` compares every copy with the reference |

Consequences:

- No foreign key crosses stations. Every FK is a real FK on each station.
- A claim filed at an office in another region (about 7% of claims in the generated data) is
  stored with its policy. `claim.office_id` records the filing office. Such a row is what forces
  Q3 to read every station.
- New keys: one sequence per table per station, `INCREMENT 3`, offset 0 for north, 1 for
  central, 2 for south, starting above the generated maximum. No two stations can issue the same
  `holder_id`, `policy_id` or `claim_id`.
- `claim.detail` (`jsonb`) and the relational detail rows hold the same information. A `CHECK`
  validates the JSON shape. Agreement between the two forms spans tables, so it is checked by
  `make check`, and the entry UI writes both in one transaction.

All of this is phase 1 work and is described from the plan. Reasons and alternatives:
[docs/DESIGN_AND_PLAN.md](docs/DESIGN_AND_PLAN.md), sections 1 and 9.

---

## 2. Prerequisites

### On every machine that hosts a station

| Need | Why | Checked by preflight |
|---|---|---|
| Linux with Docker Engine, and the user can run `docker` without `sudo` | All services run in containers | `docker` command only |
| Docker Compose v2 plugin (`docker compose`, not `docker-compose`) | One compose file serves every machine | Yes |
| `make`, `bash`, `tar` | Make targets, scripts, sync | `make` and `tar` yes |
| `python3` ≥ 3.8 (standard library only) | Config resolver `ridb/config.py` | Yes |
| The configured ports free, or already published by this project's containers | Stations publish their ports on the LAN | Yes |
| Internet access on the first build | Pulls `postgres:18`, `python:3.12-slim`, Debian `iproute2`, and `psycopg` and `flask` from PyPI | No |

Tested versions: Python 3.10, Docker 29, Compose v5 (machine A); Python 3.8.10, Docker 28,
Compose v2.35 (machine B). Docker and Compose versions older than these are untested.

### On the control device (where you run `build.sh`)

The control device can be machine 1 itself (tested) or another computer on the LAN (code path
exists, not run).

| Need | Why |
|---|---|
| `bash`, `python3` ≥ 3.8, `make`, `tar` | Runs `build.sh` and the resolver, creates the sync archive |
| OpenSSH client and key login to every other machine | Preflight, sync, forwarded commands. Every call uses `BatchMode=yes`, so a password prompt is never shown; a missing key fails with a message |
| A clone of this repository | `build.sh` copies it to the other machines |

**One-time SSH step.** A device that has never connected to a machine does not have its host key,
and batch-mode SSH then fails. Log in once by hand to accept the key, for example
`ssh -i ~/.ssh/id_ed25519 user@192.168.1.11 true`. Preflight recognises "Host key verification
failed" and tells you to do this. If key login is not set up yet, copy your public key first
(`ssh-copy-id -i ~/.ssh/id_ed25519.pub user@192.168.1.11`).

### Network

| From | To | Port (default) | Used for |
|---|---|---|---|
| Control device | Each other machine | `ssh_port` (22) | Preflight, sync, forwarded `make` targets |
| Central's machine (host and its containers) | Every station and the reference | 5433–5436, from `[ports]` | `postgres_fdw`, ping, probe; later load, check, entry UI, dashboard |
| Each machine | Its own LAN address | Its own station ports | Readiness check (`SELECT 1` from the host network) |
| A browser on the LAN | Central's machine | 8001, 8002 | Entry UI and dashboard (planned) |

Machine A in the test setup runs `ufw` with an INPUT policy of DROP, and the published station
ports were still reachable from machine B. Wi-Fi networks with client isolation block
machine-to-machine traffic and will not work.

---

## 3. Quick start

```sh
# 1. On the control device (here: machine A)
git clone <repository-url> regional-insurance-db
cd regional-insurance-db

# 2. Describe your machines. Start from an example and edit host, ssh, identity_file.
cp config/deploy.k2.example.toml deploy.toml     # or config/deploy.k3.example.toml
$EDITOR deploy.toml
make describe                                    # resolve and print the placement; no side effects

# 3. Database password (optional: build.sh copies .env.example to .env if .env is missing)
cp .env.example .env
$EDITOR .env                                     # set PGPASSWORD before the first build

# 4. Build
./build.sh deploy.toml                           # same as: make all
```

`deploy.toml` in the repository is the group's own test config. Replace it with yours.

`build.sh` prints six steps. Abridged output of a k = 2 run at phase 0 (addresses replaced with
placeholders; the real run took 12–14 s with images already built):

```
=== [0s] 1/6 resolve /home/user/regional-insurance-db/deploy.toml
k = 2 machines, dataset = lab
  machine A    192.168.1.10     north:5434  central:5433  reference:5436  entry:8001  dash:8002
  machine B    192.168.1.11     south:5435
ssh access:
  machine A    local  (dir ~/regional-insurance-db)
  machine B    user@192.168.1.11 key ~/.ssh/id_ed25519  (dir ~/regional-insurance-db)
dataset size: lab
control device: machine A

=== [1s] 2/6 preflight
preflight A: ok    port 5434 free
...
=== [2s] 3/6 sync
ridb: sync -> machine B (user@192.168.1.11:~/regional-insurance-db)

=== [3s] 4/6 start stations
ridb: north ready: SELECT 1 on 192.168.1.10:5434 (1s)
ridb: central ready: SELECT 1 on 192.168.1.10:5433 (0s)
ridb: reference ready: SELECT 1 on 192.168.1.10:5436 (0s)
ridb: machine B is remote: forwarding 'make up MACHINE=B' over SSH
ridb: south ready: SELECT 1 on 192.168.1.11:5435 (1s)
station    machine address               from-host  from-central   from-tools
central    A       192.168.1.10:5433     OK(1)      self(n/a)      OK(1)
north      A       192.168.1.10:5434     OK(1)      OK(1)          OK(1)
south      B       192.168.1.11:5435     OK(1)      OK(1)          OK(1)
reference  A       192.168.1.10:5436     OK(1)      OK(1)          OK(1)
...
=== [..s] 5/6 data, load, link, check
--- make data: not implemented yet, skipped
...
skipped (not implemented yet): data load link check entry dash
```

What you should then see:

- `make ps` lists `ridb-a-central-1`, `ridb-a-north-1`, `ridb-a-reference-1` on A and
  `ridb-b-south-1` on B, all `Up (healthy)` on image `ridb-station:18`.
- `make ping` prints the table above with every cell `OK(1)`. `self(n/a)` for central is
  expected: a container cannot reach its own published port (see Troubleshooting).
- `make probe` returns one row from `north` (machine A) and one from `south` (machine B), read on
  central through `postgres_fdw`.

As later phases land, steps 5 and 6 run instead of being skipped, the skipped line disappears, and
`build.sh` prints the entry UI and dashboard URLs, `http://<central host>:8001/` and
`http://<central host>:8002/`.

**Reruns and data.**

| Action | Effect on data | State |
|---|---|---|
| `./build.sh deploy.toml` or `make all` again | Keeps the station volumes and their data | Available (phase 0) |
| The same, once data and load exist | Keeps the data: if the system already holds a complete load of the requested size, `make data` and `make load` are skipped; `make link` and `make check` still run and the UIs are started | Planned (phase 4) |
| `./build.sh deploy.toml --reset` | Deletes every station's data volume, then starts fresh (and, once load exists, reloads) | Available; reload planned |
| `make load` run by hand | Always reloads all four databases from empty | Planned (phase 1) |

---

## 4. Config reference (`deploy.toml`)

The resolver is `ridb/config.py` (Python ≥ 3.8, standard library only; it uses `tomllib` on
Python ≥ 3.11 and a small built-in TOML subset parser otherwise). Any error stops `build.sh` at
step 1, before a machine is touched, with exit code 2 and a one-line `config error: …` message.
Unknown sections and unknown keys are rejected, so a typo fails instead of being ignored.

### 4.1 `[project]` (optional)

| Key | Type | Default | Meaning and rules |
|---|---|---|---|
| `name` | string | `"ridb"` | Prefix of the Docker Compose project, `<name>-<machine in lower case>`. Containers are then named like `ridb-a-central-1` and volumes like `ridb-a_central-data`. Lower-case letters, digits, `-`, `_`; starts with a letter |
| `size` | string | `"lab"` | Dataset: `"mini"` or `"lab"`. `build.sh --size` overrides it for one run |
| `delay_ms` | integer | `30` | Delay added by `make delay-on` (planned). 0–10000 |
| `fdw_fetch_size` | integer | `1000` | `postgres_fdw` `fetch_size`: rows per round trip. Used by `make probe` now and `make link` later. 1–1000000 |

### 4.2 `[machines.<name>]` (at least two)

The number of `[machines.*]` tables is k. **Their order in the file matters**: it drives
placement. Machine names use letters, digits, `-`, `_`, and two names may not differ only in
case.

| Key | Type | Default | Meaning and rules |
|---|---|---|---|
| `host` | string | required | LAN address that the control device and the other machines use to reach this machine. Never loopback: `127.x`, `::1`, `0.0.0.0`, `localhost` and hostnames that resolve to loopback are rejected. No two machines may share a host, also not through two names that resolve to the same address |
| `ssh` | string | `""` | How the control device logs in. `"local"`: this is the machine `build.sh` runs on (at most one machine). `"user@address"`: the normal case. A bare address: SSH with ssh's default user name. `""`: local if `host` is one of this device's addresses, otherwise SSH to `host`. Whitespace, shell characters, a leading `-` and an empty user or host are rejected. A target that is neither an IP address nor a dotted name gives a **warning**, because it is probably an `~/.ssh/config` alias, which will not work on another device |
| `identity_file` | string | none | Private key **on the control device**, `~` allowed. Adds `-i <file> -o IdentitiesOnly=yes`. Its existence is checked only when SSH to this machine is actually used, so the synced copy of the config still loads on a machine that does not have the key. Ignored, with a warning, when `ssh = "local"`. Without it, ssh uses your default keys and agent |
| `ssh_port` | integer | ssh default (22) | 1–65535. Adds `-p <port>` |
| `dir` | string | `"~/regional-insurance-db"` | Checkout path on that machine; `build.sh` creates it. No spaces or shell characters |

Every SSH call goes through one helper (`ssh_to` in `scripts/ridb.sh`) with
`-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=10 -o ServerAliveCountMax=3` plus the
key and port above. Nothing depends on `~/.ssh/config`. Setting `RIDB_SSH_NO_CONFIG=1` adds
`-F /dev/null` to prove it.

**What `ssh = "local"` means.** It marks the machine you run `build.sh` on: commands for it run
directly, without SSH. On a remote machine that reads the synced config, `"local"` falls back to
the bare `host` address. So `make stop STATION=north` typed on machine B (north is on A) tries to
SSH to A with B's own keys, and normally fails with a clear message. Run station commands from the
control device or on the station's own machine.

### 4.3 Placement

Placement is derived from k, in file order, unless `[placement]` overrides it:

| k | Machine 1 | Machine 2 | Machine 3 | Machine 4 |
|---|---|---|---|---|
| 2 | `central`, `north`, `reference`, entry UI, dashboard | `south` | | |
| 3 | `central`, `reference`, entry UI, dashboard | `north` | `south` | |
| ≥ 4 | `central`, entry UI, dashboard | `north` | `south` | `reference` |

A fifth or later machine hosts nothing; `make describe` warns `machine E hosts nothing`.

`[placement]` (optional) has the keys `central`, `north`, `south`, `reference`, each set to a
machine name. Rules: the three stations must span at least two machines; the entry UI and the
dashboard always run on central's machine.

### 4.4 `[ports]` (optional)

Host ports that each service publishes on its machine. Inside the containers PostgreSQL listens
on 5432.

| Key | Default |
|---|---|
| `central` | 5433 |
| `north` | 5434 |
| `south` | 5435 |
| `reference` | 5436 |
| `entry` | 8001 |
| `dash` | 8002 |

Integers 1024–65535. Two services on the same machine may not share a port (the entry UI and
dashboard count as being on central's machine). The same port on different machines is fine. If
a port is taken by another program, preflight says so; change it here.

### 4.5 Example: k = 2

```toml
[project]
size = "lab"            # mini | lab
delay_ms = 30
fdw_fetch_size = 1000

[machines.A]            # central, north, reference, entry UI, dashboard
host = "192.168.1.10"
ssh  = "local"          # build.sh runs here
dir  = "~/regional-insurance-db"

[machines.B]            # south
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"
ssh_port      = 22
dir           = "~/regional-insurance-db"
```

### 4.6 Example: k = 3

```toml
[project]
size = "lab"

[machines.A]            # central, reference, entry UI, dashboard
host = "192.168.1.10"
ssh  = "local"

[machines.B]            # north
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"

[machines.C]            # south
host          = "192.168.1.12"
ssh           = "user@192.168.1.12"
identity_file = "~/.ssh/id_ed25519"
```

Optional sections, for either layout:

```toml
[placement]
reference = "B"         # move the reference to machine B

[ports]
central = 15433         # if 5433 is taken on machine A
```

### 4.7 Other files and variables

| Name | Meaning |
|---|---|
| `.env` | `PGPASSWORD=…`, the same password for every station. Not committed; `build.sh` creates it from `.env.example` if missing and syncs it to the other machines. PostgreSQL applies the password only when a data volume is first created, so change it before the first build or rebuild with `--reset` |
| `DEPLOY=<file>` | Config used by every make target (default `deploy.toml`) |
| `PGPASSWORD` | Overrides `.env` for `scripts/ridb.sh`, `ridb/config.py` and the tools container. It is also the password written into the Compose environment, so new containers get it. `scripts/outage_test.sh` reads `.env` only |
| `.deploy/` | Generated per machine: `<machine>.env` for Compose and `self` (this checkout's machine name, written by sync). Not committed |

---

## 5. Command reference

"Runs on" says where the work happens. A target typed on the wrong machine forwards itself over
SSH to the right one, using the config.

### 5.1 `build.sh`

```
./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
```

| Argument | Effect |
|---|---|
| `<config.toml>` | Required. Copied to every other machine as `deploy.toml` |
| `--size mini\|lab` | Dataset for this run; overrides `project.size` (used once `make data`/`load` exist) |
| `--skip-sync` | Skip step 3; the other machines keep their current copy |
| `--reset` | Delete every station's containers and data volumes before starting, so the data is reloaded once `make load` exists. Asks nothing |

| Step | What it does | State |
|---|---|---|
| 1/6 resolve | Validate the config, print placement and SSH access. Exit 2 on any error | Available |
| 2/6 preflight | Per machine: SSH in batch mode, `docker`, `docker compose`, `make`, `python3` ≥ 3.8, `tar`, ports free or owned by `ridb-*` containers | Available |
| 3/6 sync | `tar` over SSH to every machine that is not this device; writes the config as `deploy.toml` and the machine name as `.deploy/self` | Available |
| 4/6 start | `make up MACHINE=<m>` on each machine, waiting for a real `SELECT 1` on each station's LAN address (up to 120 s), then `make ping` and `make probe` | Available |
| 5/6 data, load, link, check | Runs each target on central's machine if implemented, else prints `not implemented yet, skipped`. On a rerun, data and load will be skipped when a complete load of the same size exists | Targets planned; skip planned (phase 4) |
| 6/6 entry UI and dashboard | Same, for `entry` and `dash`, then prints the URLs | Targets planned |

Exit code 0 on success, 2 on bad arguments or a config error, non-zero on a preflight or start-up failure.

### 5.2 Make targets

Use `DEPLOY=<file>` with any target to pick another config. `make help` prints the list.

| Target | What it does | Runs on | Changes data | State |
|---|---|---|---|---|
| `make all` | `./build.sh $(DEPLOY)` | Control device | Keeps data. Skipping data/load when a complete load of the same size exists is planned (phase 4) | Available |
| `make up [MACHINE=X]` | Build the images (cached after the first time), start the services placed on X, wait for `SELECT 1`. Without `MACHINE`: this device's machine | Machine X | No | Available |
| `make down [MACHINE=X]` | Stop and remove containers, keep volumes. Without `MACHINE`: every machine | Each machine | No | Available |
| `make reset [MACHINE=X]` | Like `down`, and **delete the data volumes** | Each machine | **Yes, deletes all data** | Available |
| `make stop STATION=s` | Stop one station (`central`, `north`, `south`, `reference`); for D8 | The station's machine | No | Available |
| `make start STATION=s` | Start it again without recreating it, wait for `SELECT 1` | The station's machine | No | Available |
| `make ps [MACHINE=X]` | `docker compose ps` per machine | Each machine | No | Available |
| `make ping` | `SELECT 1` to every station's LAN address from central's host, from inside central, and from the tools container. Non-zero exit on any failure | Central's machine | No | Available |
| `make probe` | Minimal FDW link: table `ridb_probe.whoami` on north and south, servers `probe_north`/`probe_south` on central, then one row from each through FDW | Central's machine | Recreates only the `ridb_probe` diagnostic objects and `probe_*` servers | Available |
| `make describe` | Resolve and print placement and SSH access | Here | No | Available |
| `make sync MACHINE=X` | Copy this checkout and the config to X | Control device | Overwrites code and `deploy.toml` on X; keeps X's `data/` and `results/` | Available |
| `make help` | Print the target list | Here | No | Available |
| `make data` | Run the instructor's generator, unchanged, in the tools container; output in `data/<size>/` | Central's machine | Writes CSV files | Planned (phase 1) |
| `make load` | Load the reference, split the CSVs into fragments, load each station from empty | Central's machine | **Yes, always rebuilds every database from empty** | Planned (phase 1) |
| `make link` | Build the FDW servers, foreign tables and `all_<table>` views on central. Idempotent | Central's machine | Recreates coordinator objects | Planned (phase 1) |
| `make check` | Verify fragmentation, keys, replicas, JSONB, counts and queries. Exit non-zero on any failure | Central's machine | No | Planned (phases 1–2) |
| `make delay-on` / `make delay-off` | Add or remove the `tc netem` delay inside the central container | Central's machine | No | Planned (phase 2) |
| `make bench` | Measure Q1–Q3 with and without delay, write `results/` | Central's machine | Writes `results/` | Planned (phase 2) |
| `make entry` / `make dash` | Start the entry UI / dashboard containers | Central's machine | Entry UI writes rows | Planned (phase 3) |

`make implemented T=<target>` is used internally by `build.sh`: exit 0 if the target is
implemented.

### 5.3 Lower-level helpers (available)

| Command | Purpose |
|---|---|
| `scripts/ridb.sh help` | List every helper command |
| `scripts/ridb.sh sql <station> [psql args]` | `psql` to a station's LAN address, e.g. `scripts/ridb.sh sql central -c "SELECT 1"` |
| `scripts/ridb.sh tools <cmd…>` | Run a command in the Python 3.12 tools container on this machine |
| `scripts/ridb.sh on <machine> <cmd…>`, `on-central <cmd…>` | Run a command in a machine's checkout, here or over SSH |
| `scripts/ridb.sh preflight <machine>` | Run only the preflight checks |
| `scripts/outage_test.sh [north\|south]` | On central's machine, after `make probe`: keep one session open, query through FDW, stop the station, query again (must fail), start it, query again (must succeed without relinking) |
| `bash tests/config/run.sh [python]` | Resolve every config in `tests/config/` and print each one's exit code and message. Expect `exit=2` for every `bad_*` and `exit=0` for every `ok_*`. The script itself always exits 0, so read its output |

---

## 6. Data

- **Generator.** `datagen/de05_insurance/generate.py`, the instructor's file, committed
  unchanged. SHA-256 `88e5aa32fba2d9a0a09d0b8f059d59ff9d8962fc56ef04e222c9675363c1fd77`. It must
  never be edited. Seed **846051** is fixed inside it, so every machine produces the same data.
- It needs Python ≥ 3.11, so the project runs it in the `python:3.12` tools container (planned
  `make data`). By hand: `python3 generate.py --size mini` inside `datagen/de05_insurance/`
  writes to `output/mini/` there (see [datagen/README.md](datagen/README.md)).
- **Output.** One CSV per table with a header row, and `summary.json` with row counts per table,
  per region, cross-region and per claim type.

| Size | `plan` | `office` | `policyholder` | `policy` | `claim` | Use |
|---|---:|---:|---:|---:|---:|---|
| `mini` | 6 | 6 | 12 | 24 | 36 | Inspection, fast tests |
| `lab` | 25 | 30 | 20,000 | 40,000 | 60,000 | Measurement and demo |

Generator parameters: holders by region north 40%, central 17%, south 43%; claim types motor
45%, health 35%, property 20%; 7% of claims filed at an office in another region; claim dates
from 2025-01-01 to 2026-06-30; policy start dates from 2024-01-01 to 2026-03-31 (so Q1 and Q2
must filter out policies that start in 2024 or 2026).

**Loading and splitting (planned, phase 1; plan section 3).** `make load` loads the reference
from the original CSVs with `COPY … WITH (FORMAT csv, HEADER true)`. It then splits the CSVs by
the parent chain (holder → policy → claim → detail rows) into
`data/<size>/fragments/<station>/` and loads each station: schema, station constraints,
catalogs, fragments, sequences, `ANALYZE`. Every run starts from empty, so a second run gives the
same state. It prints fragment counts next to `summary.json` and fails on any mismatch, an
unknown region or a missing parent.

---

## 7. Queries Q1–Q5

Planned, phase 2 (plan section 1.5). The brief does not define "year 2025" for a policy or a
claim. **Group convention:** a policy belongs to 2025 if its `start_date` is in
[2025-01-01, 2026-01-01); a claim if its `claim_date` is. The same definition is used for the
reference and the distributed queries.

| Query | Definition | Runs on |
|---|---|---|
| Q1 | Sum of `premium` per plan for `north` holders, policies starting in 2025 | `north` directly, with no `Foreign Scan`. A coordinator version exists only for comparison |
| Q2 | Per holder region: approved claim `amount` in 2025 divided by `premium` of policies starting in 2025. The two sums are computed separately, then joined. NULL when the premium sum is zero | `central`, through the `all_*` views (touches all three stations) |
| Q3 | Claims filed at one southern office in one month, with the holder's `home_region` | `central` (touches all three stations, because cross-region claims are stored with their policy) |
| Q4 | Health claims with `detail->>'days_inpatient' >= 5` and a sum of `items[].cost` above 20,000,000 VND, from `jsonb` | `central` |
| Q5 | The same result from `claim_health` and `claim_health_item` | `central` |

Q3 parameters follow a fixed rule on the `lab` data: the southern office and month with the most
cross-region claims, ties broken by lowest `office_id`, then earliest month. They are printed,
saved in `results/`, and can be overridden for the demo (`Q3_OFFICE`, `Q3_MONTH`).

Each query is one SQL template, rendered against plain table names (reference, Q1 on north) and
against `all_<table>` (coordinator), so the two versions cannot drift apart.

---

## 8. Verification, measurement, entry UI and dashboard

All planned. Details in the plan sections named in each heading.

### 8.1 `make check` (phases 1–2, plan section 4)

Exits non-zero if any check fails or any station is unreachable.

| Group | What it proves |
|---|---|
| Completeness and reconstruction | For each of the 8 fragmented tables, `all_<table>` equals the reference table as a multiset of full rows |
| Disjointness | No primary key value is in more than one fragment |
| Placement | Every holder is on its region's station; every policy, claim and detail row has its parent on the same station |
| Global keys | Primary keys are unique system-wide; every foreign key resolves through `all_*` and the catalogs |
| Catalog replicas | `plan` and `office` on each station equal the reference |
| JSONB consistency | Exactly the subtype row that matches `claim_type` exists; scalar fields agree; `parts[]` equals `claim_motor_part`; `items[]` equals `claim_health_item` |
| Baseline counts | Rows with generator IDs match `summary.json`, per table, per region and cross-region |
| Queries | Q1 on north equals Q1 on the reference, with no `Foreign Scan` in its plan; Q2–Q5 on central equal the reference; Q4 and Q5 return the same claim IDs |

The entry UI replays each committed write into the reference, so `make check` stays exact after
new rows are added.

### 8.2 `make bench` (phase 2, plan section 6)

- Order: delay off, measure; delay on, measure; delay off.
- Each query runs 5 times on one open connection. The first run is discarded; the median of the
  other four is reported.
- Output:

| File | Content |
|---|---|
| `results/results.csv` | Query, client station, dataset, delay mode, five raw timings, median, row count, parameters |
| `results/explain/` | `EXPLAIN (VERBOSE)` of Q1 on north and Q1–Q5 on central |
| `results/metrics.json` | N1 fragment counts, N2 stations touched and remote SQL per query, N4 cross-region rate, N5 `jsonb` versus relational sizes, with and without a GIN index |

### 8.3 The 30 ms delay (phase 2, plan section 2.5)

- `make delay-on` adds a `tc netem` qdisc of `delay_ms` (default 30) **inside the central
  container**, with a filter that matches only the addresses of other machines. The station image
  includes `iproute2`, and the containers have `NET_ADMIN` for this.
- Delayed: traffic from the coordinator to stations on other machines. Not delayed: stations on
  central's own machine, SSH, the dashboard, and Q1, which runs on `north` directly.
- The delay applies to packets leaving central, so each request/response round trip gains about
  30 ms. The bench records an FDW probe per remote server in both modes as evidence.
- `make delay-off` removes the qdisc. `make down` also clears it, because the container is removed.

### 8.4 Entry UI (phase 3, plan section 5.1)

- Forms for a new policyholder, policy and claim; choosing a claim type shows that type's fields.
- A holder goes to the station of its `home_region`; a policy or claim goes to the station that
  holds its parent, found by asking each station directly.
- A claim, its `detail`, its subtype row and its child rows are written in one transaction on the
  owner station. The result names the station, machine and address, and flags a cross-region
  claim.
- An unreachable target gives an error. A write is never redirected to another station. If a
  station that might hold the parent is down, the write is refused.
- "Add N random rows" creates claims on random existing policies, about 7% cross-region; rows
  for an unreachable station are reported as failed.

### 8.5 Dashboard (phase 3, plan section 5.2)

- One tile per station: machine, address, green or red, row count of all ten tables. Each tile is
  read by its own poller with a direct connection (not through `postgres_fdw`), a 1 s connect
  timeout and a statement timeout, so a dead station cannot stall the others.
- Summary: per table, the sum of the fragments against the reference; shown as incomplete, not as
  a number, while a station is down.
- Event log: new rows, connection lost, connection restored. The page refreshes every second.

---

## 9. Demo map D1–D8

Commands for k = 2. The full runbook with expected output is planned (phase 4).

| Demo | Command | Runnable today |
|---|---|---|
| D1 Build on ≥ 2 machines | `make all` (or `./build.sh deploy.toml --reset` for a clean start), then `make ps` and the dashboard | Partly: the four PostgreSQL instances start on two machines and `make ping`/`make probe` pass. Loading, counts and tiles are planned |
| D2 Fragmentation and keys | `make check` | No (phase 1) |
| D3 Q1, Q2 against the reference, Q1 without `Foreign Scan` | Query command and `make check` | No (phase 2) |
| D4 Q3 and the stations it touches | Query command with `EXPLAIN (VERBOSE)` | No (phase 2) |
| D5 Q4 equals Q5 | Query command, `make check` | No (phase 2) |
| D6 Delay | `make delay-on`, rerun Q1–Q3, `make delay-off`; `make bench` for the numbers | No (phase 2) |
| D7 Inserts | Entry UI at `http://<central host>:8001/`, dashboard at `:8002/` | No (phase 3) |
| D8 Station outage | `make stop STATION=south`, observe, `make start STATION=south` | Partly: stop and start work from the control device, and `scripts/outage_test.sh south` shows a FDW query failing in about 5 s and recovering on the same session. Tiles, entry errors and Q1/Q2 behaviour are planned |

For k = 3, D8 also stops `south` (machine C), so that Q1 on `north` keeps working.

---

## 10. Repository layout

Committed files, plus this README pair.

| Path | Contents |
|---|---|
| `README.md`, `README.vi.md` | This file, in English and Vietnamese |
| `docs/DESIGN_AND_PLAN.md`, `docs/DESIGN_AND_PLAN.vi.md` | Design and implementation plan (authoritative) |
| `build.sh` | One-command build from a config (section 5.1) |
| `Makefile` | Make targets (section 5.2) |
| `deploy.toml` | The group's test config (k = 2). Replace it with yours |
| `config/deploy.k2.example.toml` | Example config, two machines |
| `config/deploy.k3.example.toml` | Example config, three machines |
| `.env.example` | Template for `.env` (database password) |
| `.gitignore` | Ignores `.env`, `.deploy/`, `data/`, generator output, caches |
| `docker-compose.yml` | One compose file for all machines; one bridge network per service |
| `docker/station.Dockerfile` | `ridb-station:18`: `postgres:18` plus `iproute2` |
| `docker/tools.Dockerfile` | `ridb-tools:1`: `python:3.12-slim` plus `psycopg` 3.2 and `flask` 3.1 |
| `ridb/config.py` | Config resolver and validator (host and container) |
| `ridb/ping.py` | `SELECT 1` to every station from the tools container |
| `ridb/__init__.py` | Package marker |
| `scripts/ridb.sh` | Host-side dispatcher: local or SSH, compose, readiness, ping, probe, sync, preflight |
| `scripts/preflight.sh` | Per-machine checks; runs locally or through SSH without a checkout |
| `scripts/outage_test.sh` | Stop/start test on one open FDW session |
| `datagen/README.md` | Instructor's notes on the generators (Vietnamese) |
| `datagen/de05_insurance/generate.py` | Instructor's generator for Topic 5. Never modified |
| `tests/config/*.toml` | Resolver test configs: `bad_*` (must be rejected), `ok_*` (must resolve) |
| `tests/config/run.sh` | Runs the resolver on every test config |

Planned, created by later phases: schema SQL files (`schema_central.sql`,
`station_constraints.sql`), Python modules for load, check, queries, bench, entry UI
(`ridb.entry_app`) and dashboard (`ridb.dash_app`), `data/<size>/` (generated, not committed),
`results/`, and `docs/RUNBOOK.md`.

---

## 11. Troubleshooting

Problems met while building and testing phase 0, with the fix.

| Symptom | Cause | Fix |
|---|---|---|
| `config error: …`, exit 2 at step 1 | Invalid config: loopback host, duplicate host, unknown key, port clash, stations on one machine, k < 2 … | Read the one-line message; it names the machine, key or port |
| `cannot SSH to 'user@…' … in batch mode` | No key login, wrong key, wrong user or wrong `ssh_port` | Check `ssh`, `identity_file`, `ssh_port`; put the public key in the remote `~/.ssh/authorized_keys`. A wrong port fails after about 8–10 s (`ConnectTimeout=8`) |
| `identity_file … does not exist on this device` | The key path is wrong on the control device, or a remote machine tried to forward a command to a third machine | Fix the path, or run the command from the control device |
| `the host key of … is not in ~/.ssh/known_hosts` | First connection from this device | Log in once by hand to accept the key, then rerun |
| `warning: machine B: ssh = '…' has no user@ and is not an address` | `ssh` is probably an `~/.ssh/config` alias | Use `ssh = "user@address"` and `identity_file`; an alias does not work on another device |
| `port N is already in use by another program` (or `by container X (not ours)`) | Another service uses the port on that machine | Pick another port in `[ports]` |
| `from-central` shows `self(n/a)` for central; a connection from inside central to its own LAN address and port times out | Each service has its own Docker network (needed because the host firewall drops same-network traffic to published ports). A container cannot reach its own published port | Expected. Central reads its local tables directly; use the tools container for connections to central |
| A stopped station makes an FDW query fail after about 5 s, not at once | The remote host drops packets to the closed port; the fail time is bounded by `tcp_user_timeout` (5000 ms in the probe), not by `connect_timeout` | Expected. The session recovers after `make start` without relinking |
| `make stop STATION=north` run on machine B fails with `could not SSH from this device to machine A` | Only the control device has SSH keys for the other machines | Run it from the control device, or on the station's own machine |
| `make ps` shows an image ID (`sha256:…`) instead of `ridb-station:18` | The same images were built under another compose project name on that machine, which moved the tag | Run `make up MACHINE=<m>`; the tag moves back. Containers may be recreated once; volumes keep the data |
| A file deleted or renamed locally still exists on a remote machine | Sync is an overlay: it adds and overwrites, it never deletes | Delete the stale file in the remote checkout by hand |
| `<station> did not answer SELECT 1 on <host>:<port> within 120s` | The container did not start, or the LAN address or port is not reachable from that machine | `make ps MACHINE=<m>`, `docker logs <container>`; check `host` and the firewall |
| Compose prints some progress lines twice | Compose v5 output | Cosmetic |

---

## 12. Limits and unverified items

- **k = 3 on real machines: not run.** Only the config resolution, per-machine services and
  Compose environment were checked. A third machine was not available.
- **bash 3.2** (the macOS default): host scripts avoid bash-4 features by inspection, but were run
  only on bash 5.
- **macOS or Windows hosts: not run.** The `lsof`/`netstat` fallbacks in preflight and the
  `tc netem` delay inside Docker Desktop's VM are untested.
- **A control device that is not one of the machines** (for example a laptop): the code path
  exists but was not run.
- **The host-key preflight branch** was not triggered, because the test machines already knew each
  other's keys.
- **First image build on a machine with no Docker cache**: worked once, but the log was not kept;
  the verified runs reused cached layers.
- **Phases 1–4** (data, load, link, check, queries, delay, bench, entry UI, dashboard) are
  planned. Everything about them in this README comes from the plan, not from a run.
- **Year 2025** in Q1 and Q2 is the group's convention (section 7), not the instructor's.
- The defense network (firewall, Wi-Fi client isolation, hotspot fallback) is untested.

---

## 13. AI assistance

The course requires disclosure of AI assistance. Claude Code (Anthropic) was used to draft the
design and implementation plan, to write code, tests and documentation, including this README,
and to run tests on the group's machines. Each implementation task was checked by a separate,
independent Claude Code QC session that reran the tests on the real machines and tried to break
the result. The group members are responsible for understanding, verifying and defending all of
it.

---

## 14. Team and task assignment

To be filled in by the group.

| Member | Student ID | Responsibilities |
|---|---|---|
| | | |
| | | |
| | | |
