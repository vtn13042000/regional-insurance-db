"""make bench: measure Q1-Q5 with and without the delay (plan section 6).

    python -m ridb.bench prepare            N1, N2, N4, N5, Q3 parameters, EXPLAIN (VERBOSE) files
    python -m ridb.bench run --mode off|on  5 timed runs per query, EXPLAIN ANALYZE per mode
    python -m ridb.bench finish             results/results.csv and results/metrics.json

scripts/ridb.sh bench runs: prepare, delay off, run off, delay on, run on, delay off, finish.
The delay is switched by the host script (tc in the central container); this module only
connects to the databases, from the tools container on central's machine.

Method: every (query, client station) pair gets its own new connection; the query runs 5 times
on it; the first run (which also opens the postgres_fdw connections) is discarded and the
median of runs 2-5 is reported. Times are client wall-clock times of execute + fetch all rows.
"""
import argparse
import csv
import json
import os
import shutil
import statistics
import sys
import time

import psycopg

from ridb import config, data, db, queries

RESULTS = os.path.join(config.ROOT, "results")
STATE = os.path.join(RESULTS, ".bench")          # staging: published by `finish` only
EXPLAIN_DIR = os.path.join(STATE, "explain")
RUNS = 5

# (name, client station). Q1 on north is the real Q1; Q1 on central is the coordinator version.
ITEMS = [("Q1", "north"), ("Q1", "central"), ("Q2", "central"), ("Q3", "central"),
         ("Q4", "central"), ("Q5", "central"),
         ("probe_north", "central"), ("probe_south", "central")]


def item_sql(name, client, params):
    if name.startswith("probe_"):
        st = name.split("_", 1)[1]
        return "SELECT 1 FROM %s.policyholder LIMIT 1" % st
    return queries.render(int(name[1:]), client, params)


def key(name, client):
    return "%s@%s" % (name, client)


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, default=str)
        f.write("\n")
    os.replace(tmp, path)


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def conn(cfg, svc):
    c = db.connect(cfg, svc, statement_timeout_ms=600000)
    c.prepare_threshold = None          # every run is a plain execute, never a prepared plan
    return c


def stamp_of(c):
    txt = c.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                    "WHERE datname = current_database()").fetchone()[0]
    return json.loads(txt) if txt else None


def delayed_stations(cfg):
    """Stations reached over a delayed link: those not on central's machine."""
    cm = cfg["placement"]["central"]
    return [s for s in config.STATIONS if cfg["placement"][s] != cm]


# ---------------------------------------------------------------- N1, N4, N5

def n1(cfg, summary):
    tables = config.CATALOGS + config.FRAGMENTED
    out = {"source": "row counts read directly on each station (no postgres_fdw) and on the reference",
           "tables": {}}
    counts = {}
    for svc in config.DB_SERVICES:
        with conn(cfg, svc) as c:
            counts[svc] = {t: c.execute("SELECT count(*) FROM %s" % t).fetchone()[0] for t in tables}
    for t in tables:
        row = {s: counts[s][t] for s in config.STATIONS}
        frag = t in config.FRAGMENTED
        row["kind"] = "fragmented" if frag else "replicated (full copy on every station)"
        row["sum_of_fragments"] = sum(row[s] for s in config.STATIONS) if frag else None
        row["reference"] = counts["reference"][t]
        row["summary_json"] = summary["rows"][t]
        if frag:
            row["share"] = {s: round(row[s] / float(row["sum_of_fragments"]), 4) if row["sum_of_fragments"] else None
                            for s in config.STATIONS}
            row["sum_equals_reference"] = row["sum_of_fragments"] == row["reference"]
        else:
            row["copies_equal_reference"] = all(row[s] == row["reference"] for s in config.STATIONS)
        out["tables"][t] = row
    out["holders_by_region_summary_json"] = summary["by_region"]["policyholder.home_region"]
    return out


N4_STATION = """
SELECT o.region AS office_region, count(*) AS claims,
       count(*) FILTER (WHERE o.region <> h.home_region) AS cross_region
FROM claim c
JOIN office o       ON o.office_id = c.office_id
JOIN policy p       ON p.policy_id = c.policy_id
JOIN policyholder h ON h.holder_id = p.holder_id
GROUP BY o.region ORDER BY o.region
"""


