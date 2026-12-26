"""Query page (an extra beyond the assignment): GET /query on the dashboard port.

Shows in the browser what `make query` shows in the terminal: run one of the fixed queries
Q1-Q5 on a chosen station, compare the rows with the reference, and draw which databases the
rows were retrieved from (a retrieval graph built from EXPLAIN (VERBOSE, FORMAT JSON) and the
plan tree itself).

This module is a Flask blueprint registered on the dashboard app (ridb/dash_app.py). It is kept
apart from the dashboard's own code path: the dashboard pollers read each station directly and
never use postgres_fdw; this page runs the coordinator queries (through postgres_fdw on
central) only when someone presses Run. It reuses ridb/queries.py for the SQL (rendering, Q3
parameter rule, EXPLAIN, plan summary, round-trip estimate, comparison).

Read-only: only the five fixed SELECTs and EXPLAIN of them, on connections opened with
default_transaction_read_only=on. There is no free SQL input. Timeouts: connect 2 s, ping 2 s,
query 30 s; a stopped station makes the coordinator query fail after postgres_fdw's
tcp_user_timeout (3 s, see ridb/link.py), so the page answers within a few seconds.

GET /query                       the page (vanilla JS + SVG, no external resources)
GET /api/query/meta              queries, stations per machine, southern offices, Q3 rule choice
GET /api/query?q=3&on=central&analyze=1[&office=27&month=2025-01]
                                 run it; JSON with rows, comparison, plan tree, retrieval graph
"""
import concurrent.futures
import copy
import datetime
import decimal
import json
import os
import re
import threading
import time

import psycopg
from flask import Blueprint, Response, jsonify, request

from ridb import config, data, db, queries
from ridb.queries import QueryError

bp = Blueprint("query_page", __name__)
CFG = config.load()

CONNECT_TIMEOUT_S = 2
PING_TIMEOUT_MS = 2000
QUERY_TIMEOUT_MS = 30000
PROBE_TIMEOUT_MS = 5000
ROW_LIMIT = 50
# where each query may run: the coordinator (central, all_* views through postgres_fdw) or a
# single station on its own local fragment (north / south). Q1's home is north (no FDW).
RUN_ON = ["central", "north", "south"]
PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "query_page.html")
POOL = concurrent.futures.ThreadPoolExecutor(max_workers=12, thread_name_prefix="qpage")
SLOTS = threading.BoundedSemaphore(2)      # at most 2 runs at a time (double clicks, two tabs)


def connect(svc, statement_timeout_ms=QUERY_TIMEOUT_MS):
    s = CFG["services"][svc]
    return psycopg.connect(host=s["host"], port=s["port"], dbname=CFG["db"]["name"],
                           user=CFG["db"]["user"], password=config.password(),
                           connect_timeout=CONNECT_TIMEOUT_S, autocommit=True,
                           application_name="ridb-query-page", tcp_user_timeout=3000,
                           keepalives=1, keepalives_idle=2, keepalives_interval=1, keepalives_count=2,
                           options="-c statement_timeout=%d -c default_transaction_read_only=on "
                                   "-c client_min_messages=warning" % statement_timeout_ms)


def short(e):
    diag = getattr(e, "diag", None)
    msg = (diag.message_primary if diag is not None and diag.message_primary else str(e)).strip()
    detail = diag.message_detail if diag is not None and diag.message_detail else ""
    text = msg + ((" | " + detail.strip()) if detail else "")
    return " | ".join(x.strip() for x in text.splitlines() if x.strip())[:400] or e.__class__.__name__


def jsonable(v):
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v
    if isinstance(v, decimal.Decimal):
        return str(v)                         # exact, printed as make query prints it
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    if isinstance(v, (dict, list)):
        return json.loads(json.dumps(v, default=str))
    return str(v)


