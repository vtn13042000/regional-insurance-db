"""Q1-Q5 (plan 1.5): one SQL template per query, rendered for a target database.

Templates live in sql/queries/q<N>.sql. Each fragmented table is written as {table}:
  - on the reference and on a station (north, south, and central's own fragment) it becomes the
    plain table name,
  - on the coordinator (central) it becomes all_<table>, the UNION ALL view over the three
    stations.
plan and office are replicated and are always read from the local copy. The same text therefore
serves the reference, local Q1 on north and the coordinator, so the versions cannot drift apart.

Q3 parameters: :office_id and :'month_start'. They come from a fixed rule (q3_params) unless
overridden (--office/--month, or the environment variables Q3_OFFICE / Q3_MONTH).
"""
import datetime
import json
import math
import os
import re
import time

from ridb import config

QUERY_DIR = os.path.join(config.ROOT, "sql", "queries")
COORD = "central"

QUERIES = {
    1: {"title": "Total premium per plan for northern policyholders, year 2025", "home": "north"},
    2: {"title": "Claim ratio per region, year 2025, across the three stations", "home": "central"},
    3: {"title": "Claims filed at one southern office in one month (all regions)", "home": "central"},
    4: {"title": "Health claims, days_inpatient >= 5 and items > 20M VND, from jsonb", "home": "central"},
    5: {"title": "Same as Q4, from claim_health and claim_health_item", "home": "central"},
}

_TABLE_RE = re.compile(r"\{(%s)\}" % "|".join(sorted(config.FRAGMENTED, key=len, reverse=True)))
_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


class QueryError(Exception):
    pass


def template(qn):
    if qn not in QUERIES:
        raise QueryError("no query Q%s (have Q1-Q5)" % qn)
    with open(os.path.join(QUERY_DIR, "q%d.sql" % qn), encoding="utf-8") as f:
        return f.read()


def is_global(svc):
    """The coordinator reads through all_<table>; every other database reads its own tables."""
    return svc == COORD


def render(qn, svc, params=None):
    """SQL text of Q<qn> for database svc (central -> all_* views, others -> plain tables)."""
    text = template(qn)
    text = _TABLE_RE.sub(lambda m: ("all_" + m.group(1)) if is_global(svc) else m.group(1), text)
    if "{" in re.sub(r"--[^\n]*", "", text):
        raise QueryError("q%d.sql: unknown {placeholder} left after rendering" % qn)
    if qn == 3:
        if not params:
            raise QueryError("Q3 needs parameters (office_id, month)")
        text = text.replace(":office_id", str(int(params["office_id"])))
        text = text.replace(":'month_start'", "'%s'" % month_start(params["month"]))
    return text.strip().rstrip(";")


def month_start(month):
    m = _MONTH_RE.match(str(month))
    if not m or not 1 <= int(m.group(2)) <= 12:
        raise QueryError("month must be YYYY-MM, got %r" % month)
    return "%s-%s-01" % (m.group(1), m.group(2))


# Q3 rule (plan 1.5): the southern office and month with the most cross-region claims, ties
# broken by lowest office ID, then earliest month. Only generator rows (claim_id <= generator
# maximum) count, so rows added later through the entry UI cannot move the choice. A given
# office or month restricts the search (e.g. only an office: its best month).
Q3_RULE_SQL = """
SELECT c.office_id, o.name, to_char(c.claim_date, 'YYYY-MM') AS month,
       count(*) FILTER (WHERE h.home_region <> o.region) AS cross_region_claims,
       count(*) AS claims
FROM claim c
JOIN office o       ON o.office_id = c.office_id
JOIN policy p       ON p.policy_id = c.policy_id
JOIN policyholder h ON h.holder_id = p.holder_id
WHERE o.region = 'south' AND c.claim_id <= %(gen_max)s
  AND (%(office)s::integer IS NULL OR c.office_id = %(office)s::integer)
  AND (%(month)s::text IS NULL OR to_char(c.claim_date, 'YYYY-MM') = %(month)s::text)
GROUP BY c.office_id, o.name, to_char(c.claim_date, 'YYYY-MM')
ORDER BY cross_region_claims DESC, c.office_id, month
LIMIT 1
"""


def q3_params(ref, gen_max_claim, office=None, month=None):
    """Choose Q3's office and month on the reference connection `ref`."""
    office = office if office not in (None, "") else os.environ.get("Q3_OFFICE") or None
    month = month if month not in (None, "") else os.environ.get("Q3_MONTH") or None
    if office is not None:
        try:
            office = int(office)
        except ValueError:
            raise QueryError("office must be an office_id (integer), got %r" % office)
        row = ref.execute("SELECT region, name FROM office WHERE office_id = %s", (office,)).fetchone()
        if not row:
            raise QueryError("office %d does not exist" % office)
        if row[0] != "south":
            raise QueryError("office %d (%s) is in region %s; Q3 needs a southern office"
                             % (office, row[1], row[0]))
    if month is not None:
        month_start(month)
    r = ref.execute(Q3_RULE_SQL, {"gen_max": gen_max_claim, "office": office, "month": month}).fetchone()
    if office is not None and month is not None:
        name = ref.execute("SELECT name FROM office WHERE office_id = %s", (office,)).fetchone()[0]
        how = "override (office and month given)"
        out = {"office_id": office, "office_name": name, "month": month,
               "cross_region_claims": r[3] if r else 0, "claims": r[4] if r else 0}
    else:
        if not r:
            raise QueryError("no claim at a southern office%s%s" % (
                " %s" % office if office else "", " in %s" % month if month else ""))
        out = {"office_id": r[0], "office_name": r[1], "month": r[2],
               "cross_region_claims": r[3], "claims": r[4]}
        how = "rule" if office is None and month is None else \
            "rule, restricted to the given %s" % ("office" if office is not None else "month")
    out["chosen_by"] = how
    out["rule"] = ("southern office and month with the most cross-region claims "
                   "(generator rows only), ties: lowest office_id, then earliest month")
    return out