def n4(cfg, summary, params):
    matrix = {}
    cross = {}
    total = {}
    for s in config.STATIONS:
        with conn(cfg, s) as c:
            rows = c.execute(N4_STATION).fetchall()
            matrix[s] = {r[0]: r[1] for r in rows}
            cross[s] = sum(r[2] for r in rows)
            total[s] = sum(r[1] for r in rows)
            q3 = c.execute("SELECT count(*) FROM claim WHERE office_id = %s AND claim_date >= %s::date "
                           "AND claim_date < (%s::date + INTERVAL '1 month')::date",
                           (params["office_id"], queries.month_start(params["month"]),
                            queries.month_start(params["month"]))).fetchone()[0]
            matrix[s]["_q3_rows"] = q3
    all_claims = sum(total.values())
    all_cross = sum(cross.values())
    south_office = {s: matrix[s].get("south", 0) for s in config.STATIONS}
    so_total = sum(south_office.values())
    so_remote = so_total - south_office["south"]
    q3_by = {s: matrix[s].pop("_q3_rows") for s in config.STATIONS}
    q3_total = sum(q3_by.values())
    rate = all_cross / float(all_claims) if all_claims else None
    so_share = so_remote / float(so_total) if so_total else None
    return {
        "definition": "cross-region claim: office.region <> policyholder.home_region; it is stored on "
                      "the holder's station, not in the filing office's region",
        "claims": all_claims, "cross_region_claims": all_cross,
        "rate": round(rate, 4) if rate is not None else None,
        "summary_json": summary.get("cross_site"),
        "per_station": {s: {"claims": total[s], "cross_region": cross[s],
                            "rate": round(cross[s] / float(total[s]), 4) if total[s] else None}
                        for s in config.STATIONS},
        "claims_by_storing_station_then_office_region": matrix,
        "southern_office_claims": {"total": so_total, "stored_on": south_office,
                                   "stored_outside_south": so_remote,
                                   "share_outside_south": round(so_share, 4) if so_share is not None else None},
        "q3": {"params": {"office_id": params["office_id"], "month": params["month"]},
               "rows": q3_total, "stored_on": q3_by,
               "stored_outside_south": q3_total - q3_by["south"]},
        "prediction_30pct": _prediction(rate, so_total, so_remote, q3_total, q3_total - q3_by["south"]),
    }


def _prediction(rate, so_total, so_remote, q3_total, q3_remote, target=0.30):
    if not rate:
        return {"label": "PREDICTION: not possible, measured cross-region rate is 0"}
    f = target / rate
    return {
        "label": "PREDICTION from a simple model, NOT measured",
        "model": "every cross-region count scales by %.2f / measured rate (%.4f) = x%.2f, with the "
                 "same spread over regions; the number of claims per office stays the same" % (target, rate, f),
        "scale_factor": round(f, 2),
        "southern_office_claims_stored_outside_south": {
            "measured": so_remote, "predicted": min(so_total, int(round(so_remote * f))),
            "measured_share": round(so_remote / float(so_total), 4) if so_total else None,
            "predicted_share": round(min(so_total, so_remote * f) / float(so_total), 4) if so_total else None},
        "q3_rows_stored_outside_south": {"measured": q3_remote,
                                         "predicted": min(q3_total, int(round(q3_remote * f))),
                                         "of_rows": q3_total},
        "what_does_not_change": "Q3 still touches all three stations, and it still pulls the policy and "
                                "policyholder fragments through the all_* views; only the claim rows "
                                "returned by north and central grow (more FETCH round trips once a "
                                "scan passes a multiple of fdw_fetch_size).",
    }


N5_TABLES = [("claim_motor", "claim_id"), ("claim_motor_part", "claim_id, part"),
             ("claim_health", "claim_id"), ("claim_health_item", "claim_id, code"),
             ("claim_property", "claim_id")]


def _sizes(c, rel):
    r = c.execute("""
        SELECT pg_relation_size(c.oid, 'main'),
               coalesce(pg_total_relation_size(nullif(c.reltoastrelid, 0)), 0),
               pg_indexes_size(c.oid), pg_total_relation_size(c.oid),
               (SELECT count(*) FROM pg_index i WHERE i.indrelid = c.oid)
        FROM pg_class c WHERE c.oid = %s::regclass""", (rel,)).fetchone()
    return {"heap": r[0], "toast": r[1], "indexes": r[2], "total": r[3], "index_count": r[4]}