def station_info(svc):
    s = CFG["services"][svc]
    return {"station": svc, "machine": s["machine"], "host": s["host"], "port": s["port"],
            "address": "%s:%d" % (s["host"], s["port"])}


def machines():
    out = []
    for name in sorted(CFG["machines"]):
        out.append({"machine": name, "host": CFG["machines"][name]["host"],
                    "stations": config.machine_services(CFG, name),
                    "apps": name == CFG["apps_machine"]})
    return out


# ---------------------------------------------------------------- station state and delay

def ping(svc):
    t = time.perf_counter()
    try:
        with connect(svc, PING_TIMEOUT_MS) as c:
            c.execute("SELECT 1").fetchone()
        return {"up": True, "ms": round((time.perf_counter() - t) * 1000, 1), "error": None}
    except psycopg.Error as e:
        return {"up": False, "ms": round((time.perf_counter() - t) * 1000, 1), "error": short(e)}


def delay_probe(pings):
    """Is the 30 ms delay on? The netem qdisc lives in central's container, which this app
    cannot see, so it is measured: one postgres_fdw query from central to each station on
    another machine, on a new session (connection setup + the query = more than 10 round
    trips). Off it takes a few ms; on, more than 10 x delay_ms. Threshold 3 x delay_ms."""
    ms_cfg = CFG["delay_ms"]
    central_m = CFG["placement"]["central"]
    remote = [s for s in config.STATIONS if CFG["placement"][s] != central_m]
    out = {"delay_ms": ms_cfg, "remote_stations": remote,
           "delayed_hosts": config.remote_station_hosts(CFG), "probe": {}, "state": "unknown",
           "how": "measured: SELECT 1 FROM <station>.policyholder LIMIT 1 on central (postgres_fdw, "
                  "new session); on if slower than 3 x delay_ms"}
    if not remote:
        out["state"] = "n/a"
        return out
    if not pings["central"].result()["up"]:
        out["error"] = "central is down"
        return out
    states = []
    for s in remote:
        if not pings[s].result()["up"]:
            out["probe"][s] = {"ms": None, "error": "%s is down" % s}
            continue
        try:
            with connect("central", PROBE_TIMEOUT_MS) as c:
                t = time.perf_counter()
                c.execute("SELECT 1 FROM %s.policyholder LIMIT 1" % s).fetchall()
                ms = (time.perf_counter() - t) * 1000
            out["probe"][s] = {"ms": round(ms, 1)}
            states.append("on" if ms > 3 * ms_cfg else "off")
        except psycopg.Error as e:
            out["probe"][s] = {"ms": None, "error": short(e)}
    if states:
        out["state"] = "on" if "on" in states else "off"
    return out


# ---------------------------------------------------------------- plan -> tree and scans

SCAN_TYPES = ("Seq Scan", "Index Scan", "Index Only Scan", "Bitmap Heap Scan", "Bitmap Index Scan",
              "Tid Scan", "Tid Range Scan", "Sample Scan")


def _short_list(v, n=3):
    if isinstance(v, list):
        return ", ".join(v[:n]) + (" …" if len(v) > n else "")
    return v


def _total_rows(n, key="Actual Rows"):
    if key not in n:
        return None
    loops = int(n.get("Actual Loops", 1) or 1)
    return int(round(float(n[key]) * loops))


