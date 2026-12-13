#!/usr/bin/env python3
"""Deployment config resolver. Standard library only, Python >= 3.8.

Used on the host (by build.sh / scripts/ridb.sh) and inside the tools container.

deploy.toml lists k >= 2 machines. Station placement is derived from k unless a
[placement] table overrides it:

    k = 2 : central + north + reference on machine 1, south on machine 2
    k = 3 : central + reference on machine 1, north on machine 2, south on machine 3
    k >= 4: as k = 3, reference on machine 4, further machines unused
"""
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIONS = ["north", "central", "south"]          # order fixes the key offset 0,1,2
DB_SERVICES = STATIONS + ["reference"]
DEFAULT_PORTS = {"central": 5433, "north": 5434, "south": 5435, "reference": 5436,
                 "entry": 8001, "dash": 8002}
FRAGMENTED = ["policyholder", "policy", "claim", "claim_motor", "claim_motor_part",
              "claim_health", "claim_health_item", "claim_property"]
CATALOGS = ["plan", "office"]
LOAD_ORDER = CATALOGS + FRAGMENTED
PKS = {"plan": ["plan_code"], "office": ["office_id"], "policyholder": ["holder_id"],
       "policy": ["policy_id"], "claim": ["claim_id"], "claim_motor": ["claim_id"],
       "claim_motor_part": ["claim_id", "part"], "claim_health": ["claim_id"],
       "claim_health_item": ["claim_id", "code"], "claim_property": ["claim_id"]}


class ConfigError(Exception):
    pass


