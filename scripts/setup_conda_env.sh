#!/usr/bin/env bash
# bash scripts/setup_conda_env.sh [env-name]        (default env-name: ridb)
#
# Creates (or updates) the conda environment for the CONTROL DEVICE: the computer where you
# type ./build.sh, make ... and python3 scripts/demo.py. Run it from anywhere; it finds the
# repository from its own location. Safe to run again: an existing environment of that name is
# updated, not rebuilt: python is set to 3.10 and make is added, its other packages are kept
# (conda may swap them for python 3.10 builds). To leave an environment of yours alone, pass
# another name.
#
# What the environment provides (environment.yml, channel conda-forge):
#   python 3.10   the host-side scripts use the standard library only
#   make          every project command is a make target
# What conda does NOT provide; this script only checks it and prints a table:
#   docker, docker compose   system software, needed on every machine that hosts a station
#   ssh (OpenSSH client)     to reach the other machines
#   tar, bash                on every Linux and macOS already
# The environment is a convenience: a system python3 >= 3.8 and make do the same job.
#
# Needs conda, mamba or micromamba already installed (it does not install them, no sudo).
# Works without `conda init`: it calls the conda program directly. To choose the program,
# set RIDB_CONDA=/path/to/conda|mamba|micromamba.
# Linux x86_64 and macOS arm64 (conda-forge has both); bash >= 3.2.
#
# Exit status: 0 the environment is ready and its self-check passed (missing Docker or ssh is
# a warning, not a failure); 1 no conda found, or the environment could not be made or failed
# its self-check; 2 usage.
set -u

ROOT=$(cd "$(dirname "$0")/.." && pwd)
ENV_FILE="$ROOT/environment.yml"
NAME=${1:-ridb}

case "$NAME" in
  -h|--help) sed -n '2,/^set -u/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
esac
if [ $# -gt 1 ] || ! printf '%s' "$NAME" | grep -Eq '^[A-Za-z0-9_][A-Za-z0-9_.-]*$' || [ "$NAME" = base ]; then
  echo "usage: bash scripts/setup_conda_env.sh [env-name]   (letters, digits, _ . - ; not 'base')" >&2
  exit 2
fi
[ -f "$ENV_FILE" ] || { echo "setup_conda_env: $ENV_FILE is missing (run this from a full checkout)" >&2; exit 1; }

say()  { echo "setup_conda_env: $*"; }
fail() { echo "setup_conda_env: ERROR: $*" >&2; exit 1; }

# ------------------------------------------------------------------ 1. find conda
TOOL="" KIND=""
use_tool() {   # use_tool PATH: accept an executable named conda, mamba or micromamba
  [ -n "$1" ] && [ -f "$1" ] && [ -x "$1" ] || return 1
  case "$(basename "$1")" in
    conda|mamba|micromamba) TOOL=$1; KIND=$(basename "$1"); return 0 ;;
  esac
  return 1
}
find_tool() {
  local t p d
  if [ -n "${RIDB_CONDA:-}" ]; then
    use_tool "$RIDB_CONDA" && return 0
    fail "RIDB_CONDA=$RIDB_CONDA is not an executable named conda, mamba or micromamba"
  fi
  for t in conda mamba micromamba; do                 # on PATH
    p=$(command -v "$t" 2>/dev/null) || continue
    use_tool "$p" && return 0
  done
  use_tool "${CONDA_EXE:-}" && return 0               # exported by a shell that ran `conda init`
  use_tool "${MAMBA_EXE:-}" && return 0
  for d in "$HOME/miniforge3" "$HOME/mambaforge" "$HOME/miniconda3" "$HOME/anaconda3" \
           "$HOME/opt/miniconda3" /opt/conda /opt/miniforge3 /opt/miniconda3 /opt/anaconda3 \
           /opt/homebrew/Caskroom/miniforge/base /opt/homebrew/Caskroom/miniconda/base \
           /usr/local/Caskroom/miniforge/base /usr/local/Caskroom/miniconda/base; do
    use_tool "$d/bin/conda" && return 0               # usual install folders, not on PATH
  done
  for p in "$HOME/.local/bin/micromamba" "$HOME/bin/micromamba" "$HOME/micromamba/bin/micromamba" \
           /opt/homebrew/bin/micromamba /usr/local/bin/micromamba; do
    use_tool "$p" && return 0
  done
  return 1
}

if ! find_tool; then
  cat >&2 <<EOF
setup_conda_env: ERROR: no conda, mamba or micromamba found (PATH, \$CONDA_EXE, \$MAMBA_EXE and
the usual install folders were searched). This script does not install conda itself.

