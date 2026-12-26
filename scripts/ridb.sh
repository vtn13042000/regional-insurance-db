#!/usr/bin/env bash
# Host-side dispatcher for the regional insurance DB. bash >= 3.2, python3 >= 3.8.
#
# Every command reads the deployment map from $DEPLOY (default deploy.toml) through
# ridb/config.py. A command that must run on a particular machine runs locally when this
# device is that machine, and is otherwise forwarded over SSH to the machine's checkout.
#
#   ridb.sh up [MACHINE]          start the services placed on MACHINE, wait for SELECT 1
#   ridb.sh down [MACHINE]        stop and remove containers (volumes kept); all machines if none given
#   ridb.sh reset [MACHINE]       like down, and delete the data volumes
#   ridb.sh stop STATION          stop one station on whatever machine hosts it
#   ridb.sh start STATION         start it again and wait for SELECT 1
#   ridb.sh wait STATION...       wait until each station answers SELECT 1 on its LAN address
#   ridb.sh ps [MACHINE]          docker compose ps for MACHINE (all machines if none given)
#   ridb.sh ping                  SELECT 1 to every station from this host and from inside central
#   ridb.sh probe                 minimal postgres_fdw link: central -> each other station
#   ridb.sh delay on|off|status   30 ms netem in the central container towards other machines
#   ridb.sh bench                 make bench: delay off, measure, delay on, measure, delay off
#   ridb.sh app entry|dash        make entry / make dash: (re)start the UI on central's machine
#   ridb.sh sql STATION [psql args]   psql to STATION's LAN address (stdin allowed)
#   ridb.sh compose MACHINE args  docker compose for MACHINE's project (local machine only)
#   ridb.sh tools CMD...          run CMD in the tools container (python 3.12) on this machine
#   ridb.sh on MACHINE CMD...     run CMD in MACHINE's checkout (here or over SSH)
#   ridb.sh on-central CMD...     same, on central's machine
#   ridb.sh sync MACHINE          copy this checkout to MACHINE (tar over SSH)
#   ridb.sh preflight MACHINE     SSH, docker compose and free ports on MACHINE
#   ridb.sh self                  print this device's machine name
set -eu

ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
DEPLOY=${DEPLOY:-deploy.toml}
export DEPLOY
PY=${PYTHON:-python3}
STATION_IMAGE=ridb-station:18

die() { echo "ridb: error: $*" >&2; exit 1; }
say() { echo "ridb: $*" >&2; }
cfg() { "$PY" ridb/config.py "$@"; }

ensure_env() {
  if [ ! -f .env ]; then
    [ -f .env.example ] || die ".env and .env.example are both missing"
    cp .env.example .env
    say "created .env from .env.example"
  fi
}

pgpassword() {
  if [ -n "${PGPASSWORD:-}" ]; then echo "$PGPASSWORD"; return; fi
  ensure_env
  sed -n 's/^PGPASSWORD=//p' .env | head -n 1 | tr -d "\"'"
}

self_machine() { cfg self; }

is_local() { cfg is-local "$1"; }

# quote every argument for a remote shell
quote_args() {
  local out="" a
  for a in "$@"; do out="$out $(printf '%q' "$a")"; done
  echo "$out"
}