def tree(n, on, analyze):
    """One plan node as the page draws it. Leaves (scans) carry the station they read."""
    nt = n.get("Node Type", "?")
    out = {"type": nt, "detail": [], "children": []}
    if n.get("Join Type"):
        out["type"] = "%s (%s)" % (nt, n["Join Type"])
    if n.get("Strategy") and nt == "Aggregate":
        out["type"] = "Aggregate (%s)" % n["Strategy"]
    for key, label in (("Hash Cond", "hash cond"), ("Merge Cond", "merge cond"),
                       ("Join Filter", "join filter"), ("Group Key", "group by"),
                       ("Sort Key", "sort by"), ("Filter", "filter"), ("Index Cond", "index cond"),
                       ("Subplan Name", "subplan"), ("CTE Name", "CTE"),
                       ("Function Name", "function")):
        if n.get(key):
            out["detail"].append("%s: %s" % (label, _short_list(n[key])))
    if analyze and "Actual Rows" in n:
        out["rows"] = _total_rows(n)
        out["loops"] = int(n.get("Actual Loops", 1) or 1)
    out["plan_rows"] = int(n.get("Plan Rows", 0) or 0)
    if nt == "Foreign Scan":
        st = n.get("Schema")
        if st:
            rel, sts = n.get("Relation Name"), [st]
        else:                                   # join pushed down: no single relation
            rel = n.get("Relations", "")
            sts = sorted({s for s in config.STATIONS if re.search(r"\b%s\." % s, rel or "")})
        remote = n.get("Remote SQL", "")
        m = re.search(r"\sWHERE\s(.*)$", remote, re.S)
        out.update(kind="foreign", station=sts[0] if len(sts) == 1 else ",".join(sts), relation=rel,
                   schema=st, remote_sql=remote, pushed_down_where=m.group(1).strip() if m else None,
                   filter_on_coordinator=n.get("Filter"))
        if analyze and "Actual Rows" in n:
            out["rows_fetched"] = out["rows"] + int(round(
                float(n.get("Rows Removed by Filter", 0) or 0) * out["loops"]))
    elif nt in SCAN_TYPES or (n.get("Relation Name") and n.get("Schema", "public") == "public"):
        out.update(kind="local", station=on, relation=n.get("Relation Name") or n.get("Index Name"),
                   schema=n.get("Schema", "public"), index=n.get("Index Name"))
    elif nt in ("Function Scan", "Values Scan", "Result", "WorkTable Scan", "CTE Scan",
                "Subquery Scan") and not n.get("Plans"):
        out.update(kind="compute", station=on)
    else:
        out["kind"] = "inner"
    for ch in n.get("Plans", []) or []:
        out["children"].append(tree(ch, on, analyze))
    return out


def leaves(t):
    if t.get("kind") in ("foreign", "local", "compute"):
        yield t
    for ch in t["children"]:
        for x in leaves(ch):
            yield x


def estimated_summary(plan, on):
    """Round trips when no ANALYZE was run: the same estimate (queries.plan_summary), fed with
    the planner's row estimates and one loop per scan."""
    p = copy.deepcopy(plan)
    for n in queries.walk(p["Plan"]):
        if n.get("Node Type") == "Foreign Scan":
            n["Actual Rows"] = n.get("Plan Rows", 0)
            n["Actual Loops"] = 1
    return queries.plan_summary(p, fetch_size=CFG["fdw_fetch_size"], svc=on)


def graph(on, t, summ, pings, delay, analyze, failed_station):
    """Per station: is it read, how (local / Foreign Scan), rows, pushed-down WHERE, and
    whether the hop from the station running the query crosses the LAN (and is delayed)."""
    on_m = CFG["services"][on]["machine"]
    lv = list(leaves(t)) if t else []
    rt = summ.get("round_trips_estimate_per_server", {}) if summ else {}
    out = {}
    for s in config.DB_SERVICES:
        info = station_info(s)
        p = pings[s]
        scans = [x for x in lv if x.get("station") == s and x["kind"] != "compute"]
        node = dict(info, up=p["up"], ping_ms=p["ms"], error=p["error"],
                    runs_query=(s == on), touched=bool(scans), scans=[],
                    role="reference" if s == "reference" else "station")
        if s == failed_station and node["up"]:
            node["error"] = node["error"] or "named in the query error"
        for x in scans:
            node["scans"].append({k: x.get(k) for k in (
                "kind", "type", "relation", "rows", "rows_fetched", "plan_rows", "loops",
                "remote_sql", "pushed_down_where", "filter_on_coordinator", "index")})
        if scans:
            kinds = {x["kind"] for x in scans}
            node["access"] = "foreign" if kinds == {"foreign"} else "local" if kinds == {"local"} else "mixed"
            if analyze:
                node["rows_read"] = sum((x.get("rows_fetched") if x["kind"] == "foreign" else x.get("rows")) or 0
                                        for x in scans)
            else:
                node["rows_read_estimate"] = sum(x.get("plan_rows") or 0 for x in scans)
            node["lan_hop"] = info["machine"] != on_m
            node["delayed"] = (node["lan_hop"] and on == "central" and delay.get("state") == "on"
                               and info["host"] in delay.get("delayed_hosts", []))
            if s in rt:
                node["round_trips"] = rt[s]
                node["round_trips_basis"] = "EXPLAIN ANALYZE rows" if analyze else "planner row estimate"
        out[s] = node
    return out