Install Miniforge (official conda-forge installer, no sudo, into your home folder):
  curl -L -O "https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-\$(uname)-\$(uname -m).sh"
  bash "Miniforge3-\$(uname)-\$(uname -m).sh"
  (details: https://conda-forge.org/download/)
then run this script again. If conda is installed somewhere unusual:
  RIDB_CONDA=/path/to/bin/conda bash scripts/setup_conda_env.sh

Or skip conda: the project needs only python3 >= 3.8 and make on this device
(check: python3 --version; make --version).
EOF
  exit 1
fi
say "using $KIND: $TOOL ($("$TOOL" --version 2>&1 | head -n 1))"
say "platform: $(uname -s) $(uname -m); repository: $ROOT"

# ------------------------------------------------------------------ 2. create or update
# Path of the environment called NAME, from `<tool> env list`: the row whose first column is
# NAME (the name the tool itself resolves with -n, wherever its envs folder is); the path is
# everything from the first "/". Same table for conda, mamba and micromamba. Empty if none.
env_prefix() {
  "$TOOL" env list 2>/dev/null | awk -v n="$NAME" '$1 == n' |
    sed -n 's|^[^/]*\(/.*\)$|\1|p' | sed 's/[[:space:]]*$//' | head -n 1
}

CONDA_ALWAYS_YES=true; export CONDA_ALWAYS_YES        # never stop at a y/n prompt
PREFIX=$(env_prefix)
if [ -z "$PREFIX" ]; then
  say "creating environment '$NAME' from environment.yml"
  case "$KIND" in
    micromamba) "$TOOL" create -y -n "$NAME" -f "$ENV_FILE" ;;
    *)          "$TOOL" env create -n "$NAME" -f "$ENV_FILE" ;;
  esac || fail "'$KIND' could not create the environment '$NAME' (its messages are above)"
else
  say "environment '$NAME' exists ($PREFIX): updating it from environment.yml"
  say "(python is set to 3.10 and make is added; its other packages stay, possibly in another version)"
  case "$KIND" in
    micromamba) "$TOOL" install -y -n "$NAME" -f "$ENV_FILE" ;;
    *)          "$TOOL" env update -n "$NAME" -f "$ENV_FILE" ;;
  esac || fail "'$KIND' could not update the environment '$NAME' (its messages are above)"
fi
PREFIX=$(env_prefix)
[ -n "$PREFIX" ] && [ -d "$PREFIX" ] || fail "environment '$NAME' is not in '$KIND env list' after creating it"

# ------------------------------------------------------------------ 3. self-check in the env
# The env's bin folder first on PATH: this is what `conda activate` does for python and make.
echo
say "self-check inside '$NAME' ($PREFIX)"
BAD=0
ok()  { printf '  ok    %s\n' "$*"; }
bad() { printf '  FAIL  %s\n' "$*"; BAD=1; }
(
  PATH="$PREFIX/bin:$PATH"; export PATH
  PYTHONDONTWRITEBYTECODE=1; export PYTHONDONTWRITEBYTECODE
  unset DEPLOY MAKEFLAGS MAKELEVEL
  cd "$ROOT" || exit 1

  py=$(command -v python3 2>/dev/null)
  if [ "$py" = "$PREFIX/bin/python3" ] && python3 -c 'import sys; sys.exit(sys.version_info < (3, 8))'; then
    ok "python3 is the environment's: $(python3 --version 2>&1) (>= 3.8 needed)"
  else
    bad "python3 is not the environment's or is older than 3.8 (found: ${py:-none})"
  fi

  mk=$(command -v make 2>/dev/null)
  if [ "$mk" = "$PREFIX/bin/make" ] && out=$(make -n all 2>&1); then
    ok "make is the environment's: $(make --version 2>&1 | head -n 1); 'make -n all' prints: $out"
  else
    bad "make is not the environment's, or 'make -n all' failed (found: ${mk:-none}) ${out:-}"
  fi

  if out=$(python3 ridb/config.py --deploy "$ROOT/config/deploy.k2.example.toml" describe 2>&1); then
    ok "ridb/config.py resolves config/deploy.k2.example.toml: $(echo "$out" | head -n 1)"
  else
    bad "ridb/config.py could not resolve config/deploy.k2.example.toml: $out"
  fi

  # tests/config/run.sh always exits 0; its lines are "--- <file>  exit=<n>":
  # every bad_* config must be rejected (exit=2), every ok_* must resolve (exit=0).
  # One file depends on the device: bad_loopback_hostname.toml names the test machine's own
  # hostname, which is a loopback name only on that machine; elsewhere it resolves (exit=0).
  out=$(bash tests/config/run.sh python3 2>&1)
  nbad=$(echo "$out" | grep -c '^--- bad_.*exit=2$')
  nok=$(echo "$out" | grep -c '^--- ok_.*exit=0$')
  wrong=$(echo "$out" | grep '^--- ' | grep -v -e '^--- bad_.*exit=2$' -e '^--- ok_.*exit=0$' \
          -e '^--- bad_loopback_hostname\.toml  exit=0$')
  note=""
  if echo "$out" | grep -q '^--- bad_loopback_hostname\.toml  exit=0$'; then
    note="; bad_loopback_hostname.toml resolved, as expected away from the group's test machine"
  fi
  if [ -z "$wrong" ] && [ "$nbad" -gt 0 ] && [ "$nok" -gt 0 ]; then
    ok "tests/config/run.sh: $nbad bad_* configs rejected, $nok ok_* configs resolved$note"
  else
    bad "tests/config/run.sh: unexpected results (want bad_* exit=2, ok_* exit=0):"
    # shellcheck disable=SC2001
    echo "$wrong" | sed 's/^/          /'
  fi
  exit $BAD
) || BAD=1