# ssh_to MACHINE [remote command...]  -  THE ONLY PLACE THAT RUNS ssh. Piped or redirected
# stdin passes through (sync, preflight, `ridb.sh on M cmd < file`). A terminal on stdin is
# NOT passed: ssh would drain lines typed or pasted ahead for the next command, and without
# a remote tty nothing here reads the keyboard.
# All options come from `config.py ssh-argv`: BatchMode, connect timeout, keepalive,
# identity_file (+ IdentitiesOnly=yes) and ssh_port from deploy.toml, and -F /dev/null when
# RIDB_SSH_NO_CONFIG=1. If identity_file is set but missing on this device (e.g. a remote
# machine forwarding to a third one) config.py fails with a message naming machine and path.
ssh_to() {
  local m=$1; shift
  local opts line a
  opts=$(cfg ssh-argv "$m") || return 2
  a=()
  while IFS= read -r line; do a[${#a[@]}]=$line; done <<SSHARGV
$opts
SSHARGV
  if [ -t 0 ]; then ssh "${a[@]}" "$@" </dev/null; else ssh "${a[@]}" "$@"; fi
}

# run a command line in MACHINE's checkout over SSH; the remote side always uses its own
# deploy.toml (build.sh writes it there)
ssh_run() {
  local m=$1; shift
  local dir rc=0
  dir=$(cfg dir "$m")
  ssh_to "$m" "cd $dir && $*" || rc=$?
  if [ $rc = 255 ]; then
    say "could not SSH from this device to machine $m ($(cfg ssh "$m")). The command must run on"
    say "machine $m: run it there, or from the device that ran build.sh, or set up key login."
  fi
  return $rc
}

# run CMD... on MACHINE: locally if this device is MACHINE, else over SSH
on_machine() {
  local m=$1; shift
  cfg check-machine "$m"
  if is_local "$m"; then
    "$@"
  else
    ssh_run "$m" "$(quote_args "$@")"
  fi
}

compose_local() {
  local m=$1; shift
  local envfile project
  ensure_env
  envfile=$(cfg compose-env "$m")
  project=$(cfg project "$m")
  docker compose --env-file "$envfile" -p "$project" -f docker-compose.yml "$@"
}

# psql in a throwaway container on the host network: a host-side client that connects to the
# LAN address and published port exactly like a client on this machine would
psql_lan() {
  local host=$1 port=$2; shift 2
  docker run --rm -i --network host -e PGPASSWORD="$(pgpassword)" -e PGCONNECT_TIMEOUT=3 -e PGOPTIONS='-c client_min_messages=warning' \
    "$STATION_IMAGE" psql -h "$host" -p "$port" -U postgres -d insurance -X -q \
    -v ON_ERROR_STOP=1 "$@"
}

station_addr() { cfg station-addr "$1"; }

# With -c or -f the SQL is in the arguments, so stdin is not needed: it is closed, so that the
# docker client does not drain lines pasted ahead in a terminal. Without them psql reads stdin
# (a pipe, a here-document, or typed lines). `-f -` means stdin and keeps it.
cmd_sql() {
  [ $# -ge 1 ] || die "usage: ridb.sh sql STATION [psql args]"
  local s=$1 a prev="" in_args=0; shift
  for a in "$@"; do
    case "$a" in
      -c|--command|--command=*|-c?*|-[!-]*c) in_args=1 ;;      # also clusters such as -tAc
      -f|--file) ;;
      --file=-) ;;
      --file=*|-f?*) in_args=1 ;;
      *) case "$prev" in -f|--file) [ "$a" = - ] || in_args=1 ;; esac ;;
    esac
    prev=$a
  done
  addr=$(station_addr "$s") || exit 2; set -- $addr "$@"
  if [ $in_args = 1 ]; then psql_lan "$@" </dev/null; else psql_lan "$@"; fi
}

