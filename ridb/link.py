"""make link: build the coordinator objects on central (plan 2.4). Idempotent.

    python -m ridb.link [--print-sql]

For each station other than central (always north and south; their address comes from the
placement in deploy.toml):
  - postgres_fdw server <station> with connect_timeout, tcp_user_timeout, keepalives and
    fetch_size, plus a user mapping;
  - schema <station>, filled by IMPORT FOREIGN SCHEMA limited to the eight fragmented tables;
  - a declared CHECK (home_region = '<station>') on the foreign policyholder, so the planner
    can drop a fragment that cannot match a region filter (constraint_exclusion = partition
    covers UNION ALL members).
Then the eight views all_<table> = UNION ALL of the three fragments. plan and office are read
from central's local copy and are never unioned.

Every run drops the servers (CASCADE: mappings, foreign tables, views) and schemas and builds
them again in one transaction, then ANALYZEs the foreign tables and compares the row count of
every all_<table> view with the reference.
"""
import argparse
import sys
import time

import psycopg
from psycopg import sql

from ridb import config, db

COORD = "central"
REMOTES = [s for s in config.STATIONS if s != COORD]
# T1 measured that the time to fail on an outage is bounded by tcp_user_timeout, not by
# connect_timeout: 3 s is the wanted fail time (D8: "Q2 errors").
FDW_OPTIONS = [("connect_timeout", "3"), ("tcp_user_timeout", "3000"), ("keepalives", "1"),
               ("keepalives_idle", "5"), ("keepalives_interval", "2"), ("keepalives_count", "2"),
               ("application_name", "ridb-fdw-central")]


class LinkError(Exception):
    pass


def view_sql(table, cols):
    """all_<table>: the three fragments in station order; central's is the local table."""
    collist = ", ".join(cols)
    parts = ["SELECT %s FROM %s.%s" % (collist, "public" if s == COORD else s, table)
             for s in config.STATIONS]
    return "CREATE VIEW all_%s AS\n    %s" % (table, "\nUNION ALL\n    ".join(parts))


def statements(cfg, columns, password):
    """The whole link as a list of SQL strings (password may be a placeholder for printing)."""
    out = ["CREATE EXTENSION IF NOT EXISTS postgres_fdw"]
    out += ["DROP VIEW IF EXISTS all_%s" % t for t in config.FRAGMENTED]
    for s in REMOTES:
        svc = cfg["services"][s]
        opts = [("host", svc["host"]), ("port", str(svc["port"])), ("dbname", cfg["db"]["name"])]
        opts += FDW_OPTIONS + [("fetch_size", str(cfg["fdw_fetch_size"]))]
        out.append("DROP SERVER IF EXISTS %s CASCADE" % s)
        out.append("DROP SCHEMA IF EXISTS %s CASCADE" % s)
        out.append("CREATE SERVER %s FOREIGN DATA WRAPPER postgres_fdw OPTIONS (%s)"
                   % (s, ", ".join("%s %s" % (k, sql_literal(v)) for k, v in opts)))
        out.append("CREATE USER MAPPING FOR %s SERVER %s OPTIONS (user %s, password %s)"
                   % (cfg["db"]["user"], s, sql_literal(cfg["db"]["user"]), sql_literal(password)))
        out.append("CREATE SCHEMA %s" % s)
        out.append("IMPORT FOREIGN SCHEMA public LIMIT TO (%s) FROM SERVER %s INTO %s"
                   % (", ".join(config.FRAGMENTED), s, s))
        out.append("ALTER FOREIGN TABLE %s.policyholder ADD CONSTRAINT policyholder_region_ck "
                   "CHECK (home_region = %s)" % (s, sql_literal(s)))
    for t in config.FRAGMENTED:
        out.append(view_sql(t, columns[t]))
    return out


def sql_literal(v):
    return "'%s'" % str(v).replace("'", "''")


def run(cfg, print_only=False):
    pw = config.password()
    if print_only:
        cols = {t: ["<columns of %s>" % t] for t in config.FRAGMENTED}
        for s in REMOTES:
            print("-- %s -> %s" % (s, db.where(cfg, s)))
        print(";\n".join(statements(cfg, cols, "<PGPASSWORD>")) + ";")
        return
    t0 = time.time()
    with db.connect(cfg, COORD) as conn:
        cols = {t: db.table_columns(conn, t) for t in config.FRAGMENTED}
        missing = [t for t, c in cols.items() if not c]
        if missing:
            raise LinkError("central has no table %s: run `make load` first" % ", ".join(missing))
        with conn.transaction():
            for stmt in statements(cfg, cols, pw):
                conn.execute(stmt)
            for s in REMOTES:
                got = sorted(r[0] for r in conn.execute(
                    "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname = %s AND c.relkind = 'f'", (s,)))
                if got != sorted(config.FRAGMENTED):
                    raise LinkError("%s: IMPORT FOREIGN SCHEMA found only %s; is %s loaded? (make load)"
                                    % (s, got, db.where(cfg, s)))
        for s in REMOTES:
            for t in config.FRAGMENTED:
                conn.execute("ANALYZE %s.%s" % (s, t))
        for s in REMOTES:
            srv = conn.execute("SELECT array_to_string(srvoptions, ' ') FROM pg_foreign_server "
                               "WHERE srvname = %s", (s,)).fetchone()[0]
            print("server %-6s -> machine %s: %s" % (s, cfg["services"][s]["machine"], srv))
        view_counts = {t: conn.execute(sql.SQL("SELECT count(*) FROM {}").format(
            sql.Identifier("all_" + t))).fetchone()[0] for t in config.FRAGMENTED}
    with db.connect(cfg, "reference") as ref:
        ref_counts = {t: ref.execute(sql.SQL("SELECT count(*) FROM {}").format(
            sql.Identifier(t))).fetchone()[0] for t in config.FRAGMENTED}
    bad = 0
    print("%-22s %9s %10s" % ("view on central", "rows", "reference"))
    for t in config.FRAGMENTED:
        ok = view_counts[t] == ref_counts[t]
        bad += not ok
        print("%-22s %9d %10d  %s" % ("all_" + t, view_counts[t], ref_counts[t], "OK" if ok else "MISMATCH"))
    if bad:
        raise LinkError("%d view(s) do not match the reference row count" % bad)
    print("link OK in %.1fs" % (time.time() - t0))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--print-sql", action="store_true", help="print the SQL, do not connect")
    a = ap.parse_args(argv)
    try:
        run(config.load(), a.print_sql)
    except (config.ConfigError, LinkError, psycopg.Error) as e:
        print("make link: error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
