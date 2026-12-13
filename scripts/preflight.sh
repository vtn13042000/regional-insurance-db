#!/usr/bin/env bash
# preflight.sh MACHINE PORT...   (bash >= 3.2; runs locally or as `ssh host bash -s -- ...`)
# Checks docker, docker compose, make, python3, and that each PORT is free or already
# published by one of this project's containers (ridb-*). Needs no checkout on the machine.
m=$1; shift
fail=0
ok()  { echo "preflight $m: ok    $*"; }
bad() { echo "preflight $m: FAIL  $*" >&2; fail=1; }

command -v docker >/dev/null 2>&1 && ok "docker $(docker version --format '{{.Server.Version}}' 2>/dev/null)" \
  || bad "docker not found or daemon not reachable"
if docker compose version >/dev/null 2>&1; then ok "$(docker compose version | head -n 1)"
else bad "'docker compose' (v2 plugin) not found"; fi
command -v make >/dev/null 2>&1 && ok "make" || bad "make not found"
if command -v python3 >/dev/null 2>&1; then
  if python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then ok "$(python3 --version 2>&1)"
  else bad "python3 >= 3.8 required, found $(python3 --version 2>&1)"; fi
else bad "python3 not found"; fi
command -v tar >/dev/null 2>&1 || bad "tar not found"

listening() {   # is anything listening on TCP port $1 ?
  if command -v ss >/dev/null 2>&1; then
    ss -ltnH 2>/dev/null | awk '{print $4}' | grep -Eq "[:.]$1\$"
  elif command -v lsof >/dev/null 2>&1; then
    lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1
  else
    netstat -an 2>/dev/null | grep -i listen | grep -Eq "[:.]$1[[:space:]]"
  fi
}

owned=$(docker ps --format '{{.Names}} {{.Ports}}' 2>/dev/null)
for p in "$@"; do
  if listening "$p"; then
    who=$(echo "$owned" | grep -E "[:.]$p->" | awk '{print $1}' | head -n 1)
    case "$who" in
      ridb-*) ok "port $p in use by this project ($who)" ;;
      "")     bad "port $p is already in use by another program; change it in [ports] of deploy.toml" ;;
      *)      bad "port $p is used by container $who (not ours); change it in [ports] of deploy.toml" ;;
    esac
  else
    ok "port $p free"
  fi
done
exit $fail
