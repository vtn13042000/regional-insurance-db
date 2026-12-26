"""Figures N1-N5 view (an extra beyond the assignment): GET /figures on the dashboard port.

One card per figure the assignment asks to explain (plan section 0.5, docs/RESULTS_NOTES.md).
Every number is either
  - "live, read now": a read-only query run when the card asks for it (N1 counts, N2 plans,
    N4 cross-region counts, N3 "measure now"), or
  - "measured by make bench": read from the files make bench wrote (results/metrics.json,
    results/results.csv, results/q3_params.json): N3 table, N4 prediction, N5 sizes.
The JSON of every endpoint says which, and the page labels each block with it.

This module never writes a file. "measure now" times Q1@north, Q2 and Q3 five times each on a
new connection (the make bench method: first run discarded, median of runs 2-5) and only
returns the numbers. Connections are the query page's (ridb/query_app.connect): read-only,
connect timeout 2 s, statement timeout. A station that does not answer gives an error in the
cards that need it; the other cards still render.

It is registered from ridb/query_app.py (guarded), so the dashboard code is unchanged.

GET /figures                    the page
GET /api/figures/meta           figure wording, measured-run metadata, files present, live load
GET /api/figures/n1             live: row counts per table and station, sum, reference, shares
GET /api/figures/n2             live: EXPLAIN (VERBOSE) of the six query/station pairs
GET /api/figures/n3             measured: results.csv medians, deltas, round-trip estimates
GET /api/figures/n3/measure     live: 5 runs of Q1@north, Q2, Q3 now, median of runs 2-5
GET /api/figures/n4             live: cross-region claims; measured: the 30% prediction
GET /api/figures/n5             measured: jsonb vs relational sizes
"""
import csv
import json
import os
import re
import statistics
import threading
import time

import psycopg
from flask import Blueprint, Response, jsonify

from ridb import bench, clock, config, data, db, queries, shell
from ridb import query_app as qa
from ridb.queries import QueryError

bp = Blueprint("figures_page", __name__)
CFG = qa.CFG
PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "figures_page.html")
RESULTS = os.path.join(config.ROOT, "results")
GENERATOR = os.path.join(config.ROOT, "datagen", "de05_insurance", "generate.py")
LIVE_TIMEOUT_MS = 15000
MEASURE_TIMEOUT_MS = 30000
MEASURE_ITEMS = [("Q1", "north"), ("Q2", "central"), ("Q3", "central")]
MEASURE_LOCK = threading.Lock()
N2_PAIRS = [(1, "north"), (1, "central"), (2, "central"), (3, "central"), (4, "central"), (5, "central")]
N3_ROWS = [("Q1", "north"), ("Q1", "central"), ("Q2", "central"), ("Q3", "central"),
           ("probe_north", "central"), ("probe_south", "central")]

# The professor's wording of each figure (assignment), quoted exactly.
FIGURE_VI = {
    "N1": "Số dòng từng mảnh — Vì sao có tỉ lệ đó và tổng số dòng khớp đối chứng.",
    "N2": "Số trạm mỗi truy vấn chạm — Đọc EXPLAIN (VERBOSE), chỉ ra Foreign Scan và điều kiện nào được đẩy xuống trạm xa.",
    "N3": "Thời gian Q1–Q3 khi không trễ và khi trễ 30 ms — Giải thích bằng số vòng khứ hồi và số trạm xa được chạm. Phân biệt trạm cùng máy với trạm trên máy B.",
    "N4": "Tỉ lệ dòng liên vùng — Vì sao các dòng này làm Q3 qua mạng theo thiết kế. Dự đoán điều gì xảy ra nếu tỉ lệ tăng lên 30%.",
    "N5": "Dung lượng jsonb so với bản quan hệ, có và không có GIN — Giải thích vì sao dung lượng chênh lệch.",
}


def _err(e):
    return qa.short(e) if isinstance(e, psycopg.Error) else str(e).strip()[:300]


# ---------------------------------------------------------------- measured files

def _read_json(name):
    p = os.path.join(RESULTS, name)
    if not os.path.exists(p):
        return None, "results/%s is missing (run make bench to create it)" % name
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f), None
    except (OSError, ValueError) as e:
        return None, "results/%s cannot be read: %s" % (name, e)