# ---------------------------------------------------------------- the run

def q3_rule(office=None, month=None):
    with connect("reference") as ref:
        stamp = ref.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
                            "WHERE datname = current_database()").fetchone()[0]
        size = json.loads(stamp)["size"] if stamp else db.resolve_size(CFG, None)
        gen_max = db.generator_maxima(data.load_summary(size))["claim_id"]
        return queries.q3_params(ref, gen_max, office, month)


def stored_on(ids, pings):
    """claim_id -> station, asked on each station directly (no FDW), as make query does."""
    where, skipped = {}, []
    for s in config.STATIONS:
        if not pings[s].result()["up"]:
            skipped.append(s)
            continue
        try:
            with connect(s) as c:
                for (cid,) in c.execute("SELECT claim_id FROM claim WHERE claim_id = ANY(%s)", (list(ids),)):
                    where.setdefault(cid, []).append(s)
        except psycopg.Error as e:
            skipped.append("%s (%s)" % (s, short(e)))
    return where, skipped


def run(qn, on, analyze, office, month):
    t_start = time.perf_counter()
    res = {"q": qn, "title": queries.QUERIES[qn]["title"], "on": on, "on_where": db.where(CFG, on),
           "home": queries.QUERIES[qn]["home"], "analyze": analyze,
           "mode": "coordinator: all_<table> views over postgres_fdw" if queries.is_global(on)
           else "local tables of %s only (no postgres_fdw)" % on,
           "fdw_fetch_size": CFG["fdw_fetch_size"], "ok": False, "error": None,
           "machines": machines(), "apps": station_info_apps()}
    pings = {s: POOL.submit(ping, s) for s in config.DB_SERVICES}
    params = None
    if qn == 3:
        try:
            params = q3_rule(office, month)
        except psycopg.Error as e:
            res["error"] = "Q3 parameters need the reference database: %s" % short(e)
    res["params"] = params
    sql_text = queries.render(qn, on, params) if (qn != 3 or params) else None
    res["sql"] = sql_text
    probe = POOL.submit(delay_probe, pings)
    cols = rows = None
    failed_station = None
    if sql_text:
        try:
            with connect(on) as conn:
                conn.prepare_threshold = None
                cols, rows, ms = queries.execute(conn, sql_text)
            res["ms"] = round(ms, 1)
        except psycopg.Error as e:
            res["error"] = "Q%d on %s: ERROR (no result): %s" % (qn, on, short(e))
            m = re.search(r'server "(\w+)"', str(e))
            failed_station = m.group(1) if m else (on if isinstance(e, psycopg.OperationalError)
                                                    and "connection" in str(e).lower() else None)
    res["failed_station"] = failed_station

    # plan (ANALYZE only if the query itself ran: a dead remote would fail it a second time),
    # the reference comparison and the storing station of each claim, in parallel
    def plan_job():
        if not sql_text:
            return None, None, "no SQL (see the error)"
        if not pings[on].result()["up"]:
            return None, None, "%s is down: no plan" % on
        use_analyze = analyze and rows is not None
        try:
            with connect(on) as conn:
                conn.prepare_threshold = None
                p = queries.explain(conn, sql_text, analyze=use_analyze, fmt="json")
            return p, use_analyze, None
        except psycopg.Error as e:
            return None, use_analyze, short(e)

    def ref_job():
        if rows is None or on == "reference":
            return None
        try:
            with connect("reference") as ref:
                rcols, rrows, _ = queries.execute(ref, queries.render(qn, "reference", params))
        except psycopg.Error as e:
            return {"status": "ERROR", "error": "reference: %s" % short(e)}
        cmp = queries.compare(cols, rows, rcols, rrows)
        out = {"status": "IDENTICAL" if cmp["identical"] else "DIFFERENT",
               "reference_rows": cmp["reference_rows"], "rows": cmp["rows"],
               "missing": len(cmp["missing"]), "extra": len(cmp["extra"]),
               "missing_examples": [[jsonable(v) for v in r] for r in cmp["missing"][:5]],
               "extra_examples": [[jsonable(v) for v in r] for r in cmp["extra"][:5]]}
        if cmp["missing"] and "claim_id" in rcols:
            ci = rcols.index("claim_id")
            out["_missing_ids"] = [r[ci] for r in cmp["missing"]]
        if not cmp["identical"]:
            out["text"] = "DIFFERENT: reference %d rows, %s %d rows; missing %d, extra %d" % (
                out["reference_rows"], on, out["rows"], out["missing"], out["extra"])
        else:
            out["text"] = "IDENTICAL (%d rows, same columns, same order)" % out["reference_rows"]
        return out

    def stored_job():
        if rows is None or "claim_id" not in cols:
            return None
        return stored_on([r[cols.index("claim_id")] for r in rows], pings)

    f_plan, f_ref, f_st = POOL.submit(plan_job), POOL.submit(ref_job), POOL.submit(stored_job)
    plan, used_analyze, plan_err = f_plan.result()
    res["comparison"] = f_ref.result()
    miss_ids = (res["comparison"] or {}).pop("_missing_ids", None)
    if miss_ids:
        # where the rows missing from this station's answer are stored (asked directly)
        where, _ = stored_on(miss_ids, pings)
        by = {}
        for cid in miss_ids:
            for s in where.get(cid, ["unknown"]):
                by[s] = by.get(s, 0) + 1
        res["comparison"]["missing_by_storing_station"] = by
    st = f_st.result()
    delay = probe.result()
    res["delay"] = delay
    res["stations"] = None

    if rows is not None:
        res["ok"] = True
        res["row_count"] = len(rows)
        res["columns"] = list(cols) + (["stored_on"] if st else [])
        shown = []
        by = None
        if st:
            where, skipped = st
            by = {s: 0 for s in config.STATIONS}
            by["unknown"] = 0
            ci = cols.index("claim_id")
            for r in rows:
                w = where.get(r[ci])
                if w:
                    for s in w:
                        by[s] += 1
                else:
                    by["unknown"] += 1
            if not by["unknown"]:
                del by["unknown"]
            res["stored_on_skipped"] = skipped
        for r in rows[:ROW_LIMIT]:
            vals = [jsonable(v) for v in r]
            if st:
                vals.append(",".join(st[0].get(r[cols.index("claim_id")], ["?"])))
            shown.append(vals)
        res["rows"] = shown
        res["rows_shown"] = len(shown)
        res["rows_by_storing_station"] = by
        if "cross_region" in cols:
            res["cross_region_rows"] = sum(1 for r in rows if r[cols.index("cross_region")])
    pings_r = {s: f.result() for s, f in pings.items()}
    t = summ = None
    if plan:
        t = tree(plan["Plan"], on, used_analyze)
        if used_analyze:
            summ = queries.plan_summary(plan, fetch_size=CFG["fdw_fetch_size"], svc=on)
            summ["round_trips_basis"] = "EXPLAIN ANALYZE rows"
        else:
            summ = estimated_summary(plan, on)
            summ["round_trips_basis"] = "planner row estimate (run with ANALYZE for actual rows)"
            for fs in summ["foreign_scans"]:
                for k in ("actual_rows", "rows_fetched", "loops"):
                    fs.pop(k, None)
        summ["foreign_scan_count"] = len(summ["foreign_scans"])
        res["plan_kind"] = "EXPLAIN (%sVERBOSE, FORMAT JSON)" % ("ANALYZE, " if used_analyze else "")
        if analyze and not used_analyze:
            res["plan_note"] = "ANALYZE skipped: the query failed, so the plan is EXPLAIN without ANALYZE"
        if used_analyze:
            res["plan_ms"] = {"planning": plan.get("Planning Time"), "execution": plan.get("Execution Time")}
    res["plan_error"] = plan_err
    res["plan"] = t
    res["summary"] = summ
    res["stations"] = graph(on, t, summ, {s: pings_r[s] for s in pings_r}, delay,
                            bool(used_analyze), failed_station)
    res["total_ms"] = round((time.perf_counter() - t_start) * 1000, 1)
    return res