# Wait until host:port answers a real SELECT 1 (one container, looping inside).
wait_sql() {
  local name=$1 host=$2 port=$3 timeout=${4:-120}
  local t0 out
  t0=$(date +%s)
  if out=$(docker run --rm --network host -e PGPASSWORD="$(pgpassword)" -e PGCONNECT_TIMEOUT=2 \
      "$STATION_IMAGE" sh -c '
        i=0
        while [ $i -lt '"$timeout"' ]; do
          r=$(psql -h '"$host"' -p '"$port"' -U postgres -d insurance -X -tAc "SELECT 1" 2>/dev/null) \
            && [ "$r" = 1 ] && exit 0
          sleep 1; i=$((i+1))
        done
        psql -h '"$host"' -p '"$port"' -U postgres -d insurance -X -tAc "SELECT 1"
        exit 1' 2>&1); then
    say "$name ready: SELECT 1 on $host:$port ($(( $(date +%s) - t0 ))s)"
  else
    die "$name did not answer SELECT 1 on $host:$port within ${timeout}s: $out"
  fi
}

cmd_wait() {
  local s
  for s in "$@"; do
    addr=$(station_addr "$s") || exit 2; set -- $addr
    wait_sql "$s" "$1" "$2"
  done
}

default_machine() {
  if [ -n "${1:-}" ]; then echo "$1"; else self_machine; fi
}

cmd_up() {
  local m
  m=$(default_machine "${1:-}")
  cfg check-machine "$m"
  if ! is_local "$m"; then
    say "machine $m is remote: forwarding 'make up MACHINE=$m' over SSH"
    ssh_run "$m" "make --no-print-directory up MACHINE=$m"
    return
  fi
  local svcs first
  svcs=$(cfg services "$m")
  if [ -z "$svcs" ]; then say "machine $m hosts nothing"; return; fi
  set -- $svcs
  first=$1
  say "machine $m: building images"
  compose_local "$m" build "$first" >/dev/null
  if [ "$(cfg apps-machine)" = "$m" ]; then
    compose_local "$m" --profile tools build tools >/dev/null
  fi
  say "machine $m: starting $svcs"
  # shellcheck disable=SC2086
  compose_local "$m" up -d --no-build $svcs
  cmd_wait $svcs
}

down_one() {
  local m=$1 vol=${2:-}
  if ! is_local "$m"; then
    if [ -n "$vol" ]; then ssh_run "$m" "scripts/ridb.sh reset $m"
    else ssh_run "$m" "make --no-print-directory down MACHINE=$m"; fi
    return
  fi
  if [ "$(cfg station-machine central)" = "$m" ]; then cmd_delay quiet-off; fi
  say "machine $m: down${vol:+ (deleting volumes)}"
  # --profile so the tools/apps containers of this project are removed too
  # shellcheck disable=SC2086
  compose_local "$m" --profile tools --profile apps down --remove-orphans $vol
}

cmd_down() {
  local vol=${2:-} m
  if [ -n "${1:-}" ]; then
    cfg check-machine "$1"
    down_one "$1" "$vol"
    return
  fi
  local rc=0
  for m in $(cfg machines); do
    down_one "$m" "$vol" || { say "machine $m: down FAILED"; rc=1; }
  done
  return $rc
}

station_cmd() {   # stop|start STATION
  local action=$1 s=${2:-}
  [ -n "$s" ] || die "usage: make $action STATION=<central|north|south|reference>"
  local m
  m=$(cfg station-machine "$s")
  if ! is_local "$m"; then
    say "$s is on machine $m: forwarding 'make $action STATION=$s' over SSH"
    ssh_run "$m" "make --no-print-directory $action STATION=$s"
    return
  fi
  if [ "$action" = stop ]; then
    compose_local "$m" stop "$s"
    say "$s stopped on machine $m"
  else
    compose_local "$m" up -d --no-build --no-recreate "$s"
    cmd_wait "$s"
  fi
}

cmd_ps() {
  local m
  if [ -n "${1:-}" ]; then set -- "$1"; else set -- $(cfg machines); fi
  for m in "$@"; do
    if is_local "$m"; then
      echo "== machine $m ($(cfg host "$m"))"
      compose_local "$m" --profile tools --profile apps ps -a
    else
      ssh_run "$m" "scripts/ridb.sh ps $m"      # prints its own header
    fi
  done
}

central_container() {
  local m id
  m=$(cfg station-machine central)
  id=$(compose_local "$m" ps -q central)
  [ -n "$id" ] || die "central container is not running on machine $m"
  echo "$id"
}

cmd_ping() {
  local m
  m=$(cfg station-machine central)
  if ! is_local "$m"; then ssh_run "$m" "scripts/ridb.sh ping"; return; fi
  local cid s host port r1 r2 r3 rc=0 pw tools_out
  cid=$(central_container)
  pw=$(pgpassword)
  tools_out=$(cmd_tools python -m ridb.ping 2>&1) || true
  printf '%-10s %-7s %-21s %-10s %-14s %-14s\n' station machine address "from-host" "from-central" "from-tools"
  for s in central north south reference; do
    addr=$(station_addr "$s") || exit 2; set -- $addr; host=$1; port=$2
    r1=$(psql_lan "$host" "$port" -tAc "SELECT 1" 2>&1 | tr '\n' ' ') || true
    r1=${r1% }
    [ "$r1" = 1 ] && r1="OK(1)" || { r1="FAIL: $r1"; rc=1; }
    if [ "$s" = central ]; then
      r2="self(n/a)"     # a container cannot reach its own published port (see docker-compose.yml)
    else
      r2=$(docker exec -e PGPASSWORD="$pw" -e PGCONNECT_TIMEOUT=3 "$cid" \
           psql -h "$host" -p "$port" -U postgres -d insurance -X -tAc "SELECT 1" 2>&1 | tr '\n' ' ') || true
      r2=${r2% }
      [ "$r2" = 1 ] && r2="OK(1)" || { r2="FAIL: $r2"; rc=1; }
    fi
    r3=$(echo "$tools_out" | sed -n "s/^$s //p")
    case "$r3" in OK*) r3=${r3%% *} ;; *) r3="FAIL: ${r3:-$tools_out}"; rc=1 ;; esac
    printf '%-10s %-7s %-21s %-10s %-14s %-14s\n' "$s" "$(cfg station-machine "$s")" "$host:$port" "$r1" "$r2" "$r3"
  done
  return $rc
}