def n5(cfg):
    """On the reference, in temporary copies (the schema is not altered)."""
    with conn(cfg, "reference") as c:
        c.execute("SET temp_buffers = '256MB'")
        c.execute("DROP TABLE IF EXISTS pg_temp.n5_jsonb")
        c.execute("CREATE TEMP TABLE n5_jsonb AS SELECT claim_id, detail FROM claim")
        c.execute("ALTER TABLE n5_jsonb ADD PRIMARY KEY (claim_id)")
        rows = c.execute("SELECT count(*), sum(pg_column_size(detail)), avg(pg_column_size(detail)) "
                         "FROM n5_jsonb").fetchone()
        js = _sizes(c, "n5_jsonb")
        js.update({"rows": rows[0], "detail_bytes_sum": int(rows[1]), "detail_bytes_avg": round(float(rows[2]), 1)})
        rel = {}
        for t, pk in N5_TABLES:
            c.execute("DROP TABLE IF EXISTS pg_temp.n5_%s" % t)
            c.execute("CREATE TEMP TABLE n5_%s AS SELECT * FROM %s" % (t, t))
            c.execute("ALTER TABLE n5_%s ADD PRIMARY KEY (%s)" % (t, pk))
            s = _sizes(c, "n5_%s" % t)
            n, rb = c.execute("SELECT count(*), coalesce(sum(pg_column_size(x.*)), 0) FROM n5_%s x" % t).fetchone()
            s.update({"rows": n, "row_bytes_sum": int(rb)})
            rel[t] = s
        tot = {k: sum(v[k] for v in rel.values()) for k in ("heap", "toast", "indexes", "total", "rows")}
        gin = {}
        for name, opclass in (("jsonb_ops", ""), ("jsonb_path_ops", " jsonb_path_ops")):
            c.execute("DROP INDEX IF EXISTS pg_temp.n5_gin")
            c.execute("CREATE INDEX n5_gin ON n5_jsonb USING gin (detail%s)" % opclass)
            gin[name] = c.execute("SELECT pg_relation_size('n5_gin'::regclass)").fetchone()[0]
        c.execute("DROP INDEX IF EXISTS pg_temp.n5_gin")
        for t, _ in N5_TABLES:
            c.execute("DROP TABLE IF EXISTS pg_temp.n5_%s" % t)
        c.execute("DROP TABLE IF EXISTS pg_temp.n5_jsonb")
    return {
        "method": "On the reference: temporary copies made with CREATE TEMP TABLE AS (fresh, no bloat, "
                  "not vacuumed), primary keys added as in the schema, sizes from pg_relation_size / "
                  "pg_total_relation_size / pg_indexes_size. The schema itself is not altered.",
        "what_each_size_includes": {
            "heap": "main fork of the table only (8 kB pages of tuples; no FSM/VM, no TOAST, no indexes)",
            "toast": "the table's TOAST relation plus its index (out-of-line values > ~2 kB); 0 if none",
            "indexes": "all indexes of the table: here only the primary-key B-tree",
            "total": "heap + toast + indexes (pg_total_relation_size)",
            "jsonb_side": "(claim_id integer, detail jsonb) for every claim, PK on claim_id. The "
                          "claim header columns are not counted on either side",
            "relational_side": "the five detail tables claim_motor, claim_motor_part, claim_health, "
                               "claim_health_item, claim_property with their primary keys",
            "gin": "one GIN index on detail, built after the load (no pending list); jsonb_ops "
                   "(default, keys and values) and jsonb_path_ops (path hashes) measured separately",
            "detail_bytes_sum": "sum of pg_column_size(detail): the stored jsonb values themselves",
            "row_bytes_sum": "sum of pg_column_size(row): tuple data of the relational rows, no page overhead",
        },
        "jsonb": js,
        "relational": {"tables": rel, "total": tot},
        "gin_index_bytes": gin,
        "jsonb_total_with_gin": {k: js["total"] + v for k, v in gin.items()},
        "ratio_jsonb_total_to_relational_total": round(js["total"] / float(tot["total"]), 3),
    }


# ---------------------------------------------------------------- phases

def header(name, client, cfg, sql_text, extra):
    return ("-- %s on %s\n-- %s\n%s;\n\n" % (name, db.where(cfg, client), extra, sql_text))


