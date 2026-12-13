"""make loaded: is a complete load of the requested size already in place? (tools container)

    python -m ridb.loaded [--size mini|lab]

Exit 0 when the reference and all three stations carry the SAME load stamp (written by
`make load` in the same transaction as the data, see ridb/load.py) for the requested size, and
data/<size>/ is present (make check reads summary.json and the CSV headers from it).
Exit 1 otherwise, with the reason: a database unreachable, a stamp missing, a partial or
mixed load (different load ids), another size, or data/<size>/ missing.
build.sh uses it to keep the data on a rerun (TEAM.md "rerun behaviour").
"""
import argparse
import json
import sys

from ridb import config, data, db


def stamps(cfg):
    out = {}
    for svc in config.DB_SERVICES:
        with db.connect(cfg, svc) as conn:
            txt = conn.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                               "WHERE datname = current_database()").fetchone()[0]
        try:
            out[svc] = json.loads(txt) if txt else None
        except ValueError:
            out[svc] = None
    return out


def why_not(cfg, size):
    """None if a complete load of `size` is in place, else the reason."""
    try:
        st = stamps(cfg)
    except Exception as e:
        return "cannot read the load stamps: %s" % str(e).strip().splitlines()[0]
    missing = [svc for svc, s in st.items() if not s or not s.get("load_id")]
    if missing:
        return "no load stamp on %s" % ", ".join(missing)
    ids = {svc: s["load_id"] for svc, s in st.items()}
    if len(set(ids.values())) != 1:
        return "partial or mixed load: %s" % ", ".join("%s=%s" % kv for kv in ids.items())
    have = st["reference"].get("size")
    if have != size:
        return "loaded size is %s, requested %s" % (have, size)
    if not data.have_data(size):
        return "data/%s/ is missing" % size
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--size", choices=db.SIZES)
    a = ap.parse_args(argv)
    try:
        cfg = config.load()
        size = db.resolve_size(cfg, a.size)
    except config.ConfigError as e:
        print("make loaded: config error: %s" % e, file=sys.stderr)
        return 2
    reason = why_not(cfg, size)
    if reason:
        print("not loaded: %s" % reason)
        return 1
    with db.connect(cfg, "reference") as conn:
        s = json.loads(conn.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                                    "WHERE datname = current_database()").fetchone()[0])
    print("loaded: complete %s load %s (%s) on all 4 databases" % (size, s["load_id"], s["loaded_at"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