# Minimal transport check (T1). T2's `make link` builds the real coordinator objects; these
# live in their own schema ridb_probe and servers probe_<station>, so they do not collide.
cmd_probe() {
  local m
  m=$(cfg station-machine central)
  if ! is_local "$m"; then ssh_run "$m" "scripts/ridb.sh probe"; return; fi
  local pw s host port mach
  pw=$(pgpassword)
  for s in north south; do
    addr=$(station_addr "$s") || exit 2; set -- $addr; host=$1; port=$2
    mach=$(cfg station-machine "$s")
    cmd_sql "$s" <<SQL
CREATE SCHEMA IF NOT EXISTS ridb_probe;
DROP TABLE IF EXISTS ridb_probe.whoami;
CREATE TABLE ridb_probe.whoami AS
SELECT '$s'::text AS station, '$mach'::text AS machine, '$host:$port'::text AS lan_addr,
       btrim(pg_read_file('/etc/hostname'), E' \n') AS container_id,
       (SELECT system_identifier FROM pg_control_system())::text AS sysid;
SQL
    cmd_sql central <<SQL
CREATE EXTENSION IF NOT EXISTS postgres_fdw;
CREATE SCHEMA IF NOT EXISTS ridb_probe;
DROP SERVER IF EXISTS probe_$s CASCADE;
CREATE SERVER probe_$s FOREIGN DATA WRAPPER postgres_fdw OPTIONS (
  host '$host', port '$port', dbname 'insurance',
  connect_timeout '3', tcp_user_timeout '5000',
  keepalives '1', keepalives_idle '5', keepalives_interval '2', keepalives_count '2',
  fetch_size '$(cfg get fdw_fetch_size)');
CREATE USER MAPPING FOR postgres SERVER probe_$s OPTIONS (user 'postgres', password '$pw');
CREATE FOREIGN TABLE ridb_probe.whoami_$s (station text, machine text, lan_addr text,
  container_id text, sysid text) SERVER probe_$s OPTIONS (schema_name 'ridb_probe', table_name 'whoami');
SQL
    say "probe link central -> $s ($host:$port on machine $mach) created"
  done
  cmd_sql central -c "SELECT * FROM ridb_probe.whoami_north UNION ALL SELECT * FROM ridb_probe.whoami_south"
}

