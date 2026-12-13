#!/usr/bin/env bash
# outage_test.sh [STATION]   (default south; run on central's machine after `make probe`)
#
# Keeps ONE psql session open to central (LAN address) and, in that same session:
#   1. reads ridb_probe.whoami_<STATION> through postgres_fdw         -> must succeed
#   2. make stop STATION=<STATION>; same query                        -> must fail; time it
#   3. make start STATION=<STATION>; same query (no make probe/link)  -> must succeed
# pg_backend_pid() is printed each time to show it is the same session. bash >= 3.2.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
ST=${1:-south}
case "$ST" in north|south) ;; *) echo "usage: $0 [north|south]" >&2; exit 2 ;; esac
cfg() { python3 ridb/config.py "$@"; }
set -- $(cfg station-addr central); CH=$1; CP=$2
PW=$(sed -n 's/^PGPASSWORD=//p' .env | head -n 1)
now() { python3 -c 'import time; print("%.3f" % time.time())'; }

D=$(mktemp -d "${TMPDIR:-/tmp}/ridb-outage.XXXXXX")
mkfifo "$D/in"
docker run --rm -i --network host -e PGPASSWORD="$PW" ridb-station:18 \
  psql -h "$CH" -p "$CP" -U postgres -d insurance -X -P pager=off < "$D/in" > "$D/out" 2>&1 &
PSQL_PID=$!
exec 3> "$D/in"
cleanup() { exec 3>&- 2>/dev/null || true; wait "$PSQL_PID" 2>/dev/null || true; rm -rf "$D"; }
trap cleanup EXIT

N=0
# send QUERY to the open session, wait for its end marker, print its output and elapsed time
ask() {
  N=$((N + 1))
  local mark="__done_${N}__" t0 t1 i=0 start
  start=$(wc -l < "$D/out")
  t0=$(now)
  printf '%s\n\\echo %s\n' "$1" "$mark" >&3
  until grep -q "^$mark\$" "$D/out"; do
    sleep 0.05; i=$((i + 1))
    [ $i -lt 1200 ] || { echo "no answer after 60s" >&2; exit 1; }
  done
  t1=$(now)
  sed -n "$((start + 1)),\$p" "$D/out" | grep -v "^$mark\$" | sed 's/^/    | /'
  ELAPSED=$(python3 -c "print('%.3f' % ($t1 - $t0))")
  LAST=$(sed -n "$((start + 1)),\$p" "$D/out")
}

Q="SELECT pg_backend_pid() AS central_pid, station, machine, lan_addr, container_id, sysid FROM ridb_probe.whoami_$ST;"
FAIL=0

echo "== 1. one open session to central $CH:$CP, query through FDW"
ask "$Q"
echo "    -> ${ELAPSED}s"
case "$LAST" in *"(1 row)"*) echo "    OK";; *) echo "    UNEXPECTED: query should succeed"; FAIL=1;; esac

echo "== 2. make stop STATION=$ST"
make --no-print-directory stop STATION="$ST"
ask "$Q"
echo "    -> failed after ${ELAPSED}s"
case "$LAST" in *ERROR*) echo "    OK (failed as expected)";; *) echo "    UNEXPECTED: query should fail"; FAIL=1;; esac
ask "SELECT pg_backend_pid() AS central_pid;"
echo "    (session still open)"

echo "== 3. make start STATION=$ST (no make probe / make link)"
make --no-print-directory start STATION="$ST"
ask "$Q"
echo "    -> ${ELAPSED}s"
case "$LAST" in *"(1 row)"*) echo "    OK (recovered on the same session)";; *) echo "    UNEXPECTED: query should succeed"; FAIL=1;; esac

[ $FAIL = 0 ] && echo "OUTAGE TEST PASSED" || { echo "OUTAGE TEST FAILED"; exit 1; }
