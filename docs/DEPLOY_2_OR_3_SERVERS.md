# Running on 2 servers or on 3

A short plan for both layouts: who runs what, the config, the steps, and what behaves differently.
The three stations (`north`, `central`, `south`) and all commands are the same in both cases; only
the number of machines listed in `deploy.toml` changes.

**Status.** The 2-server layout is verified end to end on two real machines. The 3-server layout
is verified at config level only (placement, per-machine services, ports); **no real three-machine
run has been done.**

---

## 1. Who runs what

| | Server A | Server B | Server C |
|---|---|---|---|
| **2 servers** | `central` (coordinator), `north`, reference, entry UI, dashboard | `south` | — |
| **3 servers** | `central` (coordinator), reference, entry UI, dashboard | `north` | `south` |

Ports are the same in both layouts: `central` 5433, `north` 5434, `south` 5435, reference 5436,
entry UI (the entry service) 8001; dashboard 8002, which is the web app: Monitoring, New contract,
Records, Queries and Figures in one navigation.

Placement is derived from the order of the `[machines.*]` tables in the config; nothing else has
to be told. `python3 ridb/config.py --deploy <file> describe` prints the result without touching
any machine.

---

## 2. What each server needs

| Need | Detail |
|---|---|
| Software | Docker with compose v2, `make`, `bash`, `python3` ≥ 3.8, `ssh`, `tar`. Internet access for the first image build |
| SSH | From the device that runs `build.sh` to every other server, with a key. Log in once by hand first, to accept the host key |
| Database ports | Server A must reach every station's address and port (5433–5436 as placed). Stations never connect back to A or to each other |
| UI ports | The presenter's browser must reach server A on 8002 (the web app; its New contract page needs no other port). 8001 is the entry service: its own page and the API that `scripts/demo.py` calls |
| Addresses | Each server's `host` is its LAN address, never `localhost` |

---

## 3. The config

**2 servers** (`config/deploy.k2.example.toml`):

```toml
[project]
size = "lab"

[machines.A]            # central + north + reference + UIs
host = "192.168.1.10"
ssh  = "local"          # build.sh runs here

[machines.B]            # south
host          = "192.168.1.11"
ssh           = "user@192.168.1.11"
identity_file = "~/.ssh/id_ed25519"
```

**3 servers** (`config/deploy.k3.example.toml`): add one machine. `north` moves to B and `south`
to C automatically.

```toml
[machines.A]            # central + reference + UIs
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

---

## 4. The steps (identical for 2 and 3)

| # | Step | Command |
|---|---|---|
| 1 | Clone the repository on server A | `git clone …` |
| 2 | Write the config with the real addresses and SSH details | copy an example to `deploy.toml` and edit |
| 3 | Check the placement before touching anything | `python3 ridb/config.py --deploy deploy.toml describe` |
| 4 | Build everything | `./build.sh deploy.toml` |
| 5 | Confirm | ends with `check OK: … passed, 0 failed` and the two URLs |

`build.sh` does, in order: preflight on every server, copy the project to the other servers over
SSH, start each server's stations, generate and load the data, create the coordinator's links,
run the checks, start the UIs. On two servers this takes about 40 seconds from empty volumes.

To move from 2 servers to 3: stop the system (`make down`), write the 3-server config, and run
`./build.sh deploy.toml --reset`. The data volumes are per server, so `north`'s data does not move
by itself; the reset reloads every station.

---

## 5. What behaves differently

| | 2 servers | 3 servers |
|---|---|---|
| Coordinator's link to `north` | Same server: no LAN hop | Over the LAN |
| Coordinator's link to `south` | Over the LAN | Over the LAN |
| `make delay-on` delays | The link to `south` only | The links to `north` and `south` |
| Q1 (runs on `north`) with delay on | Unchanged | Unchanged: the delay applies to the coordinator's links, and Q1 does not use them |
| Q2, Q3 with delay on | Slower by (round trips to `south`) × 30 ms | Slower still: round trips to `north` now count too |
| "Same machine vs other machine" contrast for N3 | Visible: `north` undelayed, `south` delayed | Not visible: both are remote |
| D8: which station to stop | `south` (on B) | `south` (on C). Not `north`: stopping it would break Q1 |
| If server B is lost | `south`'s data unavailable; Q1 still works | `north`'s data unavailable; Q1 fails, the central and south regions still work |
| Failure isolation | Losing A takes out two stations and the UIs | Each server carries one station; A still carries the UIs |
| The measured numbers in `results/` | Were taken in this layout | Would have to be measured again with `make bench` |

The design, the schema, the queries, the checks and the UIs do not change.

---

## 6. Before presenting on 3 servers

Because the three-server layout has not been run, do these first:

1. `./build.sh deploy.toml --reset` and confirm the checks pass.
2. `make ping` — every station answers from server A and from inside the coordinator.
3. `make delay-on`, `make delay-status` — both remote stations show as delayed; then `make delay-off`.
4. `python3 scripts/demo.py d8 --station south` — the outage demo works with `south` on its own server.
5. `make bench` — to have numbers for this layout; the committed `results/` are from two servers.
6. Open the web app (`http://<server A>:8002/`): on Monitoring and on Queries each station should
   appear under its own machine.

If any step fails and there is no time to fix it, fall back to the 2-server config, which is the
verified one.
