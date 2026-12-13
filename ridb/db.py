"""Connections and SQL-file helpers shared by load, link and check (tools container).

Every connection goes to the station's LAN address and published port from deploy.toml
(plan 2.3), never to a container name.
"""
import os
import re

import psycopg

from ridb import config

SQL_DIR = os.path.join(config.ROOT, "sql")
DATA_DIR = os.path.join(config.ROOT, "data")
SIZES = ("mini", "lab")


def connect(cfg, svc, autocommit=True, connect_timeout=3, statement_timeout_ms=300000):
    s = cfg["services"][svc]
    conn = psycopg.connect(host=s["host"], port=s["port"], dbname=cfg["db"]["name"],
                           user=cfg["db"]["user"], password=config.password(),
                           connect_timeout=connect_timeout, autocommit=autocommit,
                           application_name="ridb-tools",
                           options="-c statement_timeout=%d -c lock_timeout=20000 "
                                   "-c client_min_messages=warning" % statement_timeout_ms)
    return conn


def where(cfg, svc):
    s = cfg["services"][svc]
    return "%s (machine %s, %s:%d)" % (svc, s["machine"], s["host"], s["port"])


def render_sql(path, variables=None):
    """Read sql/<path> and substitute psql-style variables: :'name' -> quoted literal,
    :name -> the value as is (only for names given; integers only)."""
    with open(os.path.join(SQL_DIR, path), encoding="utf-8") as f:
        text = f.read()
    for name, val in (variables or {}).items():
        if isinstance(val, int):
            text = re.sub(r"(?<![:\w]):%s\b" % name, str(val), text)
        else:
            if not re.match(r"^[A-Za-z0-9_]+$", val):
                raise ValueError("unsafe value for %s: %r" % (name, val))
            text = text.replace(":'%s'" % name, "'%s'" % val)
    code = re.sub(r"--[^\n]*", "", text)
    left = re.findall(r"(?<![:\w]):'([A-Za-z_]\w*)'", code)
    # bare :name outside literals (jsonpath strings may contain ':')
    left += re.findall(r"(?<![:\w]):([A-Za-z_]\w*)", re.sub(r"'(?:[^']|'')*'", "''", code))
    if left:
        raise ValueError("%s: unsubstituted variables %s" % (path, sorted(set(left))))
    return text


def generator_maxima(summary):
    """Generator IDs run 1..N, so the maximum of each key is the table's row count."""
    rows = summary["rows"]
    return {"holder_id": rows["policyholder"], "policy_id": rows["policy"],
            "claim_id": rows["claim"]}


def data_dir(size):
    return os.path.join(DATA_DIR, size)


def resolve_size(cfg, size):
    size = size or os.environ.get("SIZE") or cfg["size"]
    if size not in SIZES:
        raise config.ConfigError("size must be mini or lab, got %r" % size)
    return size


# The three per-station key sequences (plan 1.2): table, key column, sequence name.
SEQUENCES = [("policyholder", "holder_id", "policyholder_holder_id_seq"),
             ("policy", "policy_id", "policy_policy_id_seq"),
             ("claim", "claim_id", "claim_claim_id_seq")]


def station_offset(station):
    return config.STATIONS.index(station)          # north 0, central 1, south 2


def sequence_start(gen_max, station):
    """First value above the generator maximum with value mod 3 = the station's offset."""
    off = station_offset(station)
    v = gen_max + 1
    while v % 3 != off:
        v += 1
    return v


def table_columns(conn, table):
    return [r[0] for r in conn.execute(
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name = %s ORDER BY ordinal_position", (table,))]