# ---------------------------------------------------------------- 30 ms delay (plan 2.5)
# A tc netem qdisc INSIDE the central container, on the interface it uses to reach the other
# machines. A prio qdisc with 4 bands: the priomap sends all normal traffic to bands 1-3 (no
# delay); a u32 filter sends only packets whose destination is a station host on another
# machine (config.py remote-hosts) to band 4, which has netem. So only coordinator -> remote
# station traffic is delayed (one way: each request/response round trip gains delay_ms).
# Traffic of central's machine host (ssh, direct psql, the UIs) and central -> stations on its
# own machine are not touched. The qdisc lives in central's network namespace: it disappears
# when the container stops; `make down` also removes it explicitly first.

central_exec() { docker exec "$CENTRAL_CID" "$@"; }

delay_dev() {
  local h=$1
  central_exec ip -o route get "$h" | sed -n 's/.* dev \([^ ]*\).*/\1/p' | head -n 1
}

delay_state() {   # prints "on" if our netem qdisc is installed on $1, else "off"
  if central_exec tc qdisc show dev "$1" | grep -q 'netem'; then echo on; else echo off; fi
}

delay_off_dev() {
  local dev=$1
  if central_exec tc qdisc show dev "$dev" | grep -q 'qdisc prio 1: root'; then
    central_exec tc qdisc del dev "$dev" root
  fi
}