def _mini_toml(text):
    """Subset parser for Python < 3.11: [a.b] tables, strings, ints, floats, booleans."""
    root = {}
    cur = root
    seen_tables = set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^\[([A-Za-z0-9_.\-]+)\]\s*(#.*)?$", line)
        if m:
            if m.group(1) in seen_tables:
                raise ConfigError("line %d: table [%s] defined twice" % (n, m.group(1)))
            seen_tables.add(m.group(1))
            cur = root
            for part in m.group(1).split("."):
                cur = cur.setdefault(part, {})
            continue
        m = re.match(r"^([A-Za-z0-9_\-]+)\s*=\s*(.+)$", line)
        if not m:
            raise ConfigError("line %d: cannot parse %r" % (n, raw))
        key, val = m.group(1), m.group(2).strip()
        if key in cur:
            raise ConfigError("line %d: key %r defined twice" % (n, key))
        if val[0] in "\"'":
            end = val.find(val[0], 1)
            if end < 0:
                raise ConfigError("line %d: unterminated string" % n)
            cur[key] = val[1:end]
            rest = val[end + 1:].strip()
            if rest and not rest.startswith("#"):
                raise ConfigError("line %d: unexpected text after string: %r" % (n, rest))
        else:
            val = val.split("#", 1)[0].strip()
            if val in ("true", "false"):
                cur[key] = val == "true"
            else:
                try:
                    cur[key] = int(val)
                except ValueError:
                    try:
                        cur[key] = float(val)
                    except ValueError:
                        raise ConfigError("line %d: unsupported value %r" % (n, val))
    return root


def parse_toml(path):
    with open(path, "rb") as f:
        data = f.read()
    text = data.decode("utf-8")
    try:
        import tomllib
    except ImportError:
        return _mini_toml(text)
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError("%s: %s" % (path, e))


def deploy_path(path=None):
    path = path or os.environ.get("DEPLOY") or "deploy.toml"
    return path if os.path.isabs(path) else os.path.join(ROOT, path)


MACHINE_KEYS = ("host", "ssh", "identity_file", "ssh_port", "dir")
PROJECT_KEYS = ("name", "size", "delay_ms", "fdw_fetch_size")
TOP_KEYS = ("project", "machines", "placement", "ports")


def _loopback(host):
    """True if host is a loopback/unspecified address or a name that resolves to one."""
    h = host.strip().lower().strip("[]")
    if h == "localhost" or h.startswith("localhost.") or h.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(h)
        return ip.is_loopback or ip.is_unspecified
    except ValueError:
        pass
    try:      # e.g. Ubuntu maps the machine's own hostname to 127.0.1.1
        return any(ipaddress.ip_address(a[4][0].split("%")[0]).is_loopback
                   for a in socket.getaddrinfo(h, None))
    except (socket.gaierror, OSError, ValueError):
        return False


def _resolve(host):
    try:
        return {a[4][0] for a in socket.getaddrinfo(host, None, socket.AF_INET)}
    except (socket.gaierror, OSError):
        return set()


def _int(section, key, val, lo, hi):
    if isinstance(val, bool) or not isinstance(val, int):
        raise ConfigError("%s.%s must be an integer, got %r" % (section, key, val))
    if not lo <= val <= hi:
        raise ConfigError("%s.%s = %d is out of range %d..%d" % (section, key, val, lo, hi))
    return val


def _is_ip(text):
    try:
        ipaddress.ip_address(text)
        return True
    except ValueError:
        return False


def _check_ssh(name, m, warnings):
    """Validate ssh / identity_file / ssh_port of one machine. SSH access must be fully
    described here: the device running build.sh may have no ~/.ssh/config at all."""
    ssh = m["ssh"]
    if not isinstance(ssh, str):
        raise ConfigError("machine %s: ssh must be a string" % name)
    ssh = m["ssh"] = ssh.strip()
    if ssh not in ("", "local"):
        if re.search(r"[\s'\"$`;&|<>()\\]", ssh) or ssh.startswith("-"):
            raise ConfigError("machine %s: ssh = %r must be \"local\", user@address or an address"
                              % (name, ssh))
        if "@" in ssh:
            user, _, host = ssh.rpartition("@")
            if not user or not host or "@" in user:
                raise ConfigError("machine %s: ssh = %r is not user@address" % (name, ssh))
            target_host = host
        else:
            target_host = ssh
        if not _is_ip(target_host) and "." not in target_host:
            warnings.append("machine %s: ssh = %r has no user@ and is not an address; if it is an "
                            "alias from ~/.ssh/config it will not work on another device. "
                            "Use ssh = \"user@%s\" and identity_file instead."
                            % (name, ssh, m["host"]))
    if "identity_file" in m:
        idf = m["identity_file"]
        if not isinstance(idf, str) or not idf.strip():
            raise ConfigError("machine %s: identity_file must be a non-empty path" % name)
        if ssh == "local":
            warnings.append("machine %s: identity_file is ignored because ssh = \"local\"" % name)
        # expanded on the device that reads this file; existence is checked only when SSH
        # to this machine is actually used (ssh-argv), so a synced copy on a machine
        # without that key still loads
        m["identity_path"] = os.path.abspath(os.path.expanduser(idf.strip()))
    if "ssh_port" in m:
        m["ssh_port"] = _int("machines.%s" % name, "ssh_port", m["ssh_port"], 1, 65535)


SSH_BASE_OPTS = ["-o", "BatchMode=yes", "-o", "ConnectTimeout=8",
                 "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=3"]


def ssh_argv(cfg, machine):
    """ssh options + target for MACHINE (everything between `ssh` and the remote command).
    Set RIDB_SSH_NO_CONFIG=1 to ignore ~/.ssh/config (-F /dev/null), e.g. to prove that the
    config alone is enough."""
    m = cfg["machines"][machine]
    argv = []
    if os.environ.get("RIDB_SSH_NO_CONFIG") == "1":
        argv += ["-F", "/dev/null"]
    argv += SSH_BASE_OPTS
    if m.get("identity_path"):
        if not os.path.isfile(m["identity_path"]):
            raise ConfigError("machine %s: identity_file %s (%s) does not exist on this device; "
                              "fix identity_file in %s or copy the key here"
                              % (machine, m["identity_file"], m["identity_path"], cfg["path"]))
        argv += ["-i", m["identity_path"], "-o", "IdentitiesOnly=yes"]
    if m.get("ssh_port"):
        argv += ["-p", str(m["ssh_port"])]
    argv.append(ssh_target(cfg, machine))
    return argv


def load(path=None):
    path = deploy_path(path)
    if not os.path.exists(path):
        raise ConfigError("config file not found: %s" % path)
    raw = parse_toml(path)
    for key in raw:
        if key not in TOP_KEYS:
            raise ConfigError("unknown section [%s] (allowed: %s)" % (key, ", ".join(TOP_KEYS)))
    machines = raw.get("machines") or {}
    names = list(machines)
    k = len(names)
    if k < 2:
        raise ConfigError("need k >= 2 machines under [machines.<name>], found %d" % k)
    hosts = {}
    lowered = {}
    warnings = []
    for name in names:
        m = machines[name]
        if not isinstance(m, dict):
            raise ConfigError("machines.%s must be a table" % name)
        if not re.match(r"^[A-Za-z0-9_\-]+$", name):
            raise ConfigError("machine name %r: use letters, digits, - and _" % name)
        if name.lower() in lowered:
            raise ConfigError("machine names %s and %s differ only in case" % (lowered[name.lower()], name))
        lowered[name.lower()] = name
        for key in m:
            if key not in MACHINE_KEYS:
                raise ConfigError("machine %s: unknown key %r (allowed: %s)"
                                  % (name, key, ", ".join(MACHINE_KEYS)))
        if not m.get("host") or not isinstance(m["host"], str):
            raise ConfigError("machine %s: missing host" % name)
        host = m["host"].strip()
        if _loopback(host):
            raise ConfigError("machine %s: host %r is loopback; use the LAN address that the "
                              "other machines and the control device can reach" % (name, host))
        key = host.lower()
        if key in hosts:
            raise ConfigError("machines %s and %s share host %s; each machine needs its own address"
                              % (hosts[key], name, host))
        hosts[key] = name
        m["host"] = host
        m.setdefault("ssh", "")
        m.setdefault("dir", "~/regional-insurance-db")
        _check_ssh(name, m, warnings)
        if not isinstance(m["dir"], str) or not m["dir"] or re.search(r"[\s'\"$`;&|]", m["dir"]):
            raise ConfigError("machine %s: dir %r must be a path without spaces or shell characters"
                              % (name, m["dir"]))
    # two different names that resolve to the same address are the same machine
    seen = {}
    for name in names:
        for addr in _resolve(machines[name]["host"]):
            if addr in seen and seen[addr] != name:
                raise ConfigError("machines %s and %s share host %s (both resolve to it)"
                                  % (seen[addr], name, addr))
            seen[addr] = name
    if sum(1 for n in names if machines[n]["ssh"] == "local") > 1:
        raise ConfigError("only one machine can have ssh = \"local\"")

    auto = {"central": names[0],
            "north": names[1] if k >= 3 else names[0],
            "south": names[2] if k >= 3 else names[1],
            "reference": names[3] if k >= 4 else names[0]}
    placement = dict(auto)
    for key, val in (raw.get("placement") or {}).items():
        if key not in auto:
            raise ConfigError("[placement] unknown key %r (use %s)" % (key, ", ".join(auto)))
        if val not in machines:
            raise ConfigError("[placement] %s = %r is not a machine (have: %s)"
                              % (key, val, ", ".join(names)))
        placement[key] = val
    if len({placement[s] for s in STATIONS}) < 2:
        raise ConfigError("the three stations must span at least 2 machines")

    ports = dict(DEFAULT_PORTS)
    for key, val in (raw.get("ports") or {}).items():
        if key not in ports:
            raise ConfigError("[ports] unknown key %r (use %s)" % (key, ", ".join(DEFAULT_PORTS)))
        ports[key] = _int("ports", key, val, 1024, 65535)
    apps = placement["central"]          # brief: entry UI and dashboard run with central
    per_machine = {}
    owners = [(svc, placement[svc]) for svc in DB_SERVICES] + [("entry", apps), ("dash", apps)]
    for svc, mach in owners:
        used = per_machine.setdefault(mach, {})
        if ports[svc] in used:
            raise ConfigError("port %d is used twice on machine %s (%s and %s)"
                              % (ports[svc], mach, used[ports[svc]], svc))
        used[ports[svc]] = svc

    project = raw.get("project") or {}
    for key in project:
        if key not in PROJECT_KEYS:
            raise ConfigError("[project] unknown key %r (allowed: %s)" % (key, ", ".join(PROJECT_KEYS)))
    name = project.get("name", "ridb")
    if not isinstance(name, str) or not re.match(r"^[a-z][a-z0-9_\-]*$", name):
        raise ConfigError("project.name must be lowercase letters, digits, - and _")
    cfg = {
        "path": path,
        "name": name,
        "size": project.get("size", "lab"),
        "delay_ms": _int("project", "delay_ms", project.get("delay_ms", 30), 0, 10000),
        "fdw_fetch_size": _int("project", "fdw_fetch_size", project.get("fdw_fetch_size", 1000), 1, 1000000),
        "db": {"name": "insurance", "user": "postgres"},
        "machines": machines,
        "machine_order": names,
        "k": k,
        "placement": placement,
        "apps_machine": apps,
        "ports": ports,
        "unused_machines": [n for n in names if n not in set(placement.values())],
        "warnings": warnings,
        "services": {},
    }
    if cfg["size"] not in ("mini", "lab"):
        raise ConfigError("project.size must be mini or lab, got %r" % cfg["size"])
    for svc in DB_SERVICES:
        mach = placement[svc]
        cfg["services"][svc] = {"machine": mach, "host": machines[mach]["host"], "port": ports[svc]}
    return cfg


def machine_services(cfg, machine):
    out = [s for s in DB_SERVICES if cfg["placement"][s] == machine]
    return out


def remote_station_hosts(cfg):
    """Hosts of stations that are not on central's machine: the links that get delayed."""
    central = cfg["placement"]["central"]
    return sorted({cfg["services"][s]["host"] for s in STATIONS if cfg["placement"][s] != central})


def local_ips():
    ips = set()
    for cmd in (["hostname", "-I"], ["ip", "-o", "addr"], ["ifconfig"]):
        try:
            out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 timeout=5).stdout.decode("utf-8", "replace")
        except Exception:
            continue
        ips.update(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", out))
    return ips


def self_machine():
    """Machine name recorded by build.sh when it synced this checkout to a remote host."""
    if os.environ.get("RIDB_SELF"):
        return os.environ["RIDB_SELF"]
    p = os.path.join(ROOT, ".deploy", "self")
    if os.path.exists(p):
        with open(p) as f:
            return f.read().strip()
    return ""


def is_local(cfg, machine):
    m = cfg["machines"][machine]
    me = self_machine()
    if me:
        return me == machine
    if m["ssh"] == "local":
        return True
    if m["ssh"]:
        return False
    return m["host"] in local_ips()


def ssh_target(cfg, machine):
    """How to log in to a machine. ssh = "local" only means local on the device that runs
    build.sh; seen from another machine it falls back to the bare host address."""
    m = cfg["machines"][machine]
    if m["ssh"] and m["ssh"] != "local":
        return m["ssh"]
    return m["host"]


def password():
    pw = os.environ.get("PGPASSWORD")
    if pw:
        return pw
    env = os.path.join(ROOT, ".env")
    if os.path.exists(env):
        with open(env) as f:
            for line in f:
                if line.startswith("PGPASSWORD="):
                    pw = line.split("=", 1)[1].strip().strip("'\"")
                    if pw:
                        return pw
    raise ConfigError("PGPASSWORD is not set and .env is missing (copy .env.example to .env)")


def container_deploy_file(cfg, machine):
    """Path of the config relative to the checkout, which is all the tools container sees
    (mounted at /work). A config kept outside the checkout is copied into .deploy/."""
    rel = os.path.relpath(cfg["path"], ROOT)
    copy = os.path.join(".deploy", "deploy-%s.toml" % machine)
    if rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
        rel = copy
        os.makedirs(os.path.join(ROOT, ".deploy"), exist_ok=True)
        with open(cfg["path"], "rb") as src, open(os.path.join(ROOT, rel), "wb") as dst:
            dst.write(src.read())
    elif os.path.exists(os.path.join(ROOT, copy)):
        os.remove(os.path.join(ROOT, copy))      # stale copy of an earlier outside config
    return rel


def compose_env(cfg, machine):
    lines = ["COMPOSE_PROJECT_NAME=%s-%s" % (cfg["name"], machine.lower()),
             "PGPASSWORD=%s" % password(),
             "RIDB_UID=%d" % os.getuid(), "RIDB_GID=%d" % os.getgid(),
             "RIDB_MACHINE=%s" % machine,
             "DEPLOY_FILE=%s" % container_deploy_file(cfg, machine)]
    for key, port in cfg["ports"].items():
        lines.append("%s_PORT=%d" % (key.upper(), port))
    return "\n".join(lines) + "\n"


def describe(cfg):
    out = ["k = %d machines, dataset = %s" % (cfg["k"], cfg["size"])]
    for name in cfg["machine_order"]:
        m = cfg["machines"][name]
        svcs = ["%s:%d" % (s, cfg["ports"][s]) for s in machine_services(cfg, name)]
        if name == cfg["apps_machine"]:
            svcs += ["entry:%d" % cfg["ports"]["entry"], "dash:%d" % cfg["ports"]["dash"]]
        out.append("  machine %-4s %-16s %s" % (name, m["host"], "  ".join(svcs) or "(unused)"))
    out.append("ssh access:")
    for name in cfg["machine_order"]:
        m = cfg["machines"][name]
        if m["ssh"] == "local":
            how = "local"
        else:
            how = ssh_target(cfg, name)
            if m.get("ssh_port"):
                how += " port %d" % m["ssh_port"]
            if m.get("identity_file"):
                how += " key %s" % m["identity_file"]
        out.append("  machine %-4s %s  (dir %s)" % (name, how, m["dir"]))
    return "\n".join(out)


USAGE = """usage: config.py [--deploy FILE] COMMAND [ARG]
  describe | json | machines | apps-machine | remote-hosts | self | get KEY
  check-machine M | services M | is-local M | ssh M | ssh-argv M | dir M | host M | project M
  compose-env M | station-machine S | station-addr S (host port) | app-url entry|dash"""


def main(argv):
    path = None
    if len(argv) >= 2 and argv[0] == "--deploy":
        path, argv = argv[1], argv[2:]
    cmd = argv[0] if argv else "describe"
    args = argv[1:]
    cfg = load(path)
    machine_cmds = ("check-machine", "ssh-argv", "services", "is-local", "ssh", "dir", "host", "project",
                    "compose-env")
    if cmd in machine_cmds + ("station-machine", "station-addr", "get") and len(args) != 1:
        raise ConfigError("%s needs one argument\n%s" % (cmd, USAGE))
    if cmd in machine_cmds and args[0] not in cfg["machines"]:
        raise ConfigError("unknown machine %r (have: %s)" % (args[0], ", ".join(cfg["machine_order"])))
    if cmd in ("station-machine", "station-addr") and args[0] not in cfg["placement"]:
        raise ConfigError("unknown station %r (have: %s)" % (args[0], ", ".join(DB_SERVICES)))
    for w in cfg["warnings"] if cmd in ("describe", "json") else []:
        print("warning: %s" % w, file=sys.stderr)
    if cmd == "describe":
        print(describe(cfg))
        for name in cfg["unused_machines"]:
            print("warning: machine %s hosts nothing (only 3 stations + reference exist)" % name,
                  file=sys.stderr)
    elif cmd == "json":
        print(json.dumps(cfg, indent=2))
    elif cmd == "machines":
        print("\n".join(n for n in cfg["machine_order"] if n not in cfg["unused_machines"]))
    elif cmd == "check-machine":
        pass
    elif cmd == "self":
        me = [n for n in cfg["machine_order"] if is_local(cfg, n)]
        if not me:
            raise ConfigError("this device is none of the machines in %s (no .deploy/self, no "
                              "ssh = \"local\", no matching local address)" % cfg["path"])
        print(me[0])
    elif cmd == "services":
        print(" ".join(machine_services(cfg, args[0])))
    elif cmd == "apps-machine":
        print(cfg["apps_machine"])
    elif cmd == "station-machine":
        print(cfg["placement"][args[0]])
    elif cmd == "station-addr":
        svc = cfg["services"][args[0]]
        print("%s %d" % (svc["host"], svc["port"]))
    elif cmd == "is-local":
        sys.exit(0 if is_local(cfg, args[0]) else 1)
    elif cmd == "ssh":
        print(ssh_target(cfg, args[0]))
    elif cmd == "ssh-argv":
        print("\n".join(ssh_argv(cfg, args[0])))
    elif cmd == "dir":
        print(cfg["machines"][args[0]]["dir"])
    elif cmd == "host":
        print(cfg["machines"][args[0]]["host"])
    elif cmd == "project":
        print("%s-%s" % (cfg["name"], args[0].lower()))
    elif cmd == "compose-env":
        os.makedirs(os.path.join(ROOT, ".deploy"), exist_ok=True)
        p = os.path.join(ROOT, ".deploy", "%s.env" % args[0])
        with open(p, "w") as f:
            f.write(compose_env(cfg, args[0]))
        print(p)
    elif cmd == "app-url":
        if len(args) != 1 or args[0] not in ("entry", "dash"):
            raise ConfigError("app-url needs entry or dash\n%s" % USAGE)
        print("http://%s:%d/" % (cfg["machines"][cfg["apps_machine"]]["host"], cfg["ports"][args[0]]))
    elif cmd == "remote-hosts":
        print(" ".join(remote_station_hosts(cfg)))
    elif cmd == "get":
        if args[0] not in cfg:
            raise ConfigError("unknown key %r" % args[0])
        print(cfg[args[0]])
    else:
        raise ConfigError("unknown command %r\n%s" % (cmd, USAGE))


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except ConfigError as e:
        print("config error: %s" % e, file=sys.stderr)
        sys.exit(2)
