# Regional Insurance Database

CS5104 Advanced Database Systems · final group project · Topic 5 (Bảo hiểm ba văn phòng vùng)

Tiếng Việt: [README.vi.md](README.vi.md)

## 1. What this is

An insurer works in three regions. This project takes the instructor's centralized insurance
schema and distributes it over three PostgreSQL 18 **stations**, `north`, `central` and `south`,
running in Docker on k ≥ 2 machines of a LAN. Each station stores only its own region's
policyholders and everything that depends on them. `central` is also the **coordinator**: through
`postgres_fdw` it answers the five global queries Q1–Q5 with results identical to a fourth,
unfragmented PostgreSQL instance, the **reference**. An **entry UI** writes new rows directly to
the right station. A **dashboard** shows every station's state and row counts live. One config
file, `deploy.toml`, describes the machines. One command, `./build.sh deploy.toml` (or `make all`),
builds the whole system from clean machines: it generates and loads the data, links the
coordinator, verifies everything and starts both UIs.

The design and its reasons are in [docs/DESIGN_AND_PLAN.md](docs/DESIGN_AND_PLAN.md)
([Tiếng Việt](docs/DESIGN_AND_PLAN.vi.md)). The demo steps are in
[docs/RUNBOOK.md](docs/RUNBOOK.md) (short terminal note with the raw SQL:
[docs/DEMO_NOTE.md](docs/DEMO_NOTE.md), [Tiếng Việt](docs/DEMO_NOTE.vi.md)), how one database becomes three stations and how they reach
each other is in [docs/DECENTRALIZATION.md](docs/DECENTRALIZATION.md), and the measured figures N1–N5 are explained in
[docs/RESULTS_NOTES.md](docs/RESULTS_NOTES.md).

**Status.** Phases 0–4 of the plan are done and were verified on two real machines (k = 2) by an
independent check of each phase. From clean volumes, `make all` builds the system in 40 s and
`make check` passes 127 of 127 checks. A real three-machine run (k = 3) has not been done; only the
config resolution for it is tested (section 15). The git tag `final`, the report and the slides
are still to do by the group.