# median of the numbers on stdin, after dropping the first one (warm-up)
median_after_first() {
  "$PY" -c '
import sys
v = [float(x) for x in sys.stdin.read().split()]
v = v[1:] if len(v) > 1 else v
v.sort()
n = len(v)
print("n/a" if not n else "%.1f" % ((v[n//2] if n % 2 else (v[n//2-1] + v[n//2]) / 2)))'
}

# psql "\timing" values (ms) of N executions of SQL in ONE session: CMD... psql-args
timings() {
  local n=$1 sqltext=$2; shift 2
  local i=0
  set -- "$@" -tA -c '\timing on'
  while [ $i -lt "$n" ]; do set -- "$@" -c "$sqltext"; i=$((i+1)); done
  "$@" 2>&1 | sed -n 's/^Time: \([0-9.]*\) ms.*/\1/p'
}

now_ms() { "$PY" -c 'import time; print("%.1f" % (time.time() * 1000))'; }

delay_probe() {
  local pw s host port m t0 t1 out i
  pw=$(pgpassword)
  echo "probe: median of 5 timings after 1 warm-up, in ms (one session per line)"
  for s in north south; do
    addr=$(station_addr "$s") || exit 2; set -- $addr; host=$1; port=$2
    m=$(cfg station-machine "$s")
    out=$(timings 6 "SELECT 1" docker exec -e PGPASSWORD="$pw" -e PGCONNECT_TIMEOUT=3 "$CENTRAL_CID" \
          psql -h "$host" -p "$port" -U postgres -d insurance -X -q | median_after_first)
    printf '  %-76s %8s ms\n' "central container -> $s ($m $host:$port) SELECT 1" "$out"
  done
  for s in north south; do
    m=$(cfg station-machine "$s")
    out=$(timings 6 "SELECT 1 FROM $s.policyholder LIMIT 1" psql_lan $(station_addr central) | median_after_first)
    printf '  %-76s %8s ms\n' "central -> $s ($m) postgres_fdw: SELECT 1 FROM $s.policyholder LIMIT 1" "$out"
  done
  for s in north south; do
    addr=$(station_addr "$s") || exit 2; set -- $addr; host=$1; port=$2
    m=$(cfg station-machine "$s")
    out=$(timings 6 "SELECT 1" psql_lan "$host" "$port" | median_after_first)
    printf '  %-76s %8s ms\n' "machine $(self_machine) host -> $s ($m $host:$port) SELECT 1" "$out"
  done
  for m in $(cfg machines); do
    is_local "$m" && continue
    out=""
    i=0
    while [ $i -lt 4 ]; do
      t0=$(now_ms)
      ssh_to "$m" true </dev/null >/dev/null 2>&1 || { out="FAILED"; break; }
      t1=$(now_ms)
      out="$out $("$PY" -c "print($t1 - $t0)")"
      i=$((i+1))
    done
    [ "$out" = FAILED ] || out=$(echo "$out" | median_after_first)
    printf '  %-76s %8s ms\n' "machine $(self_machine) host -> machine $m: ssh $(cfg ssh "$m") true" "$out"
  done
}

cmd_delay() {
  local action=${1:-status}
  case "$action" in on|off|status|quiet-off) ;; *) die "usage: ridb.sh delay on|off|status" ;; esac
  local m
  m=$(cfg station-machine central)
  if ! is_local "$m"; then ssh_run "$m" "scripts/ridb.sh delay $action"; return; fi
  if [ "$action" = quiet-off ]; then
    CENTRAL_CID=$(compose_local "$m" ps -q central 2>/dev/null) || return 0
    [ -n "$CENTRAL_CID" ] || return 0
  else
    CENTRAL_CID=$(central_container)
  fi
  local hosts ms dev h first
  hosts=$(cfg remote-hosts)
  ms=$(cfg get delay_ms)
  if [ -z "$hosts" ]; then
    [ "$action" = quiet-off ] || say "no station runs on a machine other than central's: nothing to delay"
    return 0
  fi
  set -- $hosts; first=$1
  dev=$(delay_dev "$first")
  [ -n "$dev" ] || die "cannot find the interface of the central container towards $first"
  case "$action" in
    on)
      delay_off_dev "$dev"
      central_exec tc qdisc add dev "$dev" root handle 1: prio bands 4 \
          priomap 1 2 2 2 1 2 0 0 1 1 1 1 1 1 1 1 ||
        die "tc failed in the central container (needs cap NET_ADMIN, see docker-compose.yml)"
      central_exec tc qdisc add dev "$dev" parent 1:4 handle 40: netem delay "${ms}ms"
      for h in $hosts; do
        central_exec tc filter add dev "$dev" parent 1: protocol ip prio 1 u32 \
            match ip dst "$h/32" flowid 1:4
      done
      say "delay ON: ${ms} ms on packets from the central container ($dev) to $hosts"
      ;;
    off)
      if [ "$(delay_state "$dev")" = on ]; then
        delay_off_dev "$dev"
        say "delay OFF: removed the ${ms} ms qdisc from the central container ($dev)"
      else
        delay_off_dev "$dev"
        say "delay OFF: it was already off (no netem qdisc on the central container, $dev)"
      fi
      ;;
    quiet-off)
      if [ "$(delay_state "$dev" 2>/dev/null)" = on ]; then
        delay_off_dev "$dev" 2>/dev/null && say "delay OFF: removed the qdisc from the central container"
      fi
      return 0
      ;;
    status)
      echo "delay: $(delay_state "$dev") (configured delay_ms = $ms; delayed destinations: $hosts)"
      echo "central container ($CENTRAL_CID) tc on $dev:"
      central_exec tc qdisc show dev "$dev" | sed 's/^/  /'
      central_exec tc filter show dev "$dev" | sed 's/^/  /'
      delay_probe
      ;;
  esac
}

