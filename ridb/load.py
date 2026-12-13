"""make load: rebuild the reference and the three stations from data/<size>/ (tools container).

    python -m ridb.load [--size mini|lab]

1. Read the generator CSVs (running `make data` first if they are missing) and split them by
   the parent chain into data/<size>/fragments/<station>/<table>.csv (plan 1.1). An unknown
   region or a missing parent stops the load before any database is touched.
2. Rebuild every database from empty, each in one transaction: drop the ten tables (CASCADE,
   which also drops the all_* views on central: rerun `make link`), apply schema_central.sql,
   and on a station also station_constraints.sql, then COPY ... WITH (FORMAT csv, HEADER true):
   the reference gets the original CSVs, a station gets both catalogs and its own fragments.
   Stations then get their key sequences (station_sequences.sql). ANALYZE everything.
3. Count rows on every database and print them next to summary.json. Any mismatch -> exit 1.

Every database is stamped with COMMENT ON DATABASE (size, load id, time), which `make check`
uses to find the dataset and to detect a partial or mixed load.
"""
import argparse
import csv
import datetime
import io
import json
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg
from psycopg import sql

from ridb import config, data, db

STATIONS = config.STATIONS
TABLES = config.LOAD_ORDER          # parents before children
# fragmented table -> (column holding the parent key, parent table) ; holders route by region
PARENT = {"policy": ("holder_id", "policyholder"), "claim": ("policy_id", "policy"),
          "claim_motor": ("claim_id", "claim"), "claim_health": ("claim_id", "claim"),
          "claim_property": ("claim_id", "claim"), "claim_motor_part": ("claim_id", "claim_motor"),
          "claim_health_item": ("claim_id", "claim_health")}


class LoadError(Exception):
    pass


def read_csv(path):
    with open(path, newline="", encoding="utf-8") as f:
        raw = f.read()
    rows = list(csv.reader(io.StringIO(raw, newline="")))
    if not rows:
        raise LoadError("%s is empty (no header)" % path)
    # the fragments are re-serialised with the same csv dialect as the generator; prove that
    # this reproduces the file byte for byte, so a fragment row is exactly a source row
    if serialise(rows) != raw:
        raise LoadError("%s: csv round trip is not byte-identical; refusing to split it" % path)
    return rows[0], rows[1:]


def serialise(rows):
    buf = io.StringIO(newline="")
    csv.writer(buf).writerows(rows)
    return buf.getvalue()


def split(size):
    """Route every fragmented row to exactly one station. Returns {table: header},
    {station: {table: [rows]}} and per-station cross-region claim counts."""
    d = db.data_dir(size)
    headers, src = {}, {}
    for t in TABLES:
        headers[t], src[t] = read_csv(os.path.join(d, "%s.csv" % t))
    col = {t: {c: i for i, c in enumerate(h)} for t, h in headers.items()}
    office_region = {}
    for r in src["office"]:
        reg = r[col["office"]["region"]]
        if reg not in STATIONS:
            raise LoadError("office %s has unknown region %r" % (r[0], reg))
        office_region[r[col["office"]["office_id"]]] = reg
    home = {}          # table -> {key value: station}
    frag = {s: {t: [] for t in config.FRAGMENTED} for s in STATIONS}
    home["policyholder"] = {}
    for r in src["policyholder"]:
        reg = r[col["policyholder"]["home_region"]]
        if reg not in STATIONS:
            raise LoadError("policyholder %s has unknown home_region %r" % (r[0], reg))
        home["policyholder"][r[col["policyholder"]["holder_id"]]] = reg
        frag[reg]["policyholder"].append(r)
    keycol = {"policy": "policy_id", "claim": "claim_id", "claim_motor": "claim_id",
              "claim_health": "claim_id"}
    cross = {s: 0 for s in STATIONS}
    for t in config.FRAGMENTED[1:]:
        fk, parent = PARENT[t]
        idx = col[t][fk]
        if t in keycol:
            home[t] = {}
        for r in src[t]:
            st = home[parent].get(r[idx])
            if st is None:
                raise LoadError("%s row %s: parent %s.%s = %r not found" % (t, r[:2], parent, fk, r[idx]))
            frag[st][t].append(r)
            if t in keycol:
                home[t][r[col[t][keycol[t]]]] = st
            if t == "claim" and office_region.get(r[col["claim"]["office_id"]]) != st:
                cross[st] += 1
    for t in config.FRAGMENTED:
        n = sum(len(frag[s][t]) for s in STATIONS)
        if n != len(src[t]):
            raise LoadError("split of %s lost rows: %d -> %d" % (t, len(src[t]), n))
    for s in STATIONS:
        fd = os.path.join(d, "fragments", s)
        os.makedirs(fd, exist_ok=True)
        for t in config.FRAGMENTED:
            with open(os.path.join(fd, "%s.csv" % t), "w", newline="", encoding="utf-8") as f:
                f.write(serialise([headers[t]] + frag[s][t]))
    return headers, {s: {t: len(frag[s][t]) for t in config.FRAGMENTED} for s in STATIONS}, cross


