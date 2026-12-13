"""Check group "Queries" (plan section 4): Q1-Q5 against the reference.

- Q1 on north = Q1 on the reference, and the plan of Q1 on north has no Foreign Scan.
- Q1 (coordinator version) and Q2-Q5 on central = the same template on the reference, row by row.
- Q4 claim IDs = Q5 claim IDs (on central and on the reference).
- Q2 numerator and denominator per region = an independent hand-written query on the reference
  (IN-subqueries, no joins) and = the sums computed directly on each station (no FDW).
- Q3 parameters follow the rule, the office is southern, and (lab) the result contains a claim
  stored outside south, found by asking the stations directly.
Every result must be non-empty, so two empty results cannot pass as "equal".
"""
from ridb import config, queries
from ridb.checks import group

# Independent of q2.sql on purpose: other structure (IN-subqueries, extract(year)), same meaning.
Q2_INDEPENDENT = """
SELECT r.region,
       (SELECT coalesce(sum(c.amount), 0) FROM claim c
         WHERE c.status = 'approved' AND extract(year FROM c.claim_date) = 2025
           AND c.policy_id IN (SELECT p.policy_id FROM policy p WHERE p.holder_id IN
                (SELECT h.holder_id FROM policyholder h WHERE h.home_region = r.region))) AS approved_amount,
       (SELECT coalesce(sum(p.premium), 0) FROM policy p
         WHERE extract(year FROM p.start_date) = 2025
           AND p.holder_id IN (SELECT h.holder_id FROM policyholder h WHERE h.home_region = r.region)) AS total_premium
FROM (SELECT DISTINCT home_region AS region FROM policyholder) r
ORDER BY r.region
"""

# Run on one station, plain tables: that station's region only (every holder there has it).
Q2_STATION = """
SELECT (SELECT coalesce(sum(c.amount), 0) FROM claim c
         WHERE c.status = 'approved' AND c.claim_date BETWEEN DATE '2025-01-01' AND DATE '2025-12-31'),
       (SELECT coalesce(sum(p.premium), 0) FROM policy p
         WHERE p.start_date BETWEEN DATE '2025-01-01' AND DATE '2025-12-31')
"""


def _rows(conn, sql_text):
    cols, rows, _ = queries.execute(conn, sql_text)
    return cols, [tuple(r) for r in rows]


def _cmp(ctx, name, got, want):
    gc, gr = got
    wc, wr = want
    if gc != wc:
        return ctx.fail(name, "columns %s vs %s" % (gc, wc))
    if not wr:
        return ctx.fail(name, "reference returned 0 rows: nothing to compare")
    if gr == wr:
        return ctx.ok(name, "%d rows identical" % len(wr))
    miss = len(set(wr) - set(gr))
    extra = len(set(gr) - set(wr))
    return ctx.fail(name, "%d vs %d rows; missing %d, extra %d" % (len(gr), len(wr), miss, extra))


@group("Queries", order=200)
def queries_group(ctx):
    ref = ctx.conn("reference")
    cen = ctx.conn("central")
    north = ctx.conn("north")
    params = queries.q3_params(ref, ctx.gen_max["claim_id"])
    ctx.ok("Q3 parameters", queries.params_text(params))

    want = {qn: _rows(ref, queries.render(qn, "reference", params)) for qn in queries.QUERIES}

    # Q1 on its home station
    q1n = queries.render(1, "north")
    _cmp(ctx, "Q1 on north = reference", _rows(north, q1n), want[1])
    summ = queries.plan_summary(queries.explain(north, q1n, fmt="json"), svc="north")
    ctx.check("Q1 plan on north has no Foreign Scan", not summ["has_foreign_scan"],
              "stations touched: %s; %s" % (", ".join(summ["stations_touched"]),
                                            "; ".join(summ["local_scans"])))
    text = queries.explain(north, q1n)
    ctx.check("Q1 EXPLAIN (VERBOSE) text on north contains no 'Foreign Scan'",
              "Foreign Scan" not in text, "%d plan lines" % len(text.splitlines()))

    got = {}
    for qn in queries.QUERIES:
        got[qn] = _rows(cen, queries.render(qn, "central", params))
        _cmp(ctx, "Q%d on central = reference" % qn, got[qn], want[qn])

    for where, res in (("central", got), ("reference", want)):
        i4 = [r[0] for r in res[4][1]]
        i5 = [r[0] for r in res[5][1]]
        ctx.check("Q4 claim IDs = Q5 claim IDs on %s" % where, i4 == i5 and i4,
                  "%d vs %d claims" % (len(i4), len(i5)))

    # Q2 numerator / denominator: independent query on the reference, and per station directly
    q2 = {r[0]: (r[1], r[2]) for r in got[2][1]}
    _, indep = _rows(ref, Q2_INDEPENDENT)
    ind = {r[0]: (r[1], r[2]) for r in indep}
    ctx.check("Q2 numerator and denominator per region = independent query on the reference",
              q2 == ind and q2,
              "; ".join("%s %s / %s" % (k, v[0], v[1]) for k, v in sorted(ind.items())))
    direct = {}
    for s in config.STATIONS:
        direct[s] = tuple(ctx.conn(s).execute(Q2_STATION).fetchone())
    ctx.check("Q2 numerator and denominator per region = sums read directly on each station",
              q2 == direct, "; ".join("%s %s / %s" % (s, v[0], v[1]) for s, v in sorted(direct.items())))

    # Q3: rows stored outside south, asked on the stations directly
    cols, rows = got[3]
    ids = [r[cols.index("claim_id")] for r in rows]
    where = {}
    located = 0
    for s in config.STATIONS:
        for (cid,) in ctx.conn(s).execute("SELECT claim_id FROM claim WHERE claim_id = ANY(%s)", (ids,)):
            where[cid] = s
            located += 1
    outside = sorted(cid for cid, s in where.items() if s != "south")
    ctx.check("Q3 rows each stored on exactly one station", located == len(ids) == len(where) and ids,
              "%d rows, %d found on the stations" % (len(ids), located))
    by = ", ".join("%s %d" % (s, sum(1 for v in where.values() if v == s)) for s in config.STATIONS)
    if ctx.size == "lab":
        ctx.check("Q3 result contains claims stored outside south (lab)", outside,
                  "%s; e.g. claim %s on %s" % (by, outside[0], where[outside[0]]) if outside else by)
    else:
        ctx.ok("Q3 rows by storing station (%s: no lab requirement)" % ctx.size, by)