def _read_csv(name):
    p = os.path.join(RESULTS, name)
    if not os.path.exists(p):
        return None, "results/%s is missing (run make bench to create it)" % name
    try:
        with open(p, encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f)), None
    except (OSError, csv.Error) as e:
        return None, "results/%s cannot be read: %s" % (name, e)


def measured_source(m):
    """The label of every number read from the files make bench wrote."""
    if not m:
        return None
    return {"kind": "measured",
            "label": "measured by make bench on %s, load %s, k = %s" % (
                clock.day_of(m.get("generated_at")), m.get("load_id"), (m.get("deploy") or {}).get("k")),
            "generated_at": m.get("generated_at"), "load_id": m.get("load_id"),
            "dataset": m.get("dataset"), "k": (m.get("deploy") or {}).get("k"),
            "method": m.get("method")}


def live_source():
    return {"kind": "live", "label": "live, read now", "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def live_stamp():
    """The load stamp of the running databases (reference), for the live labels."""
    try:
        with qa.connect("reference", qa.PING_TIMEOUT_MS) as c:
            return bench.stamp_of(c) or {}, None
    except psycopg.Error as e:
        return {}, "reference: %s" % _err(e)


def generator_weights():
    """SITES and WEIGHTS as written in the generator (read as text, never imported or changed)."""
    try:
        with open(GENERATOR, encoding="utf-8") as f:
            txt = f.read()
        sites = json.loads(re.search(r"^SITES\s*=\s*(\[[^\]]*\])", txt, re.M).group(1))
        weights = json.loads(re.search(r"^WEIGHTS\s*=\s*(\[[^\]]*\])", txt, re.M).group(1))
        return dict(zip(sites, weights)), None
    except (OSError, AttributeError, ValueError) as e:
        return None, "generator weights not readable: %s" % e


# ---------------------------------------------------------------- live helpers

def _per_station(fn, services):
    """Run fn(svc) for every service in parallel; {svc: {"ok": .., "value"|"error": ..}}."""
    futs = {s: qa.POOL.submit(fn, s) for s in services}
    out = {}
    for s, f in futs.items():
        try:
            out[s] = {"ok": True, "value": f.result()}
        except (psycopg.Error, QueryError) as e:
            out[s] = {"ok": False, "error": "%s: %s" % (s, _err(e))}
    return out


def _q3_params_live():
    try:
        return qa.q3_rule(), None
    except (psycopg.Error, QueryError, data.DataError, config.ConfigError) as e:
        return None, "Q3 parameters need the reference database: %s" % _err(e)


# ---------------------------------------------------------------- N1

def _counts(svc):
    with qa.connect(svc, LIVE_TIMEOUT_MS) as c:
        return {t: c.execute("SELECT count(*) FROM %s" % t).fetchone()[0]
                for t in config.CATALOGS + config.FRAGMENTED}


def n1():
    res = _per_station(_counts, config.DB_SERVICES)
    stamp, _ = live_stamp()
    weights, werr = generator_weights()
    summary, serr = None, None
    try:
        summary = data.load_summary(stamp.get("size") or db.resolve_size(CFG, None))
    except (data.DataError, config.ConfigError, OSError) as e:
        serr = str(e)
    tables = []
    for t in config.FRAGMENTED + config.CATALOGS:
        frag = t in config.FRAGMENTED
        row = {"table": t, "kind": "fragmented" if frag else "replicated"}
        for s in config.DB_SERVICES:
            row[s] = res[s]["value"][t] if res[s]["ok"] else None
        have = all(res[s]["ok"] for s in config.STATIONS)
        if frag:
            row["sum"] = sum(row[s] for s in config.STATIONS) if have else None
            row["share"] = {s: round(100.0 * row[s] / row["sum"], 2) for s in config.STATIONS} if have and row["sum"] else None
            row["equal"] = (row["sum"] == row["reference"]) if have and res["reference"]["ok"] else None
        else:
            row["equal"] = all(row[s] == row["reference"] for s in config.STATIONS) if have and res["reference"]["ok"] else None
        row["summary_json"] = (summary or {}).get("rows", {}).get(t)
        tables.append(row)
    return {"source": dict(live_source(), load_id=stamp.get("load_id"), dataset=stamp.get("size"),
                           how="SELECT count(*) on each station and on the reference, direct connections, no postgres_fdw"),
            "tables": tables, "errors": {s: r["error"] for s, r in res.items() if not r["ok"]},
            "generator_weights": {k: round(100 * v, 1) for k, v in weights.items()} if weights else None,
            "generator_weights_error": werr,
            "summary_json_note": "generator summary.json (the generated data, before any row inserted later, e.g. by D7)",
            "summary_json_error": serr}


# ---------------------------------------------------------------- N2

def _explain_pair(pair, params):
    qn, on = pair
    sql_text = queries.render(qn, on, params)
    with qa.connect(on, LIVE_TIMEOUT_MS) as conn:
        conn.prepare_threshold = None
        plan = queries.explain(conn, sql_text, analyze=False, fmt="json")
    t = qa.tree(plan["Plan"], on, False)
    summ = qa.estimated_summary(plan, on)
    fs = []
    for lf in qa.leaves(t):
        if lf.get("kind") == "foreign":
            fs.append({"station": lf.get("station"),
                       "relation": ("%s.%s" % (lf["schema"], lf["relation"])) if lf.get("schema") else lf.get("relation"),
                       "pushed_down": lf.get("pushed_down_where"), "remote_sql": lf.get("remote_sql")})
    local = [lf.get("relation") for lf in qa.leaves(t) if lf.get("kind") == "local"]
    return {"q": qn, "on": on, "key": "Q%d@%s" % (qn, on), "stations_touched": summ["stations_touched"],
            "foreign_scan_count": len(fs), "foreign_scans": fs, "local_scans": local,
            "query_link": "/query?q=%d&on=%s&run=1" % (qn, on)}


def n2():
    params, perr = _q3_params_live()
    m, merr = _read_json("metrics.json")
    futs = [(p, qa.POOL.submit(_explain_pair, p, params)) for p in N2_PAIRS if not (p[0] == 3 and not params)]
    rows = []
    for p, f in futs:
        try:
            rows.append(f.result())
        except (psycopg.Error, QueryError) as e:
            rows.append({"q": p[0], "on": p[1], "key": "Q%d@%s" % p, "error": "%s: %s" % (p[1], _err(e))})
    if not params:
        rows.insert(3, {"q": 3, "on": "central", "key": "Q3@central", "error": perr})
    measured = {}
    for r in rows:
        mm = ((m or {}).get("N2") or {}).get(r["key"])
        if mm:
            measured[r["key"]] = {"stations_touched": mm.get("stations_touched"),
                                  "foreign_scan_count": len(mm.get("foreign_scans") or [])}
    return {"source": dict(live_source(), how="EXPLAIN (VERBOSE, FORMAT JSON) on the station that runs the "
                                             "query, without ANALYZE (the same plan tree as on /query)"),
            "q3_params": params, "pairs": rows,
            "measured": {"source": measured_source(m), "pairs": measured} if m else None,
            "measured_error": merr}


# ---------------------------------------------------------------- N3

def n3():
    rows, cerr = _read_csv("results.csv")
    m, merr = _read_json("metrics.json")
    out = {"source": measured_source(m) if m else {"kind": "measured", "label": "measured by make bench (metrics.json missing)"},
           "files": ["results/results.csv", "results/metrics.json"], "errors": [e for e in (cerr, merr) if e],
           "method": (m or {}).get("method"), "delay_ms": CFG["delay_ms"], "rows": []}
    if rows is None:
        return out
    try:
        _n3_rows(out, rows, m)
    except (KeyError, ValueError, TypeError) as e:     # a results.csv without the expected columns
        out["rows"] = []
        out["errors"].append("results/results.csv has an unexpected format (%s: %s)" % (e.__class__.__name__, e))
    return out


def _n3_rows(out, rows, m):
    by = {(r["query"], r["client_station"], r["delay"]): r for r in rows}
    n3m = (m or {}).get("N3") or {}
    for name, client in N3_ROWS:
        off, on = by.get((name, client, "off")), by.get((name, client, "on"))
        if not off or not on:
            continue
        dms = float(on["delay_ms"] or CFG["delay_ms"])
        mo, mn = float(off["median_ms"]), float(on["median_ms"])
        k = "%s@%s" % (name, client)
        rt = (n3m.get(k) or {}).get("round_trips_to_delayed_servers_estimate")
        delta = mn - mo
        out["rows"].append({
            "key": k, "query": name, "client": client, "machine": off["client_machine"],
            "median_off_ms": mo, "median_on_ms": mn, "delta_ms": round(delta, 3),
            "delta_in_delay_units": round(delta / dms, 1) + 0.0, "round_trips_estimate": rt,   # + 0.0: no "-0.0"
            "delta_per_round_trip_ms": round(delta / rt, 1) if rt else None,
            "runs_off_ms": [float(off["run%d_ms" % i]) for i in range(1, 6)],
            "runs_on_ms": [float(on["run%d_ms" % i]) for i in range(1, 6)],
            "rows": int(off["rows"]), "params": off.get("params") or "",
            "load_id": off.get("load_id"), "measured_at": off.get("measured_at"),
            "metrics_delta_ms": (n3m.get(k) or {}).get("delta_ms")})
    out["delayed_stations"] = ((m or {}).get("deploy") or {}).get("delayed_stations")


def measure_now():
    """5 runs per item on a new connection, first discarded, median of runs 2-5 (bench method).
    Nothing is written; Q3 uses the saved parameters (results/q3_params.json) when present."""
    if not MEASURE_LOCK.acquire(blocking=False):
        return {"ok": False, "error": "a measurement is already running"}, 409
    try:
        t0 = time.perf_counter()
        params, perr = _read_json("q3_params.json")
        how = "results/q3_params.json (the parameters make bench used)"
        if params is None:
            params, perr2 = _q3_params_live()
            how = "the Q3 rule, read now (results/q3_params.json missing)"
            if params is None:
                perr = perr2
        delay = qa.delay_now()
        items = []
        for name, client in MEASURE_ITEMS:
            it = {"key": "%s@%s" % (name, client), "query": name, "client": client}
            if name == "Q3" and not params:
                it["error"] = perr
                items.append(it)
                continue
            sql_text = bench.item_sql(name, client, params)
            times, counts = [], set()
            try:
                with qa.connect(client, MEASURE_TIMEOUT_MS) as c:
                    c.prepare_threshold = None
                    for _ in range(bench.RUNS):
                        _, rows, ms = queries.execute(c, sql_text)
                        times.append(round(ms, 3))
                        counts.add(len(rows))
                it.update(times_ms=times, median_ms=round(statistics.median(times[1:]), 3),
                          rows=sorted(counts))
            except psycopg.Error as e:
                it.update(times_ms=times, error="%s: %s" % (client, _err(e)))
            items.append(it)
        return {"ok": all("error" not in i for i in items), "source": live_source(),
                "method": "each item on its own new connection, %d runs, first discarded, median of runs "
                          "2-%d (the make bench method); nothing is written to results/" % (bench.RUNS, bench.RUNS),
                "delay": delay, "q3_params": params, "q3_params_from": how, "items": items,
                "total_s": round(time.perf_counter() - t0, 1)}, 200
    finally:
        MEASURE_LOCK.release()


# ---------------------------------------------------------------- N4

Q3_COUNT = ("SELECT count(*) FROM claim WHERE office_id = %s AND claim_date >= %s::date "
            "AND claim_date < (%s::date + INTERVAL '1 month')::date")


def n4():
    params, perr = _q3_params_live()

    def station(svc):
        with qa.connect(svc, LIVE_TIMEOUT_MS) as c:
            rows = c.execute(bench.N4_STATION).fetchall()
            out = {"by_office_region": {r[0]: r[1] for r in rows},
                   "claims": sum(r[1] for r in rows), "cross_region": sum(r[2] for r in rows)}
            if params:
                ms = queries.month_start(params["month"])
                out["q3_rows"] = c.execute(Q3_COUNT, (params["office_id"], ms, ms)).fetchone()[0]
            return out

    res = _per_station(station, config.STATIONS)
    stamp, _ = live_stamp()
    per = {}
    for s in config.STATIONS:
        if res[s]["ok"]:
            v = res[s]["value"]
            per[s] = dict(v, rate=round(100.0 * v["cross_region"] / v["claims"], 2) if v["claims"] else None)
    allok = len(per) == len(config.STATIONS)
    out = {"source": dict(live_source(), load_id=stamp.get("load_id"),
                          how="on each station directly: claims joined to office, policy, policyholder "
                              "(the make bench query); cross-region = office.region <> home_region"),
           "per_station": per, "errors": {s: r["error"] for s, r in res.items() if not r["ok"]},
           "q3_params": params, "q3_params_error": perr}
    if allok:
        claims = sum(per[s]["claims"] for s in per)
        cross = sum(per[s]["cross_region"] for s in per)
        so = {s: per[s]["by_office_region"].get("south", 0) for s in per}
        out["totals"] = {"claims": claims, "cross_region": cross,
                         "rate": round(100.0 * cross / claims, 2) if claims else None}
        out["southern_office_claims"] = {"stored_on": so, "total": sum(so.values()),
                                         "stored_outside_south": sum(so.values()) - so["south"],
                                         "share_outside_south": round(100.0 * (sum(so.values()) - so["south"]) / sum(so.values()), 2) if sum(so.values()) else None}
        if params:
            q3 = {s: per[s]["q3_rows"] for s in per}
            out["q3"] = {"stored_on": q3, "rows": sum(q3.values()), "stored_outside_south": sum(q3.values()) - q3["south"]}
    m, merr = _read_json("metrics.json")
    n4m = (m or {}).get("N4") or {}
    out["prediction"] = {"source": measured_source(m), "label": "PREDICTION, not measured",
                         "prediction_30pct": n4m.get("prediction_30pct"),
                         "measured_rate": n4m.get("rate"),
                         "measured_q3": n4m.get("q3"),
                         "measured_southern_office_claims": n4m.get("southern_office_claims")} if m else None
    out["prediction_error"] = merr
    return out


# ---------------------------------------------------------------- N5

def n5():
    m, merr = _read_json("metrics.json")
    if not m:
        return {"error": merr}
    return {"source": measured_source(m), "N5": m.get("N5"), "file": "results/metrics.json"}


# ---------------------------------------------------------------- routes

@bp.get("/api/figures/meta")
def api_meta():
    m, merr = _read_json("metrics.json")
    stamp, serr = live_stamp()
    files = {}
    for name in ("metrics.json", "results.csv", "q3_params.json"):
        p = os.path.join(RESULTS, name)
        files[name] = {"present": os.path.exists(p),
                       "mtime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(os.path.getmtime(p))) if os.path.exists(p) else None}
    explain_dir = os.path.join(RESULTS, "explain")
    files["explain/*.txt"] = {"present": os.path.isdir(explain_dir),
                              "count": len([f for f in os.listdir(explain_dir) if f.endswith(".txt")]) if os.path.isdir(explain_dir) else 0}
    return jsonify({"figures": FIGURE_VI, "measured": measured_source(m), "measured_error": merr,
                    "files": files, "live_load": {"load_id": stamp.get("load_id"), "dataset": stamp.get("size"),
                                                  "loaded_at": stamp.get("loaded_at")},
                    "live_load_error": serr, "delay_ms": CFG["delay_ms"], "fdw_fetch_size": CFG["fdw_fetch_size"],
                    "stations": {s: qa.station_info(s) for s in config.DB_SERVICES},
                    "apps": qa.station_info_apps()})


@bp.get("/api/figures/n1")
def api_n1():
    return jsonify(n1())


@bp.get("/api/figures/n2")
def api_n2():
    return jsonify(n2())


@bp.get("/api/figures/n3")
def api_n3():
    return jsonify(n3())


@bp.get("/api/figures/n3/measure")
def api_n3_measure():
    res, code = measure_now()
    return jsonify(res), code


@bp.get("/api/figures/n4")
def api_n4():
    return jsonify(n4())


@bp.get("/api/figures/n5")
def api_n5():
    return jsonify(n5())


@bp.get("/figures")
def page():
    with open(PAGE_FILE, encoding="utf-8") as f:
        return Response(shell.wrap(f.read(), "figures"), mimetype="text/html")
