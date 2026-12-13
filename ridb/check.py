"""make check: verify the distributed database against the reference (plan section 4).

    python -m ridb.check [--group NAME]

Connects to every database directly on its LAN address. The "Reachability" group always runs
first; if a database or a foreign server is unreachable the run stops there with exit 1.
Then every group registered in ridb/checks/ runs in order (see ridb/checks/__init__.py to add
one). Exit 0 only if every check passed.
"""
import argparse
import importlib
import json
import pkgutil
import sys
import time

import psycopg

from ridb import checks, config, data, db
from ridb.checks import Context

FDW_SERVERS = [s for s in config.STATIONS if s != "central"]


def load_groups():
    for m in pkgutil.iter_modules(checks.__path__):
        importlib.import_module("ridb.checks." + m.name)
    return sorted(checks.REGISTRY, key=lambda g: g[0])


def reachability(ctx):
    ctx.current = "Reachability"
    print("== Reachability", flush=True)
    for svc in config.DB_SERVICES:
        t0 = time.time()
        try:
            ctx.conns[svc] = db.connect(ctx.cfg, svc)
            ctx.ok("%s answers" % db.where(ctx.cfg, svc), "%.0f ms" % ((time.time() - t0) * 1000))
        except Exception as e:
            ctx.fail("%s answers" % db.where(ctx.cfg, svc), str(e).strip().splitlines()[0])
    if "central" in ctx.conns:
        cen = ctx.conns["central"]
        for s in FDW_SERVERS:
            t0 = time.time()
            try:
                if cen.execute("SELECT to_regclass(%s)", ("%s.policyholder" % s,)).fetchone()[0] is None:
                    raise RuntimeError("foreign table %s.policyholder missing: run `make link`" % s)
                cen.execute("SELECT 1 FROM %s.policyholder LIMIT 1" % s).fetchall()
                ctx.ok("central -> %s through postgres_fdw" % s, "%.0f ms" % ((time.time() - t0) * 1000))
            except Exception as e:
                ctx.fail("central -> %s through postgres_fdw" % s, str(e).strip().replace("\n", " | "))
    return all(ok for g, ok, _, _ in ctx.results if g == "Reachability")


def read_stamps(ctx):
    ctx.load_stamps = {}
    for svc, conn in ctx.conns.items():
        txt = conn.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                           "WHERE datname = current_database()").fetchone()[0]
        try:
            ctx.load_stamps[svc] = json.loads(txt) if txt else None
        except ValueError:
            ctx.load_stamps[svc] = None
    ctx.stamp = ctx.load_stamps.get("reference")
    if not ctx.stamp or ctx.stamp.get("size") not in db.SIZES:
        raise data.DataError("the reference has no load stamp: run `make load` first")
    ctx.size = ctx.stamp["size"]
    ctx.data_dir = db.data_dir(ctx.size)
    ctx.summary = data.load_summary(ctx.size)
    ctx.gen_max = db.generator_maxima(ctx.summary)
    ctx.stations = config.STATIONS


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--group", help="run only this group (name, case-insensitive)")
    a = ap.parse_args(argv)
    t0 = time.time()
    try:
        cfg = config.load()
    except config.ConfigError as e:
        print("make check: config error: %s" % e, file=sys.stderr)
        return 2
    ctx = Context(cfg)
    groups = load_groups()
    if a.group:
        groups = [g for g in groups if g[1].lower() == a.group.lower()]
        if not groups:
            print("make check: no group %r (have: %s)" % (a.group, ", ".join(g[1] for g in load_groups())),
                  file=sys.stderr)
            return 2
    try:
        if not reachability(ctx):
            print("\ncheck FAILED: not every database is reachable; other groups skipped")
            return 1
        try:
            read_stamps(ctx)
        except (data.DataError, psycopg.Error) as e:
            print("\ncheck FAILED: %s" % e)
            return 1
        print("dataset %s, load %s (%s)" % (ctx.size, ctx.stamp.get("load_id"), ctx.stamp.get("loaded_at")))
        for _, name, fn in groups:
            ctx.current = name
            print("== %s" % name, flush=True)
            try:
                fn(ctx)
            except Exception as e:          # report and continue with the next group
                ctx.fail("group %s raised an error" % name, "%s: %s" % (type(e).__name__,
                         str(e).strip().replace("\n", " | ")))
    finally:
        for c in ctx.conns.values():
            try:
                c.close()
            except Exception:
                pass
    failed = [r for r in ctx.results if not r[1]]
    print("\ncheck %s: %d passed, %d failed (%.1fs)" % ("OK" if not failed else "FAILED",
          len(ctx.results) - len(failed), len(failed), time.time() - t0))
    for g, _, name, detail in failed:
        print("  FAIL [%s] %s  %s" % (g, name, detail))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