def prepare(cfg):
    shutil.rmtree(STATE, ignore_errors=True)       # no stale run of an earlier bench
    os.makedirs(EXPLAIN_DIR, exist_ok=True)
    stamps = {}
    for svc in config.DB_SERVICES:
        with conn(cfg, svc) as c:
            stamps[svc] = stamp_of(c)
    ref_stamp = stamps["reference"]
    if not ref_stamp:
        raise data.DataError("the reference has no load stamp: run `make load` first")
    ids = {s: (v or {}).get("load_id") for s, v in stamps.items()}
    if len(set(ids.values())) != 1:
        raise data.DataError("databases hold different loads %s: run `make load`" % ids)
    size = ref_stamp["size"]
    summary = data.load_summary(size)
    gen_max = db.generator_maxima(summary)
    with conn(cfg, "reference") as ref:
        params = queries.q3_params(ref, gen_max["claim_id"])
    params["dataset"] = size
    print("Q3 parameters: %s" % queries.params_text(params))

    n2 = {}
    for name, client in ITEMS:
        if name.startswith("probe_"):
            continue
        sql_text = item_sql(name, client, params)
        with conn(cfg, client) as c:
            txt = queries.explain(c, sql_text)
            pj = queries.explain(c, sql_text, analyze=True, fmt="json")
        fn = "%s_%s.txt" % (name.lower(), client)
        with open(os.path.join(EXPLAIN_DIR, fn), "w", encoding="utf-8") as f:
            f.write(header(name, client, cfg, sql_text, "EXPLAIN (VERBOSE), dataset %s" % size) + txt + "\n")
        summ = queries.plan_summary(pj, fetch_size=cfg["fdw_fetch_size"], svc=client)
        summ["explain_file"] = "explain/" + fn
        n2[key(name, client)] = summ
        print("explain %-12s stations %-24s foreign scans %d" % (
            key(name, client), ",".join(summ["stations_touched"]), len(summ["foreign_scans"])))
    out = {"dataset": size, "load_id": ref_stamp.get("load_id"), "loaded_at": ref_stamp.get("loaded_at"),
           "q3_params": params, "N1": n1(cfg, summary), "N2": n2,
           "N4": n4(cfg, summary, params), "N5": n5(cfg), "prepared_at": queries.today()}
    write_json(os.path.join(STATE, "prepare.json"), out)
    print("prepare done: N1, N2, N4, N5 measured; EXPLAIN (VERBOSE) files staged")


def run(cfg, mode):
    prep = read_json(os.path.join(STATE, "prepare.json"))
    params = prep["q3_params"]
    res = []
    for name, client in ITEMS:
        sql_text = item_sql(name, client, params)
        times = []
        counts = set()
        with conn(cfg, client) as c:
            for _ in range(RUNS):
                _, rows, ms = queries.execute(c, sql_text)
                times.append(round(ms, 3))
                counts.add(len(rows))
        if len(counts) != 1:
            raise RuntimeError("%s returned different row counts across runs: %s" % (key(name, client), counts))
        med = statistics.median(times[1:])
        res.append({"query": name, "client": client, "machine": cfg["services"][client]["machine"],
                    "times_ms": times, "median_ms": round(med, 3), "rows": counts.pop(),
                    "measured_at": queries.today()})
        print("delay %-3s %-20s runs %s  median(2-5) %9.1f ms  rows %d" % (
            mode, key(name, client), " ".join("%.1f" % t for t in times), med, res[-1]["rows"]))
        if not name.startswith("probe_"):
            with conn(cfg, client) as c:
                c.execute(sql_text).fetchall()        # warm, like the discarded first run
                txt = queries.explain(c, sql_text, analyze=True)
            fn = "%s_%s.analyze.delay-%s.txt" % (name.lower(), client, mode)
            with open(os.path.join(EXPLAIN_DIR, fn), "w", encoding="utf-8") as f:
                f.write(header(name, client, cfg, sql_text, "EXPLAIN (ANALYZE, VERBOSE), delay %s" % mode) + txt + "\n")
    write_json(os.path.join(STATE, "run-%s.json" % mode), {"mode": mode, "results": res})