def params_text(p):
    return "office %d (%s), month %s: %d claims, %d cross-region [%s]" % (
        p["office_id"], p["office_name"], p["month"], p["claims"], p["cross_region_claims"], p["chosen_by"])


def execute(conn, sql_text):
    """Run once, return (columns, rows, elapsed ms). Rows are fetched in full before return."""
    t0 = time.perf_counter()
    cur = conn.execute(sql_text)
    rows = cur.fetchall()
    ms = (time.perf_counter() - t0) * 1000.0
    cols = [d.name for d in cur.description]
    return cols, rows, ms


def compare(cols, rows, rcols, rrows):
    """Compare a result with the reference result: identical means the same column names and
    the same rows in the same order. Otherwise the rows missing from / extra in the result."""
    rows = [tuple(r) for r in rows]
    rrows = [tuple(r) for r in rrows]
    if rcols == cols and rrows == rows:
        return {"identical": True, "reference_rows": len(rrows), "rows": len(rows),
                "missing": [], "extra": []}
    miss = set(rrows) - set(rows)
    extra = set(rows) - set(rrows)
    return {"identical": False, "reference_rows": len(rrows), "rows": len(rows),
            "same_columns": rcols == cols,
            "missing": sorted(miss, key=str), "extra": sorted(extra, key=str)}


# ---------------------------------------------------------------- EXPLAIN helpers (N2, N3)

def explain(conn, sql_text, analyze=False, fmt="text"):
    opts = "ANALYZE, VERBOSE" if analyze else "VERBOSE"
    if fmt == "json":
        cur = conn.execute("EXPLAIN (%s, FORMAT JSON) %s" % (opts, sql_text))
        val = cur.fetchone()[0]
        if isinstance(val, str):
            val = json.loads(val)
        return val[0]
    return "\n".join(r[0] for r in conn.execute("EXPLAIN (%s) %s" % (opts, sql_text)).fetchall())


def walk(node):
    yield node
    for child in node.get("Plans", []) or []:
        for n in walk(child):
            yield n


def _station_of_relations(text):
    found = sorted({s for s in config.STATIONS if re.search(r"\b%s\." % s, text or "")})
    return found


def plan_summary(plan_json, fetch_size=None, svc="local"):
    """Stations touched and the Foreign Scan nodes of an EXPLAIN (VERBOSE, FORMAT JSON) plan.
    With ANALYZE, also rows fetched per scan and an estimate of remote round trips."""
    root = plan_json["Plan"]
    stations = set()
    scans = []
    local = []
    for n in walk(root):
        nt = n.get("Node Type", "")
        if nt == "Foreign Scan":
            st = n.get("Schema")
            rel = n.get("Relation Name")
            if st:
                rel = "%s.%s" % (st, rel)
                sts = [st]
            else:
                rel = n.get("Relations", "")
                sts = _station_of_relations(rel)
            stations.update(sts)
            remote = n.get("Remote SQL", "")
            m = re.search(r"\sWHERE\s(.*)$", remote, re.S)
            scan = {"station": sts[0] if len(sts) == 1 else sts, "relations": rel,
                    "operation": n.get("Operation", "Select"),
                    "remote_sql": remote,
                    "pushed_down_where": m.group(1).strip() if m else None,
                    "filter_on_coordinator": n.get("Filter")}
            if "Actual Rows" in n:
                loops = int(n.get("Actual Loops", 1) or 1)
                kept = int(round(float(n["Actual Rows"]) * loops))
                # rows that crossed the network = rows kept + rows removed by a local Filter
                # (EXPLAIN reports both per loop, so both are multiplied by loops)
                rows = kept + int(round(float(n.get("Rows Removed by Filter", 0) or 0) * loops))
                scan["actual_rows"] = kept
                scan["rows_fetched"] = rows
                scan["loops"] = loops
                if fetch_size:
                    per_loop = rows / float(loops) if loops else 0
                    fetches = loops * (int(math.floor(per_loop / fetch_size)) + 1)
                    scan["fetch_round_trips"] = fetches
                    # DECLARE CURSOR + the FETCHes + CLOSE per loop (postgres_fdw protocol)
                    scan["round_trips_estimate"] = fetches + 2 * loops
            scans.append(scan)
        elif n.get("Relation Name"):
            sch = n.get("Schema", "public")
            if sch == "public":
                stations.add(svc)
                local.append("%s %s" % (nt, n["Relation Name"]))
    out = {"stations_touched": sorted(stations), "foreign_scans": scans, "local_scans": local,
           "has_foreign_scan": bool(scans)}
    if scans and all("round_trips_estimate" in s for s in scans):
        servers = set()
        for s in scans:
            servers.update(s["station"] if isinstance(s["station"], list) else [s["station"]])
        # + START TRANSACTION and COMMIT once per remote server per query
        out["round_trips_estimate_per_server"] = {
            srv: sum(s["round_trips_estimate"] for s in scans
                     if (s["station"] == srv or (isinstance(s["station"], list) and srv in s["station"]))) + 2
            for srv in sorted(servers)}
    return out


def today():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
