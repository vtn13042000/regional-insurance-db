#!/usr/bin/env bash
# ./build.sh <config.toml> [--size mini|lab] [--skip-sync] [--reset]
#
# From any device that can SSH to every machine in the config (or from machine 1 itself):
#   1. resolve and print the placement; stop on any config error before touching a machine
#   2. preflight every machine: SSH, docker compose, make, python3, ports free or ours
#   3. sync this checkout to each remote machine (tar over SSH), write the config there as
#      deploy.toml and the machine's own name in .deploy/self
#   4. `make up MACHINE=<m>` on each machine, waiting for a real SELECT 1 on every station;
#      then a transport check: SELECT 1 from central to every station, and the FDW probe
#   5. on central's machine: make data load link check   (only the targets implemented so far)
#      Rerun: if `make loaded` says a complete load of the requested size is already in place
#      (same load stamp on the reference and the 3 stations), data and load are skipped and the
#      data is kept; link and check still run. If only data/<size>/ (the generator's CSV
#      files) is missing, `make data` regenerates it and load is still skipped. If the stamps
#      cannot be read (a database does not answer), the build stops rather than reload.
#      A missing, partial or mixed load, or another size, loads as usual. `make load` by hand
#      always reloads from empty.
#   6. make entry dash, print URLs and the station map    (only if implemented)
#
# Data is kept across runs. --reset deletes every station's volume first (asks nothing),
# so the data is generated and loaded again.
# bash >= 3.2.
set -eu
exec </dev/null     # the build asks nothing; do not let docker/ssh drain a terminal's typed-ahead lines

usage() { sed -n '2p' "$0" | sed 's/^# //'; exit 2; }

CONFIG="" SIZE_OPT="" SKIP_SYNC=0 RESET=0
while [ $# -gt 0 ]; do
  case "$1" in
    --size)       [ $# -ge 2 ] || usage; SIZE_OPT=$2; shift 2 ;;
    --size=*)     SIZE_OPT=${1#--size=}; shift ;;
    --skip-sync)  SKIP_SYNC=1; shift ;;
    --reset)      RESET=1; shift ;;
    -h|--help)    usage ;;
    -*)           echo "build.sh: unknown option $1" >&2; usage ;;
    *)            [ -z "$CONFIG" ] || usage; CONFIG=$1; shift ;;
  esac
done
[ -n "$CONFIG" ] || usage
case "$SIZE_OPT" in ""|mini|lab) ;; *) echo "build.sh: --size must be mini or lab" >&2; exit 2 ;; esac
[ -f "$CONFIG" ] || { echo "build.sh: config file not found: $CONFIG" >&2; exit 2; }
CONFIG=$(cd "$(dirname "$CONFIG")" && pwd)/$(basename "$CONFIG")

ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT"
export DEPLOY="$CONFIG"
RIDB=scripts/ridb.sh
T0=$(date +%s)
step() { echo; echo "=== [$(( $(date +%s) - T0 ))s] $*"; }
cfg() { python3 ridb/config.py "$@"; }

step "1/6 resolve $CONFIG"
cfg describe
MACHINES=$(cfg machines)
CENTRAL_M=$(cfg station-machine central)
[ -n "$SIZE_OPT" ] && export SIZE="$SIZE_OPT"
echo "dataset size: ${SIZE:-$(cfg get size)}"
if ! SELF=$(cfg self 2>/dev/null); then SELF=""; fi
echo "control device: ${SELF:+machine }${SELF:-not one of the machines}"

if [ ! -f .env ]; then cp .env.example .env; echo "created .env from .env.example"; fi

step "2/6 preflight"
for m in $MACHINES; do $RIDB preflight "$m"; done

step "3/6 sync"
if [ "$SKIP_SYNC" = 1 ]; then
  echo "skipped (--skip-sync)"
else
  for m in $MACHINES; do
    if [ "$m" = "$SELF" ]; then echo "machine $m: this device, no sync"; continue; fi
    $RIDB sync "$m" "$CONFIG"
  done
fi

step "4/6 start stations"
if [ "$RESET" = 1 ]; then
  echo "--reset: deleting containers and data volumes on every machine"
  for m in $MACHINES; do $RIDB reset "$m"; done
fi
for m in $MACHINES; do $RIDB up "$m"; done
echo
$RIDB ping
$RIDB probe

# run a make target on central's machine if it is implemented, else record it as skipped
SKIPPED=""
run_target() {
  local t=$1
  if make -s --no-print-directory implemented T="$t" 2>/dev/null; then
    echo "--- make $t (on machine $CENTRAL_M)"
    $RIDB on-central make --no-print-directory "$t" ${SIZE:+SIZE=$SIZE}
  else
    SKIPPED="$SKIPPED $t"
    echo "--- make $t: not implemented yet, skipped"
  fi
}

step "5/6 data, load, link, check"
# keep a complete load of the requested size (TEAM.md "rerun behaviour"); `make loaded`
# prints one line on stdout ("loaded: ..." or "not loaded: <reason>") and exits 0/1
LOADED=""
if [ "$RESET" = 0 ] && make -s --no-print-directory implemented T=loaded 2>/dev/null; then
  if LOADED=$($RIDB on-central make --no-print-directory loaded ${SIZE:+SIZE=$SIZE} 2>/dev/null); then
    echo "--- make data, make load: SKIPPED, data kept (${LOADED#loaded: }). Force a reload with" \
         "'make load SIZE=${SIZE:-$(cfg get size)}' or './build.sh <config> --reset'."
    for t in link check; do run_target "$t"; done
  else
    case "$LOADED" in
      *"data/"*"/ is missing"*)
        # the 4 databases hold the same complete load of this size; only the generator's CSV
        # files are gone (make check reads summary.json from them). The generator is
        # deterministic: regenerate the files, keep the databases.
        echo "--- ${LOADED#not loaded: }, but the databases hold a complete load: make data only," \
             "make load SKIPPED, data kept"
        for t in data link check; do run_target "$t"; done
        ;;
      *"cannot read the load stamps"*)
        echo "build.sh: ${LOADED#not loaded: }" >&2
        echo "build.sh: stopping instead of reloading (that would delete rows added since the load)." \
             "Check the stations (make ping), then rerun; './build.sh <config> --reset' reloads from empty." >&2
        exit 1
        ;;
      *)
        echo "--- ${LOADED:-not loaded: make loaded failed}: loading"
        LOADED=""
        ;;
    esac
  fi
fi
if [ -z "$LOADED" ]; then
  for t in data load link check; do run_target "$t"; done
fi

step "6/6 entry UI and dashboard"
for t in entry dash; do run_target "$t"; done

step "done in $(( $(date +%s) - T0 ))s"
cfg describe 2>/dev/null       # warnings were already printed at step 1
APPS_HOST=$(cfg host "$(cfg apps-machine)")
PORTS=$(cfg get ports)
port_of() { echo "$PORTS" | python3 -c 'import ast,sys; print(ast.literal_eval(sys.stdin.read())[sys.argv[1]])' "$1"; }
case " $SKIPPED " in *" entry "*) ;; *) echo "entry UI : http://$APPS_HOST:$(port_of entry)/" ;; esac
case " $SKIPPED " in *" dash "*)  ;; *) echo "dashboard: http://$APPS_HOST:$(port_of dash)/" ;; esac
if [ -n "$SKIPPED" ]; then
  echo "skipped (not implemented yet):$SKIPPED"
fi