Contents: [2 Architecture](#2-architecture-at-a-glance) ·
[3 Prerequisites](#3-prerequisites) · [4 Quick start](#4-quick-start) ·
[5 Config reference](#5-config-reference-deploytoml) · [6 Commands](#6-command-reference) ·
[7 Data](#7-data) · [8 Queries](#8-queries-q1q5) · [9 Verification](#9-verification-make-check) ·
[10 Measurement](#10-measurement-make-bench-and-the-30-ms-delay) ·
[11 Entry UI and dashboard](#11-entry-ui-and-dashboard) · [12 Demo map](#12-demo-map-d1d8) ·
[13 Repository layout](#13-repository-layout) · [14 Troubleshooting](#14-troubleshooting) ·
[15 Limits](#15-limits-and-unverified-items) · [16 AI assistance](#16-ai-assistance) ·
[17 Team](#17-team-and-task-assignment)

---

## 2. Architecture at a glance

| Component | What it is | Where it runs |
|---|---|---|
| `north`, `central`, `south` | One PostgreSQL 18 container per region, database `insurance` | Placed by `deploy.toml` (section 5.3) |
| Coordinator | The `central` station. It has a `postgres_fdw` server for `north` and `south`, a schema `north` and `south` with their eight fragmented tables as foreign tables, and one view `all_<table>` per fragmented table | With `central` |
| Reference | A fourth PostgreSQL container with all the data, not fragmented. Used only to verify: by `make check`, `make query`, `make bench` and the dashboard summary. The entry UI copies every committed write into it | Machine 1 for k ≤ 3, machine 4 for k ≥ 4 |
| Entry UI | The entry service: JSON API and a page on port 8001. Writes each new row directly to its station. The web app shows the same page as "New contract" (`/entry`) | Always on central's machine |
| Dashboard | The web app on port 8002: Monitoring (one tile per station, read directly from each station), New contract, Records, Queries, Figures in one vertical navigation | Always on central's machine |
| Tools container | `python:3.12-slim` with `psycopg` and `flask`. Runs all project Python: generator, loader, checks, queries, bench, the two UIs | Central's machine |

Every database connection goes to a machine's **LAN address and published port**, also between
two containers on the same machine. Placement can change without code changes, and a LAN problem
cannot hide behind a container name.

### k = 2 (the tested layout)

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
  C -- "postgres_fdw over the LAN, +30 ms with make delay-on" --> S
  E -- "direct writes" --> C
  E --> N
  E --> S
  E -. "replay" .-> R
  D -. "direct reads" .-> C
  D -.-> N
  D -.-> S
  D -.-> R
```

### k = 3 (config resolution tested; no real run)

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
  C -- "postgres_fdw over the LAN, +30 ms with make delay-on" --> N
  C -- "postgres_fdw over the LAN, +30 ms with make delay-on" --> S
  E --> C
  E --> N
  E --> S
  E -. "replay" .-> R
  D -.-> C
  D -.-> N
  D -.-> S
  D -.-> R
```

### Fragmentation

| Table | How it is split | Where it lives | How it is enforced |
|---|---|---|---|
| `policyholder` | Primary horizontal: `home_region = '<station>'` | The station of the holder's region | `CHECK (home_region IS NOT NULL AND home_region = '<station>')` on each station |
| `policy` | Derived horizontal, follows `policyholder` through `holder_id` | With its holder | Local FK to `policyholder`, `CHECK (holder_id IS NOT NULL)` |
| `claim` | Derived horizontal, follows `policy` through `policy_id` | With its policy, **not** at the filing office | Local FK to `policy`, `CHECK (policy_id IS NOT NULL)`, a JSONB `CHECK` on `detail` per `claim_type` |
| `claim_motor`, `claim_health`, `claim_property` | Derived horizontal, follow `claim` | With their claim | Local FK from the schema |
| `claim_motor_part`, `claim_health_item` | Derived horizontal, follow their subtype table | With their parent row | Local FK from the schema |
| `plan`, `office` | Replicated | Full copy on every station | Loaded from the same CSV; `make check` compares every copy with the reference |

Consequences:

- No foreign key crosses stations. All nine FKs of the schema are real FKs on every station.
- A claim filed at an office in another region (7.11 % of claims) is stored with its policy.
  `claim.office_id` records where it was filed. These rows are why Q3 must read every station.
- New keys come from one sequence per table per station with `INCREMENT 3`, starting above the
  generator's maximum key. The residue `key mod 3` is 0 on north, 1 on central and 2 on south, so
  two stations can never issue the same `holder_id`, `policy_id` or `claim_id`.
- `claim.detail` (`jsonb`) and the relational detail rows hold the same information. The JSONB
  `CHECK` validates the JSON shape. Agreement between the two forms spans tables, so `make check`
  verifies it, and the entry UI writes both in one transaction.

---

## 3. Prerequisites

### Every machine that hosts a station

| Need | Why | Checked by preflight |
|---|---|---|
| Linux with Docker Engine; the user runs `docker` without `sudo` | Every service is a container | Yes (`docker` and the daemon) |
| Docker Compose v2 plugin (`docker compose`, not `docker-compose`) | One compose file serves every machine | Yes |
| `make`, `bash`, `tar` | Make targets, scripts, sync | `make` and `tar` |
| `python3` ≥ 3.8, standard library only | Config resolver `ridb/config.py` | Yes |
| `ss`, `lsof` or `netstat` | Preflight's port check | No (uses the first one found) |
| The configured ports free, or published by this project's `ridb-*` containers | Stations publish their ports on the LAN | Yes |
| Internet access for the first build | Pulls `postgres:18` and `python:3.12-slim`, Debian `iproute2`, `psycopg` 3.2 and `flask` 3.1 from PyPI | No |

Tested: machine A with Python 3.10, Docker 29, Compose v5; machine B with Python 3.8.10, Docker 28,
Compose v2.35. Hosts never need Python ≥ 3.11: the generator and all project Python run in the
tools container.

### The control device (where you run `build.sh`)

It can be machine 1 itself (this is what was tested) or another computer on the LAN (the code path
exists, but it was not run).

| Need | Why |
|---|---|
| `bash`, `python3` ≥ 3.8, `make`, `tar` | Runs `build.sh`, the resolver and the sync archive |
| OpenSSH client and key login to every other machine | Preflight, sync and forwarded commands. Every call uses `BatchMode=yes`, so there is never a password prompt; a missing key fails with a message |
| A clone of this repository | `build.sh` copies it to the other machines |
| A web browser | Entry UI and dashboard |

**Optional: a conda environment for the control device.** `bash scripts/setup_conda_env.sh [env-name]`
(default name `ridb`) creates the environment from `environment.yml`. An existing environment of that
name is updated, not rebuilt: python is set to 3.10 and `make` is added, its other packages are kept
(pass another name to leave an environment of yours alone).

| | |
|---|---|
| In the environment (conda-forge) | `python` 3.10 and `make`: all that the host-side commands use and conda can provide |
| Not in it, only checked | Docker, Docker Compose, `ssh`, `tar`, `bash`: the script prints a table, found or missing with the version, and what to install |
| Needs | conda, mamba or micromamba already installed (when none is found it prints the Miniforge install commands; it installs nothing itself, no sudo). `conda init` is not needed. `RIDB_CONDA=/path/to/conda` chooses the program |
| Self-check in the environment | python version, `ridb/config.py` on `config/deploy.k2.example.toml`, `make -n all`, `tests/config/run.sh` |
| Exit status | 0 when the environment is ready; 1 when no conda was found or the environment failed; missing Docker or `ssh` is a warning only |
| Afterwards | `conda activate ridb`, then `./build.sh deploy.toml` (the script prints these lines, and the line to run first in a shell without `conda init`) |

The environment is a convenience: a system `python3` ≥ 3.8 and `make` do the same job. Tested in
containers on Linux x86_64 with Miniforge (conda 26.9), Miniconda (conda 26.7) and micromamba 2.10:
first run, second run, a path with a space, a read-only checkout, and under bash 3.2 with a stand-in
for conda. macOS arm64: only the package solve was checked (dry run); the script was not run on a Mac.
A control device that is not one of the machines needs no Docker by the code (every Docker command
is forwarded over SSH), but that layout was not run; `scripts/ridb.sh sql` always needs Docker on
the device.

**One-time SSH step.** Batch-mode SSH fails on the first connection from a device, because the
remote host key is not yet in `~/.ssh/known_hosts`. Log in once by hand, for example
`ssh -i ~/.ssh/id_ed25519 user@192.168.1.11 true`, and accept the key. Preflight recognizes
"Host key verification failed" and says so. If key login is not set up yet, run
`ssh-copy-id -i ~/.ssh/id_ed25519.pub user@192.168.1.11` first.

### Network

| From | To | Port (default) | For |
|---|---|---|---|
| Control device | Each other machine | `ssh_port` (22) | Preflight, sync, forwarded `make` targets |
| Central's machine: host, central container, tools and UI containers | Every station and the reference | 5433–5436 (`[ports]`) | `postgres_fdw`, load, link, check, queries, bench, entry writes, dashboard reads |
| Each machine's host | Its own LAN address | Its own station ports | Readiness check (`SELECT 1`) |
| Browsers, `scripts/demo.py` | Central's machine | 8001, 8002 | Entry UI and dashboard |

Machine A in the test setup runs `ufw` with an INPUT policy of DROP; the published Docker ports
were still reachable from machine B. A Wi-Fi network with client isolation blocks traffic between
machines and will not work.

---

## 4. Quick start

```sh
# On the control device (here: machine A)
git clone <repository-url> regional-insurance-db
cd regional-insurance-db

# Describe your machines: start from an example, edit host, ssh, identity_file
cp config/deploy.k2.example.toml deploy.toml     # or config/deploy.k3.example.toml
$EDITOR deploy.toml
make describe                                    # resolves and prints the placement; touches nothing

# Optional: database password (build.sh copies .env.example to .env when .env is missing)
cp .env.example .env && $EDITOR .env

# Build everything
./build.sh deploy.toml                           # the same as: make all
```

`deploy.toml` in the repository is the group's own test config. Replace it with yours.

`build.sh` prints six steps. Abridged output of the gate run from clean volumes (k = 2, lab;
addresses replaced by the example ones):

```
=== [0s] 1/6 resolve /home/user/regional-insurance-db/deploy.toml
created .env from .env.example
=== [0s] 2/6 preflight
=== [2s] 3/6 sync
=== [3s] 4/6 start stations
ridb: north ready: SELECT 1 on 192.168.1.10:5434 (2s)
ridb: south ready: SELECT 1 on 192.168.1.11:5435 (1s)
=== [14s] 5/6 data, load, link, check
--- not loaded: no load stamp on north, central, south, reference: loading
--- make data (on machine A)
generator datagen/de05_insurance/generate.py sha256 88e5aa32…1fd77 OK (seed 846051)
--- make load (on machine A)
policyholder            7934     3389     8677     20000      20000         20000  OK
claim                  23796    10311    25893     60000      60000         60000  OK
load OK: lab on all 4 databases in 4.9s. …
--- make link (on machine A)
link OK in 1.9s
--- make check (on machine A)
check OK: 127 passed, 0 failed (7.2s)
=== [37s] 6/6 entry UI and dashboard
=== [40s] done in 40s
k = 2 machines, dataset = lab
  machine A    192.168.1.10     north:5434  central:5433  reference:5436  entry:8001  dash:8002
  machine B    192.168.1.11     south:5435
entry UI : http://192.168.1.10:8001/
dashboard: http://192.168.1.10:8002/
```

Then open the dashboard URL: it is the web app, and its left navigation leads to every page
(Monitoring, New contract, Records, Queries, Figures). Monitoring shows four green tiles (three
stations and the reference) and every summary row `=`. The entry UI URL (port 8001) is the entry
service: the same New contract page and the JSON API.

**Reruns and data.**

| Action | Effect on data | Measured |
|---|---|---|
| `./build.sh deploy.toml` / `make all` again, after a complete load of the same size | Keeps the data, including rows added through the entry UI. Prints `make data, make load: SKIPPED, data kept (complete lab load …)`, then still runs link and check and restarts the UIs | 28 s; counts before and after identical |
| The same after `make down` | Same: volumes survive `make down` | 28 s |
| The databases hold a complete load, but `data/<size>/` (the generator CSVs) is missing | Runs `make data` only (the generator is deterministic); load is skipped and the data kept | 31 s |
| A load stamp cannot be read (a database does not answer) | Stops with an error instead of reloading; check with `make ping`, then rerun | — |
| A missing, partial or mixed load, or another `--size` | Loads: `--- not loaded: <reason>: loading` | — |
| `./build.sh deploy.toml --reset` | Deletes every station's volume on every machine, then generates, loads, links and checks from empty | 43 s |
| `make load` by hand | Always reloads all four databases from empty | ~5 s for lab |

---

## 5. Config reference (`deploy.toml`)

The resolver is `ridb/config.py`: Python ≥ 3.8, standard library only. It uses `tomllib` on
Python ≥ 3.11 and a small built-in parser for the TOML subset used here otherwise. Any error stops
`build.sh` at step 1, before a machine is touched, with exit code 2 and one line
`config error: …`. Unknown sections and unknown keys are rejected, so a typo fails instead of being
ignored.

### 5.1 `[project]` (optional)

| Key | Type | Default | Meaning and rules |
|---|---|---|---|
| `name` | string | `"ridb"` | Compose project prefix `<name>-<machine in lower case>`: containers `ridb-a-central-1`, volumes `ridb-a_central-data`. Lower-case letters, digits, `-`, `_`; starts with a letter |
| `size` | string | `"lab"` | Dataset, `"mini"` or `"lab"`. `build.sh --size` and `make … SIZE=` override it |
| `delay_ms` | integer | `30` | Delay added by `make delay-on`. 0–10000 |
| `fdw_fetch_size` | integer | `1000` | `postgres_fdw` `fetch_size`: rows per round trip. 1–1000000 |

### 5.2 `[machines.<name>]` (at least two)

The number of `[machines.*]` tables is k, and **their order in the file decides placement**.
Machine names use letters, digits, `-` and `_`; two names may not differ only in case.

| Key | Type | Default | Meaning and rules |
|---|---|---|---|
| `host` | string | required | The LAN address that the control device and the other machines use to reach this machine. Never loopback: `127.x`, `::1`, `0.0.0.0`, `localhost`, and host names that resolve to loopback are rejected. No two machines may share a host, also not through two names that resolve to the same address |
| `ssh` | string | `""` | How the control device logs in. `"local"`: the machine `build.sh` runs on (at most one). `"user@address"`: the normal case. A bare address: ssh's default user. `""`: local if `host` is one of this device's addresses, otherwise SSH to `host`. Spaces, shell characters, a leading `-`, an empty user or host are rejected. A value that is neither an IP address nor a dotted name gives a **warning**: it is probably an `~/.ssh/config` alias, which will not work on another device |
| `identity_file` | string | none | Private key **on the control device**; `~` allowed. Adds `-i <file> -o IdentitiesOnly=yes`. Its existence is checked only when SSH to this machine is actually used, so the synced copy still loads on a machine without the key. Ignored, with a warning, when `ssh = "local"`. Without it, ssh uses your default keys and agent |
| `ssh_port` | integer | ssh default (22) | 1–65535. Adds `-p <port>` |
| `dir` | string | `"~/regional-insurance-db"` | Checkout path on that machine; `build.sh` creates it. No spaces or shell characters |

Every SSH call goes through one helper (`ssh_to` in `scripts/ridb.sh`) with
`-o BatchMode=yes -o ConnectTimeout=8 -o ServerAliveInterval=10 -o ServerAliveCountMax=3`, plus
the key and port above. Nothing depends on `~/.ssh/config`. `RIDB_SSH_NO_CONFIG=1` adds
`-F /dev/null` to prove it.

**What `ssh = "local"` means.** It marks the machine you run `build.sh` on: its commands run
directly, without SSH. A remote machine reading the synced config treats `"local"` as the bare
`host`. So `make stop STATION=north` typed on machine B (north is on A) tries SSH to A with B's own
keys and normally fails with a clear message. Run station commands from the control device or on
the station's own machine.

### 5.3 Placement

Placement is derived from k, in file order, unless `[placement]` overrides it:

| k | Machine 1 | Machine 2 | Machine 3 | Machine 4 |
|---|---|---|---|---|
| 2 | `central`, `north`, `reference`, entry UI, dashboard | `south` | | |
| 3 | `central`, `reference`, entry UI, dashboard | `north` | `south` | |
| ≥ 4 | `central`, entry UI, dashboard | `north` | `south` | `reference` |

A fifth or later machine hosts nothing; `make describe` warns `machine E hosts nothing`.

`[placement]` (optional) has the keys `central`, `north`, `south` and `reference`, each a machine
name. The three stations must span at least two machines. The entry UI and the dashboard always
run on central's machine.

### 5.4 `[ports]` (optional)

Host ports that the services publish. Inside the containers PostgreSQL listens on 5432.

| Key | Default |
|---|---|
| `central` | 5433 |
| `north` | 5434 |
| `south` | 5435 |
| `reference` | 5436 |
| `entry` | 8001 |
| `dash` | 8002 |

Integers 1024–65535. Two services on the same machine may not share a port; the UIs count as
being on central's machine. The same port on different machines is fine. If another program holds
a port, preflight says so: change it here.

### 5.5 Example: k = 2 (`config/deploy.k2.example.toml`)

The file contains exactly these settings, plus explanatory comments.

```toml
[project]
size = "lab"            # mini | lab
delay_ms = 30
fdw_fetch_size = 1000

[machines.A]            # central + north + reference + entry UI + dashboard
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

### 5.6 Example: k = 3 (`config/deploy.k3.example.toml`)

The file contains exactly these settings, plus a comment header.

```toml
[project]
size = "lab"

[machines.A]            # central + reference + entry UI + dashboard
host = "192.168.1.10"
ssh  = "local"

[machines.B]            # north
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"
dir           = "~/regional-insurance-db"

[machines.C]            # south
host          = "192.168.1.12"
ssh           = "user@192.168.1.12"
identity_file = "~/.ssh/id_ed25519"
ssh_port      = 22
dir           = "~/regional-insurance-db"
```

Optional sections, for either layout:

```toml
[placement]
reference = "B"         # move the reference to machine B

[ports]
central = 15433         # if 5433 is taken on central's machine
```

### 5.7 Other files and variables

| Name | Meaning |
|---|---|
| `.env` | `PGPASSWORD=…`, one password for all four databases. Not committed. `build.sh` creates it from `.env.example` when missing, and sync copies it to the other machines. PostgreSQL applies it only when a volume is first created, so change it before the first build or rebuild with `--reset` |
| `DEPLOY=<file>` | Config for any make target (default `deploy.toml`) |
| `SIZE=mini\|lab` | Dataset for `make data`, `load`, `loaded` (default `project.size`) |
| `PGPASSWORD` | Overrides `.env` for `scripts/ridb.sh`, `ridb/config.py` and new containers. `scripts/outage_test.sh` reads `.env` only |
| `.deploy/` | Generated, not committed: `<machine>.env` for Compose, `self` (this checkout's machine name, written by sync), `entry-mirror-queue.json` (entry UI replay queue) |

---

## 6. Command reference

"Runs on" says where the work happens. A target typed on another machine forwards itself over SSH
to the right one, using the config.

### 6.1 `build.sh`

```
./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
```

| Argument | Effect |
|---|---|
| `<config.toml>` | Required. Copied to every other machine as `deploy.toml` |
| `--size mini\|lab` | Dataset for this run; overrides `project.size` |
| `--skip-sync` | Skip step 3; the other machines keep their current copy |
| `--reset` | Delete every station's containers and data volumes first, so the data is generated and loaded again. Asks nothing |

| Step | What it does |
|---|---|
| 1/6 resolve | Validate the config, print placement, SSH access, dataset and the control device. Exit 2 on any error |
| 2/6 preflight | Per machine: SSH in batch mode, `docker`, `docker compose`, `make`, `python3` ≥ 3.8, `tar`, ports free or owned by `ridb-*` containers |
| 3/6 sync | `tar` over SSH to every machine that is not this device. Each top-level entry of the archive replaces the remote one, so stale files inside `ridb/`, `scripts/`, … disappear. The remote `data/`, `results/`, `.deploy/` and `deploy.toml` are kept; then the config is written as `deploy.toml` and the machine name as `.deploy/self` |
| 4/6 start | `make up MACHINE=<m>` on each machine (with `--reset`: `reset` first), waiting for a real `SELECT 1` on each station's LAN address (up to 120 s), then `make ping` and `make probe` |
| 5/6 data, load, link, check | On central's machine. If `make loaded` reports a complete load of the requested size (and no `--reset`): skip data and load, keep the data; if only `data/<size>/` is missing, run `make data` but still skip load; if the stamps cannot be read, stop. Otherwise `make data`, `make load`. Then always `make link` and `make check` |
| 6/6 entry UI, dashboard | `make entry`, `make dash`, then print the station map and both URLs |

Exit code: 0 on success; 2 on bad arguments or a config error; non-zero when a step fails (the
first failing step stops the build).

### 6.2 Make targets

`DEPLOY=<file>` picks another config for any target. `make help` prints the list.

| Target | What it does | Runs on | Changes data |
|---|---|---|---|
| `make all` | `./build.sh $(DEPLOY)` | Control device | Loads only if no complete load of the requested size exists |
| `make up [MACHINE=X]` | Build images (cached), start the services placed on X, wait for `SELECT 1`. Default: this device's machine | Machine X | No |
| `make down [MACHINE=X]` | Stop and remove containers, keep volumes; removes the delay first. Default: every machine | Each machine | No |
| `make reset [MACHINE=X]` | Like `down`, and **delete the data volumes** | Each machine | **Yes, deletes all data** |
| `make stop STATION=s` | Stop one of `central`, `north`, `south`, `reference` (D8) | The station's machine | No |
| `make start STATION=s` | Start it again, wait for `SELECT 1` | The station's machine | No |
| `make ps [MACHINE=X]` | `docker compose ps` per machine, including the UI containers | Each machine | No |
| `make ping` | `SELECT 1` to every station's LAN address from central's host, from inside central and from the tools container | Central's machine | No |
| `make probe` | Transport check: table `ridb_probe.whoami` on north and south, servers `probe_north`/`probe_south` on central, one row from each through FDW | Central's machine | Only the `ridb_probe` objects |
| `make describe` | Resolve and print the placement and SSH access | Here | No |
| `make sync MACHINE=X` | Copy this checkout and the config to X | Control device | Replaces code and `deploy.toml` on X; keeps X's `data/`, `results/` |
| `make data [SIZE=…]` | Run the instructor's generator unchanged (SHA-256 checked) in the tools container → `data/<size>/` | Central's machine | Rewrites `data/<size>/` |
| `make load [SIZE=…]` | Split the CSVs into fragments, rebuild the reference and the three stations from empty, print counts next to `summary.json` | Central's machine | **Yes, always reloads from empty** |
| `make loaded [SIZE=…]` | Exit 0 if all four databases carry the same load stamp of that size and `data/<size>/` exists; otherwise prints the reason (used by `build.sh`) | Central's machine | No |
| `make link` | FDW servers, foreign schemas `north`/`south`, declared region `CHECK`s, `all_<table>` views on central. Idempotent | Central's machine | Recreates coordinator objects |
| `make check [GROUP=name]` | Section 9. Exit non-zero on any failure | Central's machine | No |
| `make query Q=…` | Run Q1–Q5 and compare with the reference (section 8) | Central's machine | No |
| `make delay-on` / `make delay-off` | Add or remove the `tc netem` delay inside the central container (section 10) | Central's machine | No |
| `make delay-status` | Delay state, the `tc` setup and a round-trip probe | Central's machine | No |
| `make bench` | Section 10: writes `results/` | Central's machine | Writes `results/` |
| `make entry` / `make dash` | (Re)create the entry UI / dashboard container, wait for `/healthz` | Central's machine | The entry UI writes rows when used |
| `make help` | Print the target list | Here | No |

`make implemented T=<target>` is internal: `build.sh` uses it to run only implemented targets.

### 6.3 Helpers and tests

| Command | Purpose |
|---|---|
| `scripts/ridb.sh help` | List every helper command |
| `scripts/ridb.sh sql <station> [psql args]` | `psql` to a station's LAN address, e.g. `scripts/ridb.sh sql north -c "SELECT count(*) FROM claim"`. Without `-c`/`-f` it reads SQL from stdin (a pipe, a here-document or typed lines); with them it does not touch stdin, so lines pasted after it in a terminal are not lost |
| `scripts/ridb.sh tools <cmd…>` | Run a command in the tools container on this machine |
| `scripts/ridb.sh on <machine> <cmd…>`, `on-central <cmd…>` | Run a command in a machine's checkout, here or over SSH |
| `scripts/ridb.sh preflight <machine>` | Only the preflight checks |
| `python3 scripts/demo.py d7\|d8\|kinds\|rollback\|refdown` | Demo driver over the entry UI's HTTP API, timed against the dashboard (section 12). Python ≥ 3.8, standard library |
| `scripts/outage_test.sh [north\|south]` | On central's machine: one open session queries through FDW, the station is stopped (query fails), started (query works again without relinking) |
| `bash tests/t2_negative.sh` | On central's machine: statements the stations must reject, tampering `make check` must detect; ends with `NEGATIVE TESTS PASSED` |
| `bash scripts/setup_conda_env.sh [env-name]` | Create or update the control device's conda environment (python 3.10 + make), self-check it, list the system prerequisites (section 3) |
| `bash tests/config/run.sh [python]` | Resolve every config in `tests/config/`: expect `exit=2` for the 19 `bad_*` and `exit=0` for the 9 `ok_*`. The script itself always exits 0 |

---

## 7. Data

- **Generator.** `datagen/de05_insurance/generate.py`, the instructor's file, committed unchanged,
  SHA-256 `88e5aa32fba2d9a0a09d0b8f059d59ff9d8962fc56ef04e222c9675363c1fd77`. `make data` checks
  this hash before running it. The seed **846051** is fixed inside the file, so every run gives the
  same data. It needs Python ≥ 3.11, so it runs in the tools container.
- **Output.** `data/<size>/<table>.csv` (header row) and `summary.json` with row counts per table,
  per region, cross-region and per claim type. `data/` is not committed.

| Size | `plan` | `office` | `policyholder` | `policy` | `claim` | Use |
|---|---:|---:|---:|---:|---:|---|
| `mini` | 6 | 6 | 12 | 24 | 36 | Inspection, fast tests |
| `lab` | 25 | 30 | 20,000 | 40,000 | 60,000 | Measurement and demo |

Generator parameters: holders by region north 40 %, central 17 %, south 43 %; claim types motor
45 %, health 35 %, property 20 %; 7 % of claims filed at an office of another region; claim dates
from 2025-01-01 to 2026-06-30; policy start dates from 2024-01-01 to 2026-03-31.

**Loading (`make load`).**

1. Split the CSVs by the parent chain (holder → policy → claim → detail rows) into
   `data/<size>/fragments/<station>/`. An unknown region or a missing parent stops the load before
   any database is touched.
2. Rebuild each database from empty in one transaction: drop the ten tables, apply
   `sql/schema_central.sql`; on a station also `sql/station_constraints.sql` (before the rows, so
   every row is validated). Then `COPY … WITH (FORMAT csv, HEADER true)`: the reference gets the
   original CSVs, a station both catalogs and its fragments. Stations then get their key
   sequences (`sql/station_sequences.sql`). `ANALYZE`.
3. Stamp each database (`COMMENT ON DATABASE`: size, load id, time) in the same transaction.
4. Count every table on every database and print it next to `summary.json`; exit 1 on any
   mismatch.

Lab result: `policyholder` 7,934 / 3,389 / 8,677 (north / central / south) = 20,000;
`claim` 23,796 / 10,311 / 25,893 = 60,000; cross-region claims 1,695 + 714 + 1,855 = 4,264, as in
`summary.json`. Loading `lab` takes about 5 s.

**Reconciliation with `summary.json`.** `make load` compares its counts at load time. `make check`
group "Baseline counts" compares again at any later time, counting only rows with generator IDs
(up to the generator's maximum key), so it stays exact after the entry UI adds rows.

---

## 8. Queries Q1–Q5

**Group convention for "year 2025".** The brief does not define it. We use: a policy belongs to
2025 if its `start_date` is in [2025-01-01, 2026-01-01); a claim if its `claim_date` is. The same
definition is used in the reference and the distributed queries.

| Query | Definition | Runs on |
|---|---|---|
| Q1 | Sum of `premium` per plan for `north` holders, policies starting in 2025 | `north` directly, no `Foreign Scan`. `ON=central` runs a coordinator version for comparison |
| Q2 | Per holder region: approved claim `amount` in 2025 divided by `premium` of policies starting in 2025; the two sums are computed separately and joined; NULL if the premium sum is 0 | `central`, through `all_*` (touches all three stations) |
| Q3 | Claims filed at one southern office in one month, with the holder's `home_region` and a `cross_region` flag | `central` (touches all three stations) |
| Q4 | Health claims with `days_inpatient ≥ 5` and a sum of `items[].cost` above 20,000,000 VND, from `jsonb`. The days test is written as `detail @@ '$.days_inpatient >= 5'` so that postgres_fdw can push it down | `central` |
| Q5 | The same result from `claim_health` and `claim_health_item` | `central` |

Each query is one SQL template in `sql/queries/`, rendered against plain table names (reference,
Q1 on north) or `all_<table>` (coordinator), so the two versions cannot drift apart.

**Q3 parameters.** A fixed rule on the generator rows: the southern office and month with the most
cross-region claims; ties go to the lowest `office_id`, then the earliest month. On lab: office 27
(Văn phòng Miền Nam 9), 2025-01, 135 claims, 14 cross-region (`results/q3_params.json`). Override
with `OFFICE=<id> MONTH=YYYY-MM`.

**Running a query.**

```sh
make query Q=1 EXPLAIN=1     # Q1 on north with its plan: "stations touched: north; Foreign Scan nodes: 0"
make query Q=2
make query Q=3 EXPLAIN=1     # also shows, per row, the station that stores the claim
make query Q=4,5             # both, plus "Q4 claim IDs = Q5 claim IDs: YES (3690 vs 3690)"
make query Q=all
make query Q=3 OFFICE=20 MONTH=2025-06     # another southern office and month
make query Q=1 ON=central     # the coordinator version of Q1, for comparison
```

Options: `ON=<station>` (run elsewhere, `reference` included), `EXPLAIN=1`, `ANALYZE=1`, `SQL=1`
(print the rendered SQL). Every run reads the same template from the reference and prints
`reference: IDENTICAL (…)` or the differing rows; the exit code is non-zero on any difference or
error.

Lab results: Q1 25 rows; Q2 3 rows (claim ratio central 10.179222, north 9.652535, south
9.806620); Q3 135 rows; Q4 and Q5 3,690 rows each, with identical claim IDs.

---

## 9. Verification (`make check`)

Runs from the tools container on central's machine. Each database is read on its own LAN address.
Exit 0 only if every check passes. The "Reachability" group always runs first; if a database or a
foreign server does not answer, the run stops there with `check FAILED: not every database is
reachable`. `GROUP=<name>` runs one group. On lab it takes about 7 s.

| Group | Checks | What it proves |
|---|---:|---|
| Reachability | 6 | The four databases answer; central reaches north and south through `postgres_fdw` |
| Load stamp | 2 | All four databases hold the same load; `summary.json` of that size is present |
| Schema and constraints | 15 | Exactly the ten tables with the reference's column types; the schema's 10 PKs and 9 FKs on every database; fragment `CHECK`s present and validated; key sequences present; the JSONB `CHECK` identical on the three stations |
| Completeness and reconstruction | 8 | For each fragmented table, `all_<table>` equals the reference as a multiset of full rows (md5 of each row) |
| Disjointness | 8 | No primary key value is in two fragments |
| Placement | 6 | Every holder is on its region's station; every policy, claim and detail row has its parent on the same station |
| Global PK and FK | 17 | Every PK is unique across the system; every FK resolves through `all_*` and the catalogs |
| Catalog replicas | 6 | `plan` and `office` on every station equal the reference |
| JSONB consistency | 18 | Per station: exactly the subtype row that matches `claim_type`; scalar fields agree; `parts[]` = `claim_motor_part`; `items[]` = `claim_health_item` |
| Baseline counts | 14 | Generator rows match `summary.json` per table, per region, cross-region and per claim type |
| Sequences | 12 | Each station's sequences use step 3, its own residue, and start above the generator maximum |
| Queries | 15 | Q1 on north = reference with no `Foreign Scan`; Q1–Q5 on central = reference; Q4 IDs = Q5 IDs; Q2's sums against an independent query and per-station sums; each Q3 row stored on exactly one station, some outside south |
| **Total** | **127** | |

Because the entry UI replays every committed write into the reference, `make check` stays exact
after new rows are added (verified after D7 and D8: 127 passed). `bash tests/t2_negative.sh`
shows the other direction: wrong-region holders, orphan rows, each kind of invalid JSONB and
duplicate keys are rejected by the constraints, and tampering is reported by `make check`.

---

## 10. Measurement (`make bench`) and the 30 ms delay

**Method** (plan section 6, the brief's rule). Sequence: delay off, measure; delay on, measure;
delay off. Each (query, client station) pair gets a new connection and runs 5 times; the first run
is discarded; the median of runs 2–5 is reported. Times are client wall times of execute + fetch,
from the tools container on central's machine. If the run fails or is interrupted, the delay is
switched off and the published files stay unchanged (results are staged in `results/.bench/`).
A lab run takes about 75 s.

| Output | Content |
|---|---|
| `results/results.csv` | 16 rows: Q1@north, Q1@central, Q2–Q5@central and two FDW probes, each with and without delay; five raw timings, median, rows, parameters, `fdw_fetch_size`, load id |
| `results/explain/` | 18 files: `EXPLAIN (VERBOSE)` of Q1 on north and Q1–Q5 on central, and `EXPLAIN (ANALYZE, VERBOSE)` of each with delay off and on |
| `results/metrics.json` | N1 fragment counts, N2 stations touched and remote SQL per query, N3 deltas and round-trip estimates, N4 cross-region rates and the 30 % prediction, N5 `jsonb` versus relational sizes with and without GIN |
| `results/q3_params.json` | The Q3 office and month |
| `results/delay-probe-off.txt`, `results/delay-probe-on.txt` | The `make delay-status` probe in each mode |

Measured medians (lab, k = 2, `results/results.csv`):

| Query @ client | Delay off (ms) | Delay on (ms) | Increase / 30 ms | Estimated round trips to south |
|---|---:|---:|---:|---:|
| Q1 @ north | 6.6 | 6.4 | 0.0 | 0 |
| Q1 @ central | 71.7 | 447.5 | 12.5 | 12 |
| Q2 @ central | 581.8 | 2,666.7 | 69.5 | 69 |
| Q3 @ central | 124.5 | 1,203.4 | 36.0 | 36 |
| Q4 @ central | 144.7 | 380.9 | 7.9 | 8 |
| Q5 @ central | 120.2 | 1,147.4 | 34.2 | 33 |

The increase is one delay per round trip to the station on the other machine. The explanation,
and N1, N2, N4 and N5, are in [docs/RESULTS_NOTES.md](docs/RESULTS_NOTES.md).

**How the delay works.** `make delay-on` installs, **inside the central container**, a `prio`
qdisc whose fourth band has `netem delay <delay_ms>ms`, plus a `u32` filter that sends only packets
whose destination is the host of a station on another machine to that band (k = 2: machine B;
k = 3: machines B and C). The station image includes `iproute2`, and the containers have
`NET_ADMIN`.

| Delayed | Not delayed |
|---|---|
| Packets from the coordinator (central's `postgres_fdw`) to stations on other machines. One-way, so each request/response round trip gains `delay_ms` | Central to a station on its own machine (`north` at k = 2) |
| | Q1, which runs on `north` from the tools container, not from central |
| | Everything outside the central container: SSH, host traffic, the entry UI's writes and the dashboard's reads (their own containers) |

Measured with `make delay-status` (`results/delay-probe-on.txt`): a direct `SELECT 1` from the
central container to south takes 30.5 ms, the same from machine A's host 0.5 ms; the trivial FDW
probe to south takes 152.8 ms (5 round trips). `make delay-off` removes the qdisc and says whether
one was there; `make down` and `make bench` also remove it. Side effect: replies from central to a
client on machine B would also be delayed; no project component makes such a connection.

---

## 11. Entry UI and dashboard

Both run in the tools image on central's machine. `make entry` / `make dash` recreate the container
(so it runs the current code) and wait until `http://<central host>:<port>/healthz` answers.

### The web app — `http://<central host>:8002/`

One web app on the dashboard port. Every page has the same vertical navigation on the left; the
entry service on port 8001 stays a separate service with the same JSON API and its own page.

| Navigation | Address | What it is |
|---|---|---|
| Operate → Monitoring | `http://<central host>:8002/` | Overall status, station tiles, fragments against the reference, event log |
| Operate → New contract | `http://<central host>:8002/entry` | Add records: one contract, a claim, N random claims, single rows. The result shows the path of the record and "Find it" |
| Operate → Records | `http://<central host>:8002/records` | Search customers, open a customer's contracts and claims, browse any table of any database (read-only) |
| Analyse → Queries | `http://<central host>:8002/query` | Q1–Q5, retrieval graph, plan (extra) |
| Analyse → Figures | `http://<central host>:8002/figures` | N1–N5 (extra) |

- **One port for the browser.** The New contract page calls `/entry/api/<name>` on port 8002. The
  web app passes each call on to the entry service and returns its answer and status code
  unchanged. This hop uses the Compose network `apps` that the two app containers share on
  central's machine (`http://entry:8001`); the databases are still reached only over
  `<LAN address>:<published port>`. If the entry service is stopped, the page says so within
  seconds (HTTP 502 from the pass-through) and recovers by itself when `make entry` has run.
- **Sidebar.** Drag its right edge to resize it (184–420 px), or focus the edge and use the arrow
  keys, Home, End; Enter or the button at the bottom collapses it to icons. Double-click resets.
  The width and the collapsed state are kept in the browser (`localStorage`) and applied before
  the page is drawn. Below 900 px the navigation becomes a bar on top. The sidebar also lists the
  four databases with their state, read from `/api/state` every 2 s.
- **Themes.** Atom One Light (default), Atom One Dark and Classic, chosen in the sidebar and kept
  in the browser. Every colour of the pages is a CSS variable defined once per theme in
  `ridb/shell.py` (`THEMES`). To add a theme, add one entry there and run
  `python3 scripts/theme_check.py`: it measures the WCAG contrast of every text/background pair
  (4.5:1 for text, 3:1 for control borders and focus rings) and that the four station colours stay
  apart. A few colours of the Atom palettes are darkened for text so that they reach 4.5:1.
- **Clock.** Every time the app shows is the date and time in **UTC+7**, whatever the zone of the
  containers (UTC) or of the browser: the event log, the "updated" clock, result times, the
  sidebar. `/api/state` keeps its `time` fields and adds `at` (`2026-12-26 21:04:17`) and `tz`.
- **Icon.** A shield with three linked nodes, the larger one being central; inline SVG, also the
  browser-tab icon. No page loads anything from outside the LAN.
- The browser's settings are per address and port, so the page on port 8001 keeps its own theme
  and sidebar width.

### Entry UI — `http://<central host>:8001/` (the entry service; in the web app: New contract, `/entry`)

- **Forms** (tabs of the New contract page; the same page is served at `:8001/`):
  - **Contract**: one business record, the customer (name, birth year, home region) and the
    contract (plan, dates, premium), or a contract for an existing customer found by name. One
    request, `POST /api/contract`. The entry service decides the station from `home_region` and
    writes the `policyholder` row and the `policy` row in **one local transaction** on that
    station. Both rows live there (a policy is stored with its holder), so there is no
    distributed transaction. A failing policy leaves no customer row.
  - **Claim** on an existing policy, with the fields of its type. **Random claims** (N rows).
    **Single rows · advanced**: holder only and policy only (`POST /api/holder`, `/api/policy`),
    and the `force_fail` test hook.
  - Every form has **Fill with random data** (valid values, different on each press; the contract
    form can pin the region, the claim form the station of the policy). The claim office starts
    with the Q3 office. The claim date the form proposes is always inside the policy's period: the
    Q3 month (so a new cross-region claim shows up in Q3) when the policy covers it, otherwise
    today's date, otherwise the policy's first day; the form says which. A date typed by hand is
    kept, with a note if it is outside the period.
- **The result of a write is the path of the record:** form → entry service (the routing rule,
  e.g. `home_region = south → station south`) → the station (machine, address) and its
  transaction **statement by statement** (`BEGIN`, the duplicate check, `nextval`, each `INSERT`
  with ✓ or ✗ and the database's error text, `COMMIT` or `ROLLBACK`) → the rows written (table,
  key, and `key mod 3`, which shows whose sequence made the key) → the reference mirror. A refused
  write shows where the path stopped. Under it, **the record as stored**, read back from the
  station: every table with its rows, and for a claim the `detail` **jsonb** document next to the
  **relational** rows (`claim_motor` + `claim_motor_part`, `claim_health` + `claim_health_item`,
  `claim_property`). Then **Find it**: the key is looked up directly on north, central, south,
  through central (the three branches of `all_<table>`, with `stored_on`) and on the reference,
  with the SQL that ran: the owning station returns the row, every other station 0 rows. A
  **Next: … →** button jumps to the next form (holder → policy → claim) with the key filled in.
- **One transaction, shown with real input.** A health claim that names the same item code twice
  is not refused up front: the claim header, the `claim_health` row and the first items are
  inserted, the primary key of `claim_health_item` refuses the second one, and the whole
  transaction is rolled back (HTTP 422). The Claim tab has this as a one-click example, and the
  result offers "remove the duplicate and send again". Repeated motor parts are still refused
  before the database (400).
- **The same record again is refused (HTTP 409).** A claim with the same policy, date, type,
  amount and detail as one already stored, or a contract with the same customer (name, birth
  year, region), plan and start date, is not written; the answer names the existing key. The
  order of a claim's parts or items does not matter for this comparison. The
  check runs inside the station's transaction behind an advisory lock, so two simultaneous
  submits cannot both pass. A deliberate repeat is sent with `allow_duplicate: 1` (a button shown
  after the 409). The same name, birth year and region alone is not an error: the form lists the
  existing customers and lets you use one or continue with a new customer. `POST /api/policy`
  and `/api/random` are not checked.
- **JSON API** (same rules, used by `scripts/demo.py`): `POST /api/contract`, `/api/holder`,
  `/api/policy`, `/api/claim`, `/api/random`; `GET /api/catalog`, `/api/sample`,
  `/api/policy-info`, `/api/status`, `/api/config`, `/healthz`. HTTP 200 = written; 400/404 =
  invalid; 409 = the same record again; 422 = rolled back by the database; 503 = station
  unreachable. Every write answers with `steps`, the statements of its transaction. The body
  must be a JSON object (or form fields); a JSON list or string is refused with 400.
  `/api/contract` takes either `holder_id` or the customer fields, not both (400). A missing
  `start_date` or `claim_date` is today's date in UTC+7.
  ```bash
  curl -s -X POST http://<central host>:8001/api/contract -H 'Content-Type: application/json' \
    -d '{"full_name":"Trần Thị B","birth_year":1988,"home_region":"south","plan_code":"PL01","premium":4200000}'
  ```
- **Routing.** A holder goes to the station of its `home_region`. A policy or claim goes to the
  station that holds its parent, found by asking all three stations directly and in parallel
  (connect timeout 2 s). Parent on no station and all stations up: 404. Parent on no reachable
  station and a station down: **refused (503)**, because the parent may be there.
- **Writes.** The key comes from the station's sequence (`nextval`). A claim, its `detail` JSON, its
  subtype row and its child rows are built from one validated input and written in **one
  transaction** on the owner station. A claim's type must match its policy's plan line.
- **Result message** (`message` in the JSON, first line of the result): station, machine and
  address, rows written, and `CROSS-REGION` when the office region differs from the holder's region.
- **Failures.** An unreachable target gives an error and **nothing is redirected** to another
  station. A forced detail-row error (`force_fail`) rolls back the whole claim; no header is left.
  If the connection drops during COMMIT, the UI reports committed, not committed or unknown after
  checking the key, and never retries blindly.
- **Random N:** claims on random existing policies, stations by the generator's weights
  (40/17/43 %), about 7 % cross-region (D7 run: 11 of 100). Rows for an unreachable station are
  reported as failed, one line per station.
- **Reference replay.** After the station commits, the same INSERTs are replayed into the
  reference. If the reference is down, they queue in `.deploy/entry-mirror-queue.json` (kept
  across restarts) and are replayed in order when it is back.

### Dashboard — `http://<central host>:8002/`

- One poller thread per station and one for the reference, each with its **own direct
  connection** to the LAN address (not through `postgres_fdw`): connect timeout 1 s, statement
  timeout 1.5 s, `tcp_user_timeout` 1.5 s, polling every 0.5 s. A dead station cannot stall the
  others. The page fetches `/api/state` every second.
- **Status line** on top: all databases up and all tables equal to the reference, or what is down,
  or which table differs.
- **Tiles:** station, machine, address, UP/DOWN (written, not only coloured), response time, "up
  since", row counts of all ten tables.
- **Summary:** per table, the sum of the fragments against the reference (`=`), or each replica
  against it. While a station is down the total shows `incomplete`, not a number. Right after a
  write a row can be `settling` for up to 1.5 s before it would be reported as differing.
- **Event log:** new rows (from count changes), connection lost, connection restored, each with
  its date and time in UTC+7.

Measured (D7 and D8 runs, k = 2): a new row shows on its tile within about 0.5 s after the
request started, plus up to 1 s of page refresh. A stopped station turns red 0.9 s after `make stop`
starts and green again 1.5 s after `make start` starts.

### Records — `http://<central host>:8002/records` (extra, beyond the assignment)

Read-only. Code: `ridb/records_app.py` (a Flask blueprint of the web app) and
`ridb/records_page.html`.

- **Search customers** by name, birth year and home region. The name is matched as "contains",
  ignoring letter case and Vietnamese accents on both sides (`nguyen van` finds "Nguyễn Văn An";
  đ = d). "All stations" asks each station directly and in parallel and shows each one's answer;
  one picked station shows `0 rows on <station>` for a customer of another region. Results give
  `stored_on` and the machine. Opening a customer shows their contracts and each contract's
  claims with the typed detail, all read on the owning station, with "New contract for this
  customer" and "File a claim" links and the same "Find it".
- **Browse tables:** a database (a station or the reference), one of the ten tables, a category
  where the table has one (region, plan line, claim type, status), then the row count and one
  page of rows.
- **JSON API:** `GET /api/records/search`, `/customer`, `/browse`, `/find`, `/stored`,
  `/random-customer`, `/meta`, for example
  `curl 'http://<central host>:8002/api/records/find?table=policyholder&key=20054&on=north'`.
- **Safety:** fixed, parametrised SELECTs only (no free SQL); the request chooses databases,
  tables and categories from fixed lists; read-only sessions; connect timeout 2 s and statement
  timeout 5 s, so a stopped station gives a clear message in about 2 s while the others answer.

### Query page — `http://<central host>:8002/query` (extra, beyond the assignment)

The assignment does not ask for this page. It shows in the browser what `make query` shows in the
terminal, plus a picture of where the rows come from. It is served by the dashboard container
(same port, no new container), but its code is separate (`ridb/query_app.py`, a Flask blueprint,
and `ridb/query_page.html`). The dashboard pollers do not use it. If it fails to load, the
dashboard still runs. It sits in the same shell and navigation as the other pages.

- **Controls:** Q1–Q5 (fixed queries only, no free SQL), where to run it (`central` = coordinator
  through the `all_*` views and `postgres_fdw`; `north` / `south` = that station's own tables
  only; default as in `make query`), Q3 office and month (default: the Q3 rule), "with EXPLAIN
  ANALYZE".
- **Result:** row count and time, `reference: IDENTICAL` / `DIFFERENT` (same comparison as
  `make query`, from `ridb/queries.py`), the first 50 rows, `stored_on` and the rows by storing
  station for queries with `claim_id` (asked on each station directly), or rows read per station
  for Q1/Q2. For a `DIFFERENT` result it also shows where the missing rows are stored (Q3 on south:
  15 missing, stored on north and central).
- **Retrieval graph (SVG):** client → the station that runs the query → every database, grouped
  by machine from `deploy.toml`. Each read station shows its scans (local or Foreign Scan), the
  rows read and the pushed-down WHERE. An edge to another machine is marked as a LAN hop, with the
  delay state and the estimated round trips (the same estimate as `make bench`, from `queries.plan_summary`).
  Unread stations are grey, a down station is red with the error. The delay state is measured:
  one `postgres_fdw` query from central to each station on another machine (off ≈ 20 ms, on ≈
  480 ms; threshold 3 × `delay_ms`).
- **Plan tree:** `EXPLAIN (VERBOSE, FORMAT JSON)`, with ANALYZE when ticked. Each leaf (scan) is
  coloured by the station it reads, with its relation, rows, pushed-down WHERE and Remote SQL.
  The Foreign Scan count is the same as in `make query Q=n EXPLAIN=1`.
- **Raw rows received from each database:** one part per scan of the plan; opening it replays that
  scan's Remote SQL on its station (or reads the local table with the plan's filter) over a direct
  read-only connection and shows the row count, the plan's ANALYZE count next to it, and the first
  20 rows (up to 200) as raw text (`GET /api/query/raw?q=3&on=central&scan=0&limit=20`).
- **JSON API**, for curl: `GET /api/query?q=3&on=central&analyze=1[&office=27&month=2025-01]`
  and `GET /api/query/meta`.
- **Safety:** read-only connections (`default_transaction_read_only=on`), connect timeout 2 s,
  statement timeout 30 s. With south stopped, Q2 answers with the `postgres_fdw` error after about
  3 s. EXPLAIN ANALYZE is skipped when the query failed. No external resources (works without
  internet).

Bookmarkable: `/query?q=1&on=north&run=1`, `/query?q=3&analyze=1&run=1`, `/query?q=3&on=south&run=1`.

The query page also has a **demo guide** strip (one button per step of D3–D6: it sets the controls,
runs, and marks whether the expected outcome appeared; D5 has a server-side "Q4 = Q5?" check; D6
shows the current delay state and each run's time next to the saved no-delay median), and a
collapsible **raw `EXPLAIN (VERBOSE)` text** of the plan, with Foreign Scan and Remote SQL lines
highlighted. **`/figures`** (same app, `ridb/figures_app.py`) has one card per figure N1–N5 with
the assignment's wording, the numbers and their source, labelled either "live, read now"
(N1 counts, N2 plans, N4 cross-region rows, N3 "measure now") or "measured by make bench"
(`results/*.json|csv`: N3 table, N4 30 % prediction, N5 sizes). It never writes to `results/`.

---

## 12. Demo map D1–D8

Full commands with expected output: [docs/RUNBOOK.md](docs/RUNBOOK.md). Short note with the terminal
commands and the raw SQL of Q1–Q5: [docs/DEMO_NOTE.md](docs/DEMO_NOTE.md). All commands run on the
control device (machine A). A timed walk of all D1–D8 commands took 102.5 s of command time.

| Demo | Commands |
|---|---|
| D1 Build on ≥ 2 machines | `make all` (clean: `./build.sh deploy.toml --reset`), `make ps`, dashboard |
| D2 Fragmentation and keys | `make check` |
| D3 Q1, Q2 = reference; Q1 without `Foreign Scan` | `make query Q=1 EXPLAIN=1`, `make query Q=2` |
| D4 Q3 and the stations it touches | `make query Q=3 EXPLAIN=1`, and `make query Q=3 ON=south` (misses 14 rows) |
| D5 Q4 = Q5 | `make query Q=4,5` |
| D6 Delay | `make delay-on`, `make query Q=1`, `Q=2`, `Q=3`, `make delay-off`; numbers from `make bench` |
| D7 Inserts | New contract page by hand (contract → trace → Find it on each station), or `python3 scripts/demo.py d7`; then `make query Q=3`, `make check` |
| D8 Station outage | `python3 scripts/demo.py d8 --station south`; meanwhile `make query Q=1` (works), `make query Q=2` (fails) |

For D8, stop `south` at k = 2 (machine B) and at k = 3 (machine C): `north` must stay up so that Q1
keeps working.

---

## 13. Repository layout

```
.
├── README.md, README.vi.md          this file, English and Vietnamese
├── build.sh                         one-command build from a config (section 6.1)
├── Makefile                         make targets (section 6.2)
├── deploy.toml                      the group's test config (k = 2); replace with yours
├── environment.yml                  conda environment of the control device: python 3.10 + make (section 3)
├── config/
│   ├── deploy.k2.example.toml       example config, two machines
│   └── deploy.k3.example.toml       example config, three machines
├── .env.example                     template for .env (database password)
├── .gitignore                       ignores .env, .deploy/, data/, results/.bench/, caches
├── docker-compose.yml               one compose file for every machine; one network per service
├── docker/
│   ├── station.Dockerfile           ridb-station:18 = postgres:18 + iproute2 (tc)
│   └── tools.Dockerfile             ridb-tools:1 = python:3.12-slim + psycopg 3.2 + flask 3.1
├── sql/
│   ├── schema_central.sql           the ten tables of the centralized schema, PKs and FKs
│   ├── station_constraints.sql      fragment CHECKs (region, NOT NULL parents, JSONB shape)
│   ├── station_sequences.sql        per-station key sequences, INCREMENT 3
│   └── queries/q1.sql … q5.sql      the five query templates
├── ridb/
│   ├── config.py                    config resolver and validator (host and container)
│   ├── db.py                        connections, sizes, generator maxima
│   ├── data.py                      make data: run the generator, check its SHA-256
│   ├── load.py                      make load: split into fragments, rebuild the 4 databases
│   ├── loaded.py                    make loaded: is a complete load in place?
│   ├── link.py                      make link: FDW servers, foreign schemas, all_* views
│   ├── check.py                     make check: runs the groups in ridb/checks/
│   ├── checks/core.py               check groups for data, keys, replicas, JSONB, sequences
│   ├── checks/queries.py            check group "Queries"
│   ├── checks/__init__.py           group registry
│   ├── queries.py                   query templates, Q3 rule, EXPLAIN summary
│   ├── query.py                     make query
│   ├── bench.py                     make bench: timings, EXPLAIN files, N1–N5
│   ├── entry.py                     entry UI core: validation, routing, writes, replay
│   ├── entry_app.py                 entry service (Flask): JSON API and its own page, port 8001
│   ├── entry_page.html              the New contract page (served at /entry by the web app, at / by the entry service)
│   ├── dash_app.py                  the web app (Flask), port 8002: Monitoring, /entry, pass-through to the entry service
│   ├── shell.py                     shared shell of every page: navigation, THEMES, icon, UTC+7 clock, "Find it"
│   ├── clock.py                     the one clock the app shows: date and time in UTC+7
│   ├── records_app.py               Records at /records: search, drill-down, browse, find a row (read-only, extra)
│   ├── records_page.html            its HTML/JS
│   ├── query_app.py                 query page at /query on the dashboard port (extra)
│   ├── query_page.html              its HTML/JS (SVG graph, plan tree; no external resources)
│   ├── figures_app.py               figures N1-N5 view at /figures (extra; read-only)
│   ├── figures_page.html            its HTML/JS
│   ├── ping.py                      SELECT 1 to every station from the tools container
│   └── __init__.py                  package marker
├── scripts/
│   ├── ridb.sh                      host dispatcher: local or SSH, compose, delay, sync, preflight
│   ├── preflight.sh                 per-machine checks; runs locally or over SSH
│   ├── demo.py                      D7/D8 demo driver over the entry UI API
│   ├── setup_conda_env.sh           creates/updates that conda environment, self-check, prerequisites table
│   ├── theme_check.py               WCAG contrast of every theme in ridb/shell.py (run after adding a theme)
│   └── outage_test.sh               stop/start test on one open FDW session
├── tests/
│   ├── config/*.toml, run.sh        resolver tests: bad_* must fail, ok_* must resolve
│   └── t2_negative.sh               negative tests for constraints and make check
├── datagen/
│   ├── README.md                    instructor's notes on the generators (Vietnamese)
│   └── de05_insurance/generate.py   instructor's generator for Topic 5, never modified
├── docs/
│   ├── DESIGN_AND_PLAN.md, .vi.md   design and implementation plan
│   ├── RUNBOOK.md                   D1–D8 commands, expected output, recovery
│   ├── DEMO_NOTE.md, .vi.md         short demo note: terminal commands for D1–D8 and the raw SQL of Q1–Q5
│   └── RESULTS_NOTES.md             N1–N5 explained from results/
├── results/                         make bench output (committed): results.csv, metrics.json,
│                                    q3_params.json, delay-probe-*.txt, explain/
├── data/                            generated by make data (not committed)
└── .deploy/                         generated per machine (not committed)
```

---

## 14. Troubleshooting

Problems met while building and testing (tasks T1–T5), with the fix.

| Symptom | Cause | Fix |
|---|---|---|
| `config error: …`, exit 2 at step 1 | Invalid config: loopback or duplicate host, unknown key, port clash, stations on one machine, k < 2 | Read the one-line message; it names the machine, key or port |
| `cannot SSH to 'user@…' … in batch mode` | No key login, wrong key, user or `ssh_port` | Check `ssh`, `identity_file`, `ssh_port`; the public key must be in the remote `~/.ssh/authorized_keys`. A wrong port fails after about 9 s (`ConnectTimeout=8`) |
| `identity_file … does not exist on this device` | Wrong key path on the control device, or a remote machine tried to forward a command to a third machine | Fix the path, or run the command from the control device |
| `the host key of … is not in ~/.ssh/known_hosts` | First connection from this device | Log in once by hand to accept the key, then rerun |
| `warning: machine B: ssh = '…' has no user@ and is not an address` | `ssh` is probably an `~/.ssh/config` alias | Use `ssh = "user@address"` and `identity_file` |
| `port N is already in use by another program` (or `by container X (not ours)`) | Another service holds the port on that machine | Pick another port in `[ports]` |
| `make ping` shows `self(n/a)` for central; a connection from inside central to its own LAN address times out | Each service has its own Docker network (needed because the host firewall drops same-network traffic to published ports); a container cannot reach its own published port | Expected. Central reads its own tables locally; the tools and UI containers reach all four databases |
| An FDW query fails only after about 3–5 s when a station is stopped | The remote host drops packets to the closed port; the fail time is bounded by `tcp_user_timeout` (3000 ms on the FDW servers), not by `connect_timeout` | Expected. The same session works again after `make start`, without `make link` |
| `make stop STATION=north` on machine B: `could not SSH from this device to machine A` | Only the control device has SSH keys for the other machines | Run it on the control device, or on the station's own machine |
| `check FAILED: not every database is reachable` | A station or the reference is stopped | `make start STATION=<s>`, then `make check` |
| `the reference has no load stamp: run make load first` | Nothing loaded yet, or the volumes were deleted | `make load` and `make link`, or `make all` |
| Q2/Q3 suddenly slow | The delay is still on | `make delay-off`; `make delay-status` shows `delay: off` |
| `make ps` shows an image ID (`sha256:…`) instead of `ridb-station:18` | The image was rebuilt under another compose project name on that machine, which moved the tag | `make up MACHINE=<m>`; containers may be recreated once, the volumes keep the data |
| `<station> did not answer SELECT 1 on <host>:<port> within 120s` | The container did not start, or the LAN address or port is not reachable from that machine | `make ps MACHINE=<m>`, `docker logs <container>`; check `host` and the firewall |
| Dashboard summary row `settling` for a moment after a write | The station is written first and the reference right after; the pollers sample at different moments | Expected for up to 1.5 s; only a lasting mismatch turns into `differs` |
| Writes with the reference stopped say `queued`; `make check` shows differences | The replay waits for the reference | `make start STATION=reference`; the queue drains within seconds, then `make check` passes |
| `make entry`/`make dash` used to take more than 10 s | Python as PID 1 ignored SIGTERM, so Docker waited 10 s before killing it | Fixed: the app containers use `init: true`; a restart now takes about 2 s |
| `scripts/ridb.sh: syntax error near unexpected token` during a long `make` | The script was edited while it was running (bash reads scripts as it runs) | Do not edit `scripts/ridb.sh` or `Makefile` while a target runs; rerun the target |
| Compose prints some progress lines twice, and `Container ridb-a-tools-run-… Creating/Created` on each tools run | Compose v5 output | Cosmetic |

---

## 15. Limits and unverified items

- **k = 3 on real machines: not run.** Only a third machine was missing. The resolver, the placement
  (A: central + reference + UIs, B: north, C: south), the delay targets (B and C) and the per-machine
  Compose environment and services were checked for `config/deploy.k3.example.toml`.
- **A control device that is not one of the machines** (for example a laptop): the code path exists
  but was not run. Every test used machine A as the control device.
- **bash 3.2** (the macOS default): the host scripts avoid bash-4 features by inspection, but ran
  only on bash 5. **macOS or Windows hosts** were not tried; the `tc netem` delay inside Docker
  Desktop's VM is untested.
- **The host-key preflight branch** was not triggered: the test machines already knew each other's
  keys.
- **Cold first build.** The gate run started with no `ridb-*` containers, volumes or images on
  either machine, but the base images and Docker's build cache were present (they are shared with
  other users of the servers). A first build on a machine with no cache must download the images
  and packages listed in section 3.
- **Cable pull.** D8 was tested with `make stop`. If machine B is unplugged instead, the tile turns
  red after the TCP timeout (about 1.5 s) plus up to 1 s of page refresh, so possibly more than 2 s.
- **Commit interrupted by a connection loss** and the replay queue across a `make load` were read in
  the code but not triggered.
- **Year 2025** in Q1 and Q2 is the group's convention (section 8), not the instructor's.
- **`fdw_fetch_size`** was measured only at 1000.
- The defense network (firewall, Wi-Fi client isolation, hotspot fallback) is untested.

---

## 16. AI assistance

The course requires disclosure of AI assistance. The group used **Claude Code** (Anthropic,
Claude models) for:

- drafting the design and implementation plan, and its Vietnamese version;
- writing the code, SQL, scripts and tests in this repository;
- running the builds, tests and measurements on the group's two machines;
- writing the documentation, including this README, the runbook and the results notes.

The work was split into tasks. Each task was done by one Claude Code session and checked by a
separate, independent Claude Code QC session that reran the tests on the real machines and tried to
break the result. The group members are responsible for understanding, verifying and defending all
of it.

---

## 17. Team and task assignment

To be filled in by the group.

| Member | Student ID | Responsibilities |
|---|---|---|
| | | |
| | | |
| | | |