# make bench (plan 6): prepare; delay off, measure; delay on, measure; delay off; finish.
# The delay is always switched off again, also when a step fails or the run is interrupted.
cmd_bench() {
  local m
  m=$(cfg station-machine central)
  if ! is_local "$m"; then ssh_run "$m" "scripts/ridb.sh bench"; return; fi
  mkdir -p results
  trap 'say "bench: switching the delay off"; cmd_delay off >/dev/null 2>&1 || true' EXIT INT TERM
  say "bench 1/5: prepare (Q3 parameters, EXPLAIN, N1 N2 N4 N5)"
  cmd_tools python -m ridb.bench prepare
  say "bench 2/5: delay OFF, measure"
  cmd_delay off
  cmd_delay status > results/.bench/delay-probe-off.txt
  sed -n '1p;/probe:/,$p' results/.bench/delay-probe-off.txt
  cmd_tools python -m ridb.bench run --mode off
  say "bench 3/5: delay ON, measure"
  cmd_delay on
  cmd_delay status > results/.bench/delay-probe-on.txt
  sed -n '1p;/probe:/,$p' results/.bench/delay-probe-on.txt
  cmd_tools python -m ridb.bench run --mode on
  say "bench 4/5: delay OFF again"
  cmd_delay off
  trap - EXIT INT TERM
  say "bench 5/5: results"
  cmd_tools python -m ridb.bench finish
}

# ---------------------------------------------------------------- entry UI and dashboard (plan 5)
# make entry / make dash: (re)create the app container on the apps machine (always central's
# machine), so it runs the current code, then wait until it answers HTTP on the machine's LAN
# address and published port - the URL another device on the LAN uses.
cmd_app() {
  local svc=${1:-}
  case "$svc" in entry|dash) ;; *) die "usage: ridb.sh app entry|dash" ;; esac
  local m url i
  m=$(cfg apps-machine)
  if ! is_local "$m"; then ssh_run "$m" "scripts/ridb.sh app $svc"; return; fi
  url=$(cfg app-url "$svc")
  compose_local "$m" --profile tools build tools >/dev/null
  compose_local "$m" --profile apps up -d --no-build --force-recreate "$svc"
  i=0
  while [ $i -lt 60 ]; do
    if "$PY" -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=2).read()' \
        "${url}healthz" >/dev/null 2>&1; then
      say "$svc ready: $url (machine $m)"
      echo "$svc: $url"
      return 0
    fi
    i=$((i + 1)); sleep 0.5
  done
  compose_local "$m" --profile apps logs --tail 30 "$svc" >&2 || true
  die "$svc did not answer on ${url}healthz within 30 s (logs above)"
}

cmd_tools() {
  local m
  m=$(self_machine)
  compose_local "$m" --profile tools run --rm -T tools "$@"
}