def finish(cfg):
    prep = read_json(os.path.join(STATE, "prepare.json"))
    runs = {m: read_json(os.path.join(STATE, "run-%s.json" % m)) for m in ("off", "on")}
    params = prep["q3_params"]
    final_explain = os.path.join(RESULTS, "explain")
    shutil.rmtree(final_explain, ignore_errors=True)
    shutil.copytree(EXPLAIN_DIR, final_explain)
    write_json(os.path.join(RESULTS, "q3_params.json"), params)
    for m in ("off", "on"):                  # `make delay-status` output saved by scripts/ridb.sh
        src = os.path.join(STATE, "delay-probe-%s.txt" % m)
        if os.path.exists(src):
            shutil.copyfile(src, os.path.join(RESULTS, "delay-probe-%s.txt" % m))
    p3 = "office_id=%s;month=%s" % (params["office_id"], params["month"])
    csv_path = os.path.join(RESULTS, "results.csv")
    with open(csv_path + ".tmp", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["query", "client_station", "client_machine", "dataset", "delay", "delay_ms",
                    "run1_ms", "run2_ms", "run3_ms", "run4_ms", "run5_ms", "median_ms",
                    "rows", "params", "fdw_fetch_size", "load_id", "measured_at"])
        for m in ("off", "on"):
            for r in runs[m]["results"]:
                w.writerow([r["query"], r["client"], r["machine"], prep["dataset"], m,
                            cfg["delay_ms"] if m == "on" else 0] + ["%.3f" % t for t in r["times_ms"]] +
                           ["%.3f" % r["median_ms"], r["rows"], p3 if r["query"] == "Q3" else "",
                            cfg["fdw_fetch_size"], prep["load_id"], r["measured_at"]])
    os.replace(csv_path + ".tmp", csv_path)

    delayed = delayed_stations(cfg)
    n3 = {}
    on = {key(r["query"], r["client"]): r for r in runs["on"]["results"]}
    for r in runs["off"]["results"]:
        k = key(r["query"], r["client"])
        d = on[k]["median_ms"] - r["median_ms"]
        e = {"median_off_ms": r["median_ms"], "median_on_ms": on[k]["median_ms"],
             "delta_ms": round(d, 3),
             "delta_in_delay_units": (round(d / cfg["delay_ms"], 1) + 0.0) if cfg["delay_ms"] else None}
        n2 = prep["N2"].get(k)
        if n2:
            est = n2.get("round_trips_estimate_per_server", {})
            e["round_trips_to_delayed_servers_estimate"] = sum(v for s, v in est.items() if s in delayed)
            e["stations_touched"] = n2["stations_touched"]
        elif r["query"].startswith("probe_"):
            st = r["query"].split("_", 1)[1]
            e["round_trips_to_delayed_servers_estimate"] = 5 if st in delayed else 0
            e["note"] = "START TRANSACTION, DECLARE, FETCH, CLOSE, COMMIT: 5 round trips per FDW query"
        n3[k] = e
    probe_ok = all(n3["probe_%s@central" % s]["delta_ms"] > 3 * cfg["delay_ms"] for s in delayed)
    metrics = {
        "generated_at": queries.today(), "dataset": prep["dataset"], "load_id": prep["load_id"],
        "deploy": {"k": cfg["k"], "placement": cfg["placement"],
                   "hosts": {m: cfg["machines"][m]["host"] for m in cfg["machine_order"]},
                   "delay_ms": cfg["delay_ms"], "fdw_fetch_size": cfg["fdw_fetch_size"],
                   "delayed_stations": delayed},
        "method": "each (query, client) on its own new connection, %d runs, first discarded, median of "
                  "runs 2-5; client wall time of execute + fetch all rows, from the tools container on "
                  "central's machine. Sequence: delay off, measure; delay on, measure; delay off." % RUNS,
        "q3_params": params,
        "N1": prep["N1"], "N2": prep["N2"], "N3": n3, "N4": prep["N4"], "N5": prep["N5"],
        "delay_effect_visible_on_fdw_probe": probe_ok,
    }
    write_json(os.path.join(RESULTS, "metrics.json"), metrics)
    print("\n%-20s %10s %10s %10s %8s %8s" % ("query@client", "off ms", "on ms", "delta", "delta/d", "RT est"))
    for k, e in n3.items():
        print("%-20s %10.1f %10.1f %10.1f %8s %8s" % (k, e["median_off_ms"], e["median_on_ms"], e["delta_ms"],
              e["delta_in_delay_units"], e.get("round_trips_to_delayed_servers_estimate", "")))
    print("\nwrote results/results.csv (%d rows), results/metrics.json, results/q3_params.json, results/explain/ (%d files)"
          % (sum(len(v["results"]) for v in runs.values()), len(os.listdir(final_explain))))
    if not probe_ok:
        print("WARNING: the FDW probe did not slow down with the delay on: was the delay applied?")
        return 1
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("phase", choices=["prepare", "run", "finish"])
    ap.add_argument("--mode", choices=["off", "on"])
    a = ap.parse_args(argv)
    t0 = time.time()
    try:
        cfg = config.load()
        if a.phase == "prepare":
            prepare(cfg)
        elif a.phase == "run":
            if not a.mode:
                ap.error("run needs --mode off|on")
            run(cfg, a.mode)
        else:
            return finish(cfg)
    except (config.ConfigError, data.DataError, queries.QueryError, psycopg.Error, RuntimeError,
            OSError) as e:
        print("make bench: error: %s" % str(e).strip(), file=sys.stderr)
        return 1
    finally:
        print("(bench %s: %.1fs)" % (a.phase, time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