def copy_csv(conn, table, header, path):
    stmt = sql.SQL("COPY {} ({}) FROM STDIN WITH (FORMAT csv, HEADER true)").format(
        sql.Identifier(table), sql.SQL(", ").join(sql.Identifier(c) for c in header))
    with conn.cursor() as cur, cur.copy(stmt) as cp, open(path, "rb") as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            cp.write(chunk)


def drop_all(conn):
    conn.execute("DROP TABLE IF EXISTS %s CASCADE" % ", ".join(reversed(TABLES)))


def rebuild(cfg, svc, size, headers, summary, stamp):
    """Rebuild one database from empty in one transaction. Returns log lines."""
    t0 = time.time()
    d = db.data_dir(size)
    station = svc if svc in STATIONS else None
    with db.connect(cfg, svc, statement_timeout_ms=0) as conn:
        with conn.transaction():
            drop_all(conn)
            conn.execute(db.render_sql("schema_central.sql"))
            for t in TABLES:
                cols = db.table_columns(conn, t)
                if cols != headers[t]:
                    raise LoadError("%s: column order of table %s %s differs from the CSV header %s"
                                    % (svc, t, cols, headers[t]))
            if station:
                conn.execute(db.render_sql("station_constraints.sql", {"station": station}))
            for t in TABLES:
                if station and t in config.FRAGMENTED:
                    path = os.path.join(d, "fragments", station, "%s.csv" % t)
                else:
                    path = os.path.join(d, "%s.csv" % t)
                copy_csv(conn, t, headers[t], path)
            if station:
                gmax = db.generator_maxima(summary)
                conn.execute(db.render_sql("station_sequences.sql", {
                    "holder_start": db.sequence_start(gmax["holder_id"], station),
                    "policy_start": db.sequence_start(gmax["policy_id"], station),
                    "claim_start": db.sequence_start(gmax["claim_id"], station)}))
            conn.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(cfg["db"]["name"]), sql.Literal(json.dumps(dict(stamp, role=svc)))))
        conn.execute("ANALYZE")
    return "%-9s rebuilt on %s in %.1fs" % (svc, db.where(cfg, svc), time.time() - t0)


def counts(cfg, svc):
    with db.connect(cfg, svc) as conn:
        out = {t: conn.execute("SELECT count(*) FROM %s" % t).fetchone()[0] for t in TABLES}
        if svc in STATIONS:
            out["_cross"] = conn.execute(
                "SELECT count(*) FROM claim c JOIN office o USING (office_id) WHERE o.region <> %s",
                (svc,)).fetchone()[0]
            out["_types"] = dict(conn.execute(
                "SELECT claim_type, count(*) FROM claim GROUP BY 1").fetchall())
    return out