# ------------------------------------------------------------------ 4. what conda cannot provide
echo
say "system software that conda does not provide (checked on this device, nothing installed)"
WARN=0
row() { printf '  %-15s %-8s %s\n' "$1" "$2" "$3"; }
row "program" "status" "version, or what to do"
row "-------" "------" "----------------------"
if command -v docker >/dev/null 2>&1; then
  v=$(docker --version 2>&1 | head -n 1)
  if sv=$(docker version --format '{{.Server.Version}}' 2>/dev/null) && [ -n "$sv" ]; then
    row docker found "$v; daemon $sv answers"
  else
    row docker PROBLEM "$v, but the daemon does not answer: start Docker, or add this user to the 'docker' group"
    WARN=1
  fi
  if v=$(docker compose version 2>/dev/null | head -n 1) && [ -n "$v" ]; then
    row "docker compose" found "$v"
  else
    row "docker compose" MISSING "install the Compose v2 plugin: https://docs.docker.com/compose/install/"
    WARN=1
  fi
else
  row docker MISSING "install Docker Engine (Linux) or Docker Desktop (macOS): https://docs.docker.com/engine/install/"
  row "docker compose" MISSING "comes with Docker Desktop; on Linux install the Compose v2 plugin"
  WARN=1
fi
if command -v ssh >/dev/null 2>&1; then
  row ssh found "$(ssh -V 2>&1 | head -n 1)"
else
  row ssh MISSING "install the OpenSSH client (Debian/Ubuntu: openssh-client; macOS has it)"
  WARN=1
fi
if command -v tar >/dev/null 2>&1; then
  row tar found "$(tar --version 2>&1 | head -n 1)"
else
  row tar MISSING "install tar (Debian/Ubuntu: tar)"
  WARN=1
fi
row bash found "${BASH_VERSION:-unknown} (>= 3.2 needed)"
if [ $WARN = 1 ]; then
  cat <<EOF

  WARNING: something above is missing on this device.
  - Docker and Docker Compose are needed on every machine that hosts a station (each machine in
    deploy.toml; build.sh's preflight checks them there). If this device is itself one of those
    machines (ssh = "local"), install Docker here.
  - If this device only controls and every machine in deploy.toml is reached over SSH, the code
    forwards every Docker command over SSH and needs here only bash, python3, make, tar and
    ssh. That layout was never run by the group: UNVERIFIED. scripts/ridb.sh sql (the raw-SQL
    lines of docs/DEMO_NOTE.md) does need Docker on this device.
  - ssh and tar are always needed here to reach and sync the other machines.
EOF
fi

# ------------------------------------------------------------------ 5. result, next commands
echo
if [ $BAD != 0 ]; then
  fail "the environment '$NAME' failed its self-check (see FAIL above)"
fi
say "environment '$NAME' is ready."
echo
echo "Next, in your own shell, from the repository root ($ROOT):"
case "$KIND" in
  micromamba)
    echo "  micromamba activate $NAME"
    echo "  ./build.sh deploy.toml"
    echo "If 'micromamba activate' is not set up in your shell, run this line first (in zsh: --shell zsh):"
    echo "  eval \"\$(\"$TOOL\" shell hook --shell bash)\""
    ;;
  *)
    BASE=$("$TOOL" info --base 2>/dev/null | tail -n 1)
    [ -n "$BASE" ] && [ -d "$BASE" ] || BASE=$(dirname "$(dirname "$PREFIX")")
    echo "  conda activate $NAME"
    echo "  ./build.sh deploy.toml"
    if [ -f "$BASE/etc/profile.d/conda.sh" ]; then
      echo "If 'conda activate' is not set up in your shell (no 'conda init' yet), run this line first:"
      echo "  source \"$BASE/etc/profile.d/conda.sh\""
    fi
    ;;
esac
echo "Without activating at all, this also works:  PATH=\"$PREFIX/bin:\$PATH\" ./build.sh deploy.toml"
exit 0