def station_info_apps():
    m = CFG["apps_machine"]
    host = CFG["machines"][m]["host"]
    return {"machine": m, "host": host, "dash": "http://%s:%d/" % (host, CFG["ports"]["dash"]),
            "entry": "http://%s:%d/" % (host, CFG["ports"]["entry"]),
            "query": "http://%s:%d/query" % (host, CFG["ports"]["dash"])}


def _flag(v):
    return str(v).lower() in ("1", "true", "yes", "on")


# ---------------------------------------------------------------- routes

@bp.get("/api/query")
def api_query():
    try:
        qn = int(str(request.args.get("q", "")).lower().lstrip("q"))
    except ValueError:
        return jsonify({"ok": False, "error": "q must be 1..5"}), 400
    if qn not in queries.QUERIES:
        return jsonify({"ok": False, "error": "q must be 1..5"}), 400
    on = request.args.get("on") or queries.QUERIES[qn]["home"]
    if on not in RUN_ON:
        return jsonify({"ok": False, "error": "on must be one of %s" % ", ".join(RUN_ON)}), 400
    office = request.args.get("office") or None
    month = request.args.get("month") or None
    if qn != 3:
        office = month = None
    if not SLOTS.acquire(timeout=60):
        return jsonify({"ok": False, "error": "busy: two queries are already running"}), 503
    try:
        res = run(qn, on, _flag(request.args.get("analyze")), office, month)
    except QueryError as e:
        return jsonify({"ok": False, "error": str(e)}), 400
    finally:
        SLOTS.release()
    return jsonify(res)


@bp.get("/api/query/meta")
def api_meta():
    out = {"queries": [{"q": q, "title": v["title"], "home": v["home"]} for q, v in sorted(queries.QUERIES.items())],
           "run_on": RUN_ON, "stations": {s: station_info(s) for s in config.DB_SERVICES},
           "machines": machines(), "apps": station_info_apps(), "delay_ms": CFG["delay_ms"],
           "fdw_fetch_size": CFG["fdw_fetch_size"], "offices": [], "q3_rule": None}
    try:
        with connect("reference", PING_TIMEOUT_MS) as ref:
            out["offices"] = [list(r) for r in ref.execute(
                "SELECT office_id, name FROM office WHERE region = 'south' ORDER BY office_id")]
        out["q3_rule"] = q3_rule()
    except (psycopg.Error, QueryError, data.DataError, config.ConfigError) as e:
        out["q3_error"] = str(e).strip()[:300]
    return jsonify(out)


@bp.get("/query")
def page():
    with open(PAGE_FILE, encoding="utf-8") as f:
        return Response(f.read(), mimetype="text/html")
