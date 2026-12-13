"""make query: run one of Q1-Q5 (or all) and compare it with the reference.

    python -m ridb.query Q [--on STATION] [--office N] [--month YYYY-MM]
                           [--explain] [--analyze] [--sql] [--no-compare]

Q is 1..5, a comma list such as 4,5 (Q4 and Q5 are then also compared by claim ID), or all.
By default Q1 runs on north (its real home: no Foreign Scan) and Q2-Q5 on
central through the all_<table> views; --on central runs the coordinator version of Q1, and
--on reference runs the centralized reference. The same rows are then read from the reference
with the same template, and the two results are compared row by row.

Q3: the parameters come from the fixed rule (see ridb/queries.py) unless --office/--month (or
Q3_OFFICE / Q3_MONTH) are given. For each Q3 row the station that physically stores the claim
is shown, found by asking each station directly (not through postgres_fdw).

Exit status: 0 if every query ran and matched the reference, 1 otherwise.
"""
import argparse
import json
import sys

import psycopg

from ridb import config, data, db, queries
from ridb.queries import QueryError


def fmt_table(cols, rows, limit=None):
    shown = rows if limit is None else rows[:limit]
    cells = [[("" if v is None else str(v)) for v in r] for r in shown]
    widths = [max([len(c)] + [len(r[i]) for r in cells]) for i, c in enumerate(cols)]
    out = ["  ".join(c.ljust(widths[i]) for i, c in enumerate(cols)),
           "  ".join("-" * w for w in widths)]
    for r in cells:
        out.append("  ".join(v.rjust(widths[i]) if _numeric(v) else v.ljust(widths[i])
                             for i, v in enumerate(r)))
    if limit is not None and len(rows) > limit:
        out.append("... %d more rows" % (len(rows) - limit))
    return "\n".join(out)


def _numeric(v):
    try:
        float(v)
        return True
    except ValueError:
        return False


def storing_stations(cfg, claim_ids):
    """claim_id -> station, asked directly on each station (own connection, no FDW)."""
    where = {}
    for s in config.STATIONS:
        with db.connect(cfg, s) as c:
            for (cid,) in c.execute("SELECT claim_id FROM claim WHERE claim_id = ANY(%s)", (list(claim_ids),)):
                where.setdefault(cid, []).append(s)
    return where