def report(cfg, summary, got, split_counts, split_cross):
    """Print fragment counts next to summary.json; return the number of mismatches."""
    rows = summary["rows"]
    bad = 0
    fmt = "%-19s %8s %8s %8s %9s %10s %13s  %s"
    print(fmt % ("table", "north", "central", "south", "sum", "reference", "summary.json", ""))
    for t in TABLES:
        st = [got[s][t] for s in STATIONS]
        ref = got["reference"][t]
        if t in config.CATALOGS:
            ok = all(v == rows[t] for v in st) and ref == rows[t]
            line = fmt % (t, st[0], st[1], st[2], "(copy)", ref, rows[t], "OK" if ok else "MISMATCH")
        else:
            ok = sum(st) == ref == rows[t] and st == [split_counts[s][t] for s in STATIONS]
            line = fmt % (t, st[0], st[1], st[2], sum(st), ref, rows[t], "OK" if ok else "MISMATCH")
        bad += not ok
        print(line)
    reg = summary["by_region"]["policyholder.home_region"]
    st = [got[s]["policyholder"] for s in STATIONS]
    ok = st == [reg[s] for s in STATIONS]
    bad += not ok
    print(fmt % ("holders by region", st[0], st[1], st[2], "", "", "%d/%d/%d" % tuple(reg[s] for s in STATIONS),
                 "OK" if ok else "MISMATCH"))
    cs = summary["cross_site"]
    st = [got[s]["_cross"] for s in STATIONS]
    ok = sum(st) == cs["rows"] and st == [split_cross[s] for s in STATIONS]
    bad += not ok
    print(fmt % ("cross-region claim", st[0], st[1], st[2], sum(st), "", cs["rows"], "OK" if ok else "MISMATCH"))
    for typ, n in summary["jsonb_types"]["claim.claim_type"].items():
        st = [got[s]["_types"].get(typ, 0) for s in STATIONS]
        ok = sum(st) == n
        bad += not ok
        print(fmt % ("claim_type=" + typ, st[0], st[1], st[2], sum(st), "", n, "OK" if ok else "MISMATCH"))
    print("cross-region rate %.4f (summary.json %.4f): a claim filed at an office of another region"
          % (sum(st_c for st_c in [got[s]["_cross"] for s in STATIONS]) / float(rows["claim"]), cs["rate"]))
    return bad


def run(cfg, size):
    if not data.have_data(size):
        print("data/%s is missing: running make data first" % size)
        data.generate(size)
    data.verify_generator()
    summary = data.load_summary(size)
    t0 = time.time()
    headers, split_counts, split_cross = split(size)
    print("split data/%s into data/%s/fragments/{north,central,south}/ (%.1fs)" % (size, size, time.time() - t0))
    targets = ["reference"] + STATIONS
    down = []
    for svc in targets:
        try:
            db.connect(cfg, svc).close()
        except Exception as e:
            down.append("%s: %s" % (db.where(cfg, svc), str(e).strip().splitlines()[0]))
    if down:
        raise LoadError("cannot reach every database, nothing was changed:\n  " + "\n  ".join(down))
    stamp = {"size": size, "load_id": uuid.uuid4().hex[:12],
             "loaded_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
             "generator_sha256": data.GENERATOR_SHA256}
    print("load id %s, dataset %s" % (stamp["load_id"], size))
    with ThreadPoolExecutor(max_workers=len(targets)) as ex:
        futs = [(svc, ex.submit(rebuild, cfg, svc, size, headers, summary, stamp)) for svc in targets]
        errors = []
        for svc, f in futs:
            try:
                print(f.result())
            except Exception as e:
                errors.append("%s: %s" % (db.where(cfg, svc), e))
    if errors:
        raise LoadError("rebuild failed (other databases may hold the new load):\n  " + "\n  ".join(errors))
    got = {svc: counts(cfg, svc) for svc in targets}
    print()
    bad = report(cfg, summary, got, split_counts, split_cross)
    if bad:
        raise LoadError("%d count(s) do not match summary.json" % bad)
    print("\nload OK: %s on all 4 databases in %.1fs. The all_* views were dropped with the tables:"
          " run `make link`." % (size, time.time() - t0))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--size", choices=db.SIZES)
    a = ap.parse_args(argv)
    try:
        cfg = config.load()
        run(cfg, db.resolve_size(cfg, a.size))
    except (config.ConfigError, data.DataError, LoadError, psycopg.Error) as e:
        print("make load: error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