# Copy this checkout to MACHINE. Keeps the remote's own .deploy/ (except self), data/, results/.
# The archive is unpacked into .deploy/sync.new first; then each top-level entry it contains
# replaces the remote one as a whole, so a file deleted or renamed here does not linger there
# (inside ridb/, scripts/, sql/, ...). Excluded paths are never in the archive, so never touched.
cmd_sync() {
  local m=${1:-} cfgfile=${2:-$DEPLOY}
  [ -n "$m" ] || die "usage: ridb.sh sync MACHINE [CONFIG]"
  cfg check-machine "$m"
  is_local "$m" && { say "machine $m is this device: nothing to sync"; return; }
  case "$cfgfile" in /*) ;; *) cfgfile="$ROOT/$cfgfile" ;; esac
  ensure_env
  local target dir
  target=$(cfg ssh "$m")
  dir=$(cfg dir "$m")
  say "sync -> machine $m ($target:$dir)"
  # COPYFILE_DISABLE: no ._ files from a macOS control device
  COPYFILE_DISABLE=1 tar -czf - --exclude=./.git --exclude=./data --exclude=./results \
      --exclude=./.deploy --exclude=./deploy.toml --exclude='__pycache__' --exclude='*.pyc' \
      --exclude=./datagen/de05_insurance/output . |
    ssh_to "$m" "mkdir -p $dir/.deploy && cd $dir && rm -rf .deploy/sync.new && mkdir .deploy/sync.new &&
      tar -xzf - -C .deploy/sync.new && cd .deploy/sync.new &&
      for e in * .[!.]*; do [ -e \"\$e\" ] || continue; rm -rf \"../../\$e\"; mv \"\$e\" ../../; done &&
      cd ../.. && rmdir .deploy/sync.new"
  ssh_to "$m" "cat > $dir/deploy.toml" < "$cfgfile"
  echo "$m" | ssh_to "$m" "cat > $dir/.deploy/self"
  ssh_to "$m" "cd $dir && python3 ridb/config.py self" >/dev/null ||
    die "machine $m: resolver failed on the synced copy"
}

cmd_preflight() {
  local m=${1:-}
  cfg check-machine "$m"
  local ports="" s
  for s in $(cfg services "$m"); do set -- $(station_addr "$s"); ports="$ports $2"; done
  if [ "$(cfg apps-machine)" = "$m" ]; then
    ports="$ports $(cfg get ports | "$PY" -c 'import ast,sys; d=ast.literal_eval(sys.stdin.read()); print(d["entry"], d["dash"])')"
  fi
  if is_local "$m"; then
    bash scripts/preflight.sh "$m" $ports
  else
    local target err how
    target=$(cfg ssh "$m")
    cfg ssh-argv "$m" >/dev/null || die "machine $m: preflight failed (identity_file, see above)"
    how="'$target'$(cfg ssh-argv "$m" | awk 'p=="-i"{printf " with key %s", $0} p=="-p"{printf " port %s", $0} {p=$0}')"
    if ! err=$(ssh_to "$m" true 2>&1 </dev/null); then
      err=$(echo "$err" | tail -n 3 | tr '\n' ' ')
      case "$err" in
        *"Host key verification failed"*)
          die "machine $m: SSH to $how: the host key of $target is not in ~/.ssh/known_hosts. Log in once by hand to accept it, then rerun. (ssh said: $err)" ;;
        *)
          die "machine $m: cannot SSH to $how in batch mode (no password prompts). Check ssh / identity_file / ssh_port in the config and that the public key is in the remote ~/.ssh/authorized_keys. ssh said: $err" ;;
      esac
    fi
    # shellcheck disable=SC2086
    ssh_to "$m" bash -s -- "$m" $ports < scripts/preflight.sh
  fi
}

main() {
  local cmd=${1:-help}
  [ $# -gt 0 ] && shift
  # These commands never read input. Their docker and ssh children would still drain the
  # terminal (lines pasted ahead for the next command), so stdin is closed for them.
  # sql, tools, compose, on, on-central keep stdin: they may be fed SQL or a script.
  case "$cmd" in
    up|down|reset|stop|start|wait|ps|ping|probe|delay|bench|app|sync|preflight|self) exec </dev/null ;;
  esac
  case "$cmd" in
    up)         cmd_up "${1:-}" ;;
    down)       cmd_down "${1:-}" ;;
    reset)      cmd_down "${1:-}" --volumes ;;
    stop|start) station_cmd "$cmd" "${1:-}" ;;
    wait)       cmd_wait "$@" ;;
    ps)         cmd_ps "${1:-}" ;;
    ping)       cmd_ping ;;
    probe)      cmd_probe ;;
    delay)      cmd_delay "${1:-status}" ;;
    bench)      cmd_bench ;;
    app)        cmd_app "${1:-}" ;;
    sql)        cmd_sql "$@" ;;
    compose)    m=$1; shift; compose_local "$m" "$@" ;;
    tools)      cmd_tools "$@" ;;
    on)         m=$1; shift; on_machine "$m" "$@" ;;
    on-central) on_machine "$(cfg station-machine central)" "$@" ;;
    sync)       cmd_sync "$@" ;;
    preflight)  cmd_preflight "${1:-}" ;;
    self)       self_machine ;;
    help|-h|--help) sed -n '2,/^set -eu/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//' ;;
    *) die "unknown command '$cmd' (try: scripts/ridb.sh help)" ;;
  esac
}

main "$@"