def run_one(cfg, qn, svc, params, a, gen_max):
    title = queries.QUERIES[qn]["title"]
    print("=== Q%d on %s: %s" % (qn, db.where(cfg, svc), title))
    if qn == 3:
        print("parameters: %s" % queries.params_text(params))
    sql_text = queries.render(qn, svc, params)
    if a.sql:
        print(sql_text + ";")
    with db.connect(cfg, svc) as conn:
        conn.prepare_threshold = None
        if a.explain or a.analyze:
            print(queries.explain(conn, sql_text, analyze=a.analyze))
            summ = queries.plan_summary(queries.explain(conn, sql_text, fmt="json"), svc=svc)
            print("stations touched: %s; Foreign Scan nodes: %d" % (
                ", ".join(summ["stations_touched"]), len(summ["foreign_scans"])))
        cols, rows, ms = queries.execute(conn, sql_text)
    extra_cols, extra = [], None
    if qn == 3 and rows:
        where = storing_stations(cfg, [r[cols.index("claim_id")] for r in rows])
        extra_cols = ["stored_on"]
        extra = [",".join(where.get(r[cols.index("claim_id")], ["?"])) for r in rows]
    shown = [tuple(r) + ((extra[i],) if extra else ()) for i, r in enumerate(rows)]
    print(fmt_table(cols + extra_cols, shown, limit=None if a.all_rows or len(rows) <= 200 else 40))
    print("%d rows in %.1f ms" % (len(rows), ms))
    if qn == 3 and rows:
        by = {}
        for st in extra:
            by[st] = by.get(st, 0) + 1
        ncross = sum(1 for r in rows if r[cols.index("cross_region")])
        print("rows by storing station: %s; cross-region rows: %d" % (
            ", ".join("%s %d" % (s, by.get(s, 0)) for s in config.STATIONS), ncross))
    ok = True
    if not a.no_compare and svc != "reference":
        ref_sql = queries.render(qn, "reference", params)
        with db.connect(cfg, "reference") as ref:
            rcols, rrows, _ = queries.execute(ref, ref_sql)
        same = rcols == cols and [tuple(r) for r in rrows] == [tuple(r) for r in rows]
        if same:
            print("reference: IDENTICAL (%d rows, same columns, same order)" % len(rrows))
        else:
            ok = False
            miss = set(map(tuple, rrows)) - set(map(tuple, rows))
            extra_rows = set(map(tuple, rows)) - set(map(tuple, rrows))
            print("reference: DIFFERENT: reference %d rows, %s %d rows; missing %d, extra %d"
                  % (len(rrows), svc, len(rows), len(miss), len(extra_rows)))
            for r in sorted(miss, key=str)[:5]:
                print("  missing  %s" % (r,))
            for r in sorted(extra_rows, key=str)[:5]:
                print("  extra    %s" % (r,))
    print()
    return ok, cols, rows


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("q", help="1..5, a comma list such as 4,5, or all")
    ap.add_argument("--on", help="station to run on (default: Q1 north, Q2-Q5 central)")
    ap.add_argument("--office", help="Q3 office_id (a southern office)")
    ap.add_argument("--month", help="Q3 month, YYYY-MM")
    ap.add_argument("--explain", action="store_true", help="print EXPLAIN (VERBOSE) first")
    ap.add_argument("--analyze", action="store_true", help="print EXPLAIN (ANALYZE, VERBOSE) first")
    ap.add_argument("--sql", action="store_true", help="print the rendered SQL")
    ap.add_argument("--all-rows", action="store_true", help="do not shorten long results")
    ap.add_argument("--no-compare", action="store_true", help="do not compare with the reference")
    a = ap.parse_args(argv)
    try:
        cfg = config.load()
        if a.q.lower() == "all":
            qns = sorted(queries.QUERIES)
        else:
            try:
                qns = [int(x.strip().lower().lstrip("q")) for x in a.q.split(",")]
            except ValueError:
                raise QueryError("Q must be 1..5, a list like 4,5, or all, got %r" % a.q)
            if not qns or any(q not in queries.QUERIES for q in qns) or len(set(qns)) != len(qns):
                raise QueryError("Q must be 1..5, a list like 4,5, or all, got %r" % a.q)
        if a.on and a.on not in config.DB_SERVICES:
            raise QueryError("--on must be one of %s" % ", ".join(config.DB_SERVICES))
        params = None
        if 3 in qns:
            with db.connect(cfg, "reference") as ref:
                stamp = ref.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                                    "WHERE datname = current_database()").fetchone()[0]
                size = json.loads(stamp)["size"] if stamp else db.resolve_size(cfg, None)
                gen_max = db.generator_maxima(data.load_summary(size))["claim_id"]
                params = queries.q3_params(ref, gen_max, a.office, a.month)
        else:
            gen_max = None
    except (config.ConfigError, QueryError, data.DataError, psycopg.Error) as e:
        print("make query: error: %s" % str(e).strip(), file=sys.stderr)
        return 1
    failed = []
    results = {}
    for qn in qns:
        svc = a.on or queries.QUERIES[qn]["home"]
        try:
            ok, cols, rows = run_one(cfg, qn, svc, params, a, gen_max)
            results[qn] = (cols, rows)
            if not ok:
                failed.append("Q%d differs from the reference" % qn)
        except psycopg.Error as e:
            msg = str(e).strip().replace("\n", " | ")
            print("Q%d on %s: ERROR (no result): %s\n" % (qn, db.where(cfg, svc), msg))
            failed.append("Q%d failed: %s" % (qn, msg))
        except QueryError as e:
            print("Q%d: error: %s\n" % (qn, e))
            failed.append("Q%d: %s" % (qn, e))
    if 4 in results and 5 in results:
        ids4 = [r[0] for r in results[4][1]]
        ids5 = [r[0] for r in results[5][1]]
        print("Q4 claim IDs = Q5 claim IDs: %s (%d vs %d)" % ("YES" if ids4 == ids5 else "NO", len(ids4), len(ids5)))
        if ids4 != ids5:
            failed.append("Q4 and Q5 return different claim IDs")
    if failed:
        print("query FAILED: " + "; ".join(failed))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
