"""T2 check groups: plan section 4 except "Queries" (T3)."""
import csv
import os
from collections import Counter

from ridb import config, db
from ridb.checks import group

STATIONS = config.STATIONS
FRAG = config.FRAGMENTED
PKS = config.PKS
KEYCOL = {"policyholder": "holder_id", "policy": "policy_id"}      # else claim_id
PK_FK = {   # constraint names of schema_central.sql
    "p": ["%s_pkey" % t for t in config.LOAD_ORDER],
    "f": ["policy_holder_id_fkey", "policy_plan_code_fkey", "claim_policy_id_fkey",
          "claim_office_id_fkey", "claim_motor_claim_id_fkey", "claim_motor_part_claim_id_fkey",
          "claim_health_claim_id_fkey", "claim_health_item_claim_id_fkey",
          "claim_property_claim_id_fkey"]}
STATION_CHECKS = ["policyholder_region_ck", "policy_holder_nn_ck", "claim_policy_nn_ck",
                  "claim_detail_ck"]
# (child, fk column, parent, parent key, chain FK: NULL counts as an orphan)
FKS = [("policy", "holder_id", "policyholder", "holder_id", True),
       ("policy", "plan_code", "plan", "plan_code", False),
       ("claim", "policy_id", "policy", "policy_id", True),
       ("claim", "office_id", "office", "office_id", False),
       ("claim_motor", "claim_id", "claim", "claim_id", True),
       ("claim_health", "claim_id", "claim", "claim_id", True),
       ("claim_property", "claim_id", "claim", "claim_id", True),
       ("claim_motor_part", "claim_id", "claim_motor", "claim_id", True),
       ("claim_health_item", "claim_id", "claim_health", "claim_id", True)]
LOCAL_FKS = [f for f in FKS if f[2] not in config.CATALOGS]


def keycol(t):
    return KEYCOL.get(t, "claim_id")


def gen_limit(ctx, t):
    return ctx.gen_max[keycol(t)]


def pk_expr(t):
    return ", ".join(PKS[t])


def row_digests(conn, relation, t):
    """{pk text: Counter of md5(full row text)} is too big; return Counter of md5 and a map
    md5 -> pk for reporting."""
    rows = conn.execute("SELECT md5(x::text), (%s)::text FROM %s x"
                        % ("ROW(%s)" % pk_expr(t) if len(PKS[t]) > 1 else PKS[t][0], relation)).fetchall()
    return Counter(r[0] for r in rows), dict(rows)


def multiset_diff(ctx, name, got_conn, got_rel, ref_conn, ref_rel, t):
    got, got_pk = row_digests(got_conn, got_rel, t)
    ref, ref_pk = row_digests(ref_conn, ref_rel, t)
    missing = ref - got
    extra = got - ref
    if not missing and not extra:
        return ctx.ok(name, "%d rows, multiset of full rows" % sum(ref.values()))
    sample = lambda c, m: ", ".join(m[h] for h in list(c)[:3])
    return ctx.fail(name, "%d rows vs %d; missing %d (e.g. %s), extra/changed %d (e.g. %s)"
                    % (sum(got.values()), sum(ref.values()), sum(missing.values()),
                       sample(missing, ref_pk) or "-", sum(extra.values()), sample(extra, got_pk) or "-"))


# --------------------------------------------------------------------------------------------
@group("Load stamp", order=20)
def load_stamp(ctx):
    stamps = {}
    for svc in config.DB_SERVICES:
        stamps[svc] = ctx.load_stamps.get(svc)
    ids = {svc: (s or {}).get("load_id") for svc, s in stamps.items()}
    ctx.check("all 4 databases hold the same load", len(set(ids.values())) == 1 and None not in ids.values(),
              ", ".join("%s=%s" % kv for kv in ids.items()))
    ctx.check("dataset size and summary.json", ctx.summary is not None,
              "size %s, %s" % (ctx.size, os.path.relpath(os.path.join(ctx.data_dir, "summary.json"), config.ROOT)))


@group("Schema and constraints", order=30)
def schema(ctx):
    expected = {}
    for t in config.LOAD_ORDER:
        with open(os.path.join(ctx.data_dir, "%s.csv" % t), newline="", encoding="utf-8") as f:
            expected[t] = next(csv.reader(f))
    q_cols = ("SELECT table_name, array_agg(column_name::text || ' ' || data_type ORDER BY ordinal_position) "
              "FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ANY(%s) GROUP BY 1")
    q_cons = ("SELECT conname, contype, convalidated, pg_get_constraintdef(oid) FROM pg_constraint "
              "WHERE connamespace = 'public'::regnamespace AND contype IN ('p', 'f', 'c') "
              "AND conrelid IN (SELECT oid FROM pg_class WHERE relkind = 'r')")
    q_tabs = ("SELECT relname::text FROM pg_class WHERE relnamespace = 'public'::regnamespace "
              "AND relkind IN ('r', 'p')")
    ref_tabs = sorted(r[0] for r in ctx.conn("reference").execute(q_tabs))
    ref_cols = dict(ctx.conn("reference").execute(q_cols, (config.LOAD_ORDER,)).fetchall())
    ok = ref_tabs == sorted(config.LOAD_ORDER) and sorted(ref_cols) == sorted(config.LOAD_ORDER) and all(
        [c.split(" ")[0] for c in ref_cols[t]] == expected[t] for t in config.LOAD_ORDER)
    ctx.check("reference: exactly the 10 tables, columns in CSV header order", ok,
              "" if ok else "extra tables %s, missing %s; columns %s" % (
                  sorted(set(ref_tabs) - set(config.LOAD_ORDER)), sorted(set(config.LOAD_ORDER) - set(ref_tabs)),
                  "as expected" if all([c.split(" ")[0] for c in ref_cols.get(t, [])] == expected[t]
                                       for t in config.LOAD_ORDER) else ref_cols))
    ref_cons = {(r[0], r[1], r[3]) for r in ctx.conn("reference").execute(q_cons).fetchall()}
    want = {(n, k) for k, names in PK_FK.items() for n in names}
    ctx.check("reference: 10 PKs and 9 FKs of Figure 5.1", {(n, k) for n, k, _ in ref_cons} == want,
              "%d constraints" % len(ref_cons))
    for s in STATIONS:
        tabs = sorted(r[0] for r in ctx.conn(s).execute(q_tabs))
        cols = dict(ctx.conn(s).execute(q_cols, (config.LOAD_ORDER,)).fetchall())
        ctx.check("%s: exactly the 10 tables, column types = reference" % s,
                  tabs == sorted(config.LOAD_ORDER) and cols == ref_cols,
                  "" if tabs == sorted(config.LOAD_ORDER) else
                  "extra %s missing %s" % (sorted(set(tabs) - set(config.LOAD_ORDER)),
                                           sorted(set(config.LOAD_ORDER) - set(tabs))))
        cons = ctx.conn(s).execute(q_cons).fetchall()
        pkfk = {(r[0], r[1], r[3]) for r in cons if r[1] in "pf"}
        ctx.check("%s: PKs and FKs = reference" % s, pkfk == ref_cons,
                  "" if pkfk == ref_cons else "missing %s extra %s" % (ref_cons - pkfk, pkfk - ref_cons))
        chk = {r[0]: (r[2], r[3]) for r in cons if r[1] == "c"}
        missing = [n for n in STATION_CHECKS if n not in chk or not chk[n][0]]
        region_ok = "'%s'::text" % s in chk.get("policyholder_region_ck", (0, ""))[1]
        ctx.check("%s: fragment CHECKs present and validated" % s, not missing and region_ok,
                  "missing/invalid: %s" % missing if missing else
                  ("region CHECK names %s" % s if region_ok else "region CHECK is not for %s" % s))
        seqs = {r[0] for r in ctx.conn(s).execute(
            "SELECT sequencename FROM pg_sequences WHERE schemaname = 'public'")}
        want_seq = {q for _, _, q in db.SEQUENCES}
        ctx.check("%s: key sequences present" % s, want_seq <= seqs, ", ".join(sorted(want_seq - seqs)))
    defs = {s: dict((r[0], r[3]) for r in ctx.conn(s).execute(q_cons).fetchall()).get("claim_detail_ck")
            for s in STATIONS}
    absent = [s for s, d in defs.items() if d is None]
    ctx.check("JSONB CHECK identical on the 3 stations", not absent and len(set(defs.values())) == 1,
              "missing on %s" % ", ".join(absent) if absent else "")


@group("Completeness and reconstruction", order=40)
def reconstruction(ctx):
    cen, ref = ctx.conn("central"), ctx.conn("reference")
    for t in FRAG:
        v = "all_%s" % t
        if cen.execute("SELECT to_regclass(%s)", ("public." + v,)).fetchone()[0] is None:
            ctx.fail("%s exists on central" % v, "missing: run `make link`")
            continue
        multiset_diff(ctx, "%s = reference %s" % (v, t), cen, v, ref, t, t)


@group("Disjointness", order=50)
def disjointness(ctx):
    for t in FRAG:
        keys = {}
        for s in STATIONS:
            keys[s] = set(r[0] for r in ctx.conn(s).execute(
                "SELECT (%s)::text FROM %s" % ("ROW(%s)" % pk_expr(t) if len(PKS[t]) > 1 else PKS[t][0], t)))
        dup = []
        for i, a in enumerate(STATIONS):
            for b in STATIONS[i + 1:]:
                both = keys[a] & keys[b]
                if both:
                    dup.append("%s&%s: %d (e.g. %s)" % (a, b, len(both), ", ".join(sorted(both)[:3])))
        ctx.check("%s: no PK in two fragments" % t, not dup,
                  "; ".join(dup) if dup else "%s keys" % "+".join(str(len(keys[s])) for s in STATIONS))


@group("Placement", order=60)
def placement(ctx):
    for s in STATIONS:
        bad = ctx.scalar(s, "SELECT count(*) FROM policyholder WHERE home_region IS DISTINCT FROM %s", (s,))
        ctx.check("%s: every holder has home_region = %s" % (s, s), bad == 0, "%d wrong" % bad if bad else "")
        out = []
        for child, col, parent, pkey, _ in LOCAL_FKS:
            n = ctx.scalar(s, "SELECT count(*) FROM %s c WHERE NOT EXISTS "
                              "(SELECT 1 FROM %s p WHERE p.%s = c.%s)" % (child, parent, pkey, col))
            if n:
                out.append("%d %s without local %s" % (n, child, parent))
        ctx.check("%s: every policy/claim/detail row has its parent on the same station" % s, not out,
                  "; ".join(out))


def views_missing(ctx):
    cen = ctx.conn("central")
    return [t for t in FRAG if cen.execute("SELECT to_regclass(%s)", ("public.all_" + t,)).fetchone()[0] is None]


@group("Global PK and FK", order=70)
def global_keys(ctx):
    cen = ctx.conn("central")
    missing = views_missing(ctx)
    if missing:
        return ctx.fail("all_* views exist on central", "missing all_%s: run `make link`" % ", all_".join(missing))
    for t in FRAG:
        n = cen.execute("SELECT count(*) FROM (SELECT 1 FROM all_%s GROUP BY %s HAVING count(*) > 1) d"
                        % (t, pk_expr(t))).fetchone()[0]
        ctx.check("PK of %s unique across the system (all_%s)" % (t, t), n == 0,
                  "%d duplicated keys" % n if n else "")
    for child, col, parent, pkey, chain in FKS:
        prel = parent if parent in config.CATALOGS else "all_" + parent
        n = cen.execute("SELECT count(*) FROM all_%s c WHERE %s NOT EXISTS "
                        "(SELECT 1 FROM %s p WHERE p.%s = c.%s)"
                        % (child, "" if chain else "c.%s IS NOT NULL AND" % col, prel, pkey, col)).fetchone()[0]
        ctx.check("FK all_%s.%s -> %s.%s resolves" % (child, col, prel, pkey), n == 0,
                  "%d orphans" % n if n else "")


@group("Catalog replicas", order=80)
def catalogs(ctx):
    ref = ctx.conn("reference")
    for t in config.CATALOGS:
        for s in STATIONS:
            multiset_diff(ctx, "%s %s = reference %s" % (s, t, t), ctx.conn(s), t, ref, t, t)


JSONB_QUERIES = [
    ("exactly the subtype row matching claim_type",
     """SELECT count(*) FROM claim c WHERE
          (c.claim_type = 'motor')    IS DISTINCT FROM EXISTS (SELECT 1 FROM claim_motor x WHERE x.claim_id = c.claim_id)
       OR (c.claim_type = 'health')   IS DISTINCT FROM EXISTS (SELECT 1 FROM claim_health x WHERE x.claim_id = c.claim_id)
       OR (c.claim_type = 'property') IS DISTINCT FROM EXISTS (SELECT 1 FROM claim_property x WHERE x.claim_id = c.claim_id)"""),
    ("motor scalars = claim_motor",
     """SELECT count(*) FROM claim c JOIN claim_motor m USING (claim_id)
        WHERE (c.detail->>'plate', c.detail->>'damage_level', c.detail->>'garage')
              IS DISTINCT FROM (m.plate, m.damage_level, m.garage)"""),
    ("health scalars = claim_health",
     """SELECT count(*) FROM claim c JOIN claim_health h USING (claim_id)
        WHERE (c.detail->>'hospital', (c.detail->>'days_inpatient')::numeric)
              IS DISTINCT FROM (h.hospital, h.days_inpatient::numeric)"""),
    ("property scalars = claim_property",
     """SELECT count(*) FROM claim c JOIN claim_property p USING (claim_id)
        WHERE ((c.detail->>'damaged_area_m2')::numeric, c.detail->>'cause', (c.detail->>'photos_count')::numeric)
              IS DISTINCT FROM (p.damaged_area_m2, p.cause, p.photos_count::numeric)"""),
    ("parts[] = claim_motor_part (multiset, both ways)",
     """WITH j AS (SELECT c.claim_id, e AS part FROM claim c
                   CROSS JOIN LATERAL jsonb_array_elements_text(c.detail->'parts') e
                   WHERE c.claim_type = 'motor' AND jsonb_typeof(c.detail->'parts') = 'array')
        SELECT (SELECT count(*) FROM (SELECT * FROM j EXCEPT ALL SELECT claim_id, part FROM claim_motor_part) a)
             + (SELECT count(*) FROM (SELECT claim_id, part FROM claim_motor_part EXCEPT ALL SELECT * FROM j) b)"""),
    ("items[] = claim_health_item (code, cost; multiset, both ways)",
     """WITH j AS (SELECT c.claim_id, e->>'code' AS code, (e->>'cost')::numeric AS cost FROM claim c
                   CROSS JOIN LATERAL jsonb_array_elements(c.detail->'items') e
                   WHERE c.claim_type = 'health' AND jsonb_typeof(c.detail->'items') = 'array')
        SELECT (SELECT count(*) FROM (SELECT * FROM j EXCEPT ALL SELECT claim_id, code, cost FROM claim_health_item) a)
             + (SELECT count(*) FROM (SELECT claim_id, code, cost FROM claim_health_item EXCEPT ALL SELECT * FROM j) b)"""),
]


@group("JSONB consistency", order=90)
def jsonb(ctx):
    for s in STATIONS:
        for name, q in JSONB_QUERIES:
            n = ctx.scalar(s, q)
            ctx.check("%s: %s" % (s, name), n == 0, "%d mismatches" % n if n else "")


@group("Baseline counts", order=100)
def baseline(ctx):
    rows = ctx.summary["rows"]
    for t in config.LOAD_ORDER:
        if t in config.CATALOGS:
            got = [ctx.scalar(s, "SELECT count(*) FROM %s" % t) for s in STATIONS]
            ctx.check("%s: every replica has summary.json rows" % t, all(g == rows[t] for g in got),
                      "%s vs %d" % ("/".join(map(str, got)), rows[t]))
            continue
        q = "SELECT count(*) FROM %s WHERE %s <= %d" % (t, keycol(t), gen_limit(ctx, t))
        got = [ctx.scalar(s, q) for s in STATIONS]
        ctx.check("%s: generator rows on stations = summary.json" % t, sum(got) == rows[t],
                  "%s = %d vs %d" % ("+".join(map(str, got)), sum(got), rows[t]))
    reg = ctx.summary["by_region"]["policyholder.home_region"]
    got = {s: ctx.scalar(s, "SELECT count(*) FROM policyholder WHERE holder_id <= %s",
                         (ctx.gen_max["holder_id"],)) for s in STATIONS}
    ctx.check("holders per station = summary.json by region", got == reg,
              "/".join("%s %d" % (s, got[s]) for s in STATIONS))
    oreg = ctx.summary["by_region"]["office.region"]
    got = dict(ctx.conn("central").execute("SELECT region, count(*) FROM office GROUP BY 1").fetchall())
    ctx.check("offices per region = summary.json", got == oreg, str(got))
    q = ("SELECT count(*) FROM claim c JOIN policy p USING (policy_id) JOIN policyholder h USING (holder_id) "
         "JOIN office o ON o.office_id = c.office_id WHERE o.region <> h.home_region AND c.claim_id <= %s")
    got = [ctx.scalar(s, q, (ctx.gen_max["claim_id"],)) for s in STATIONS]
    want = ctx.summary["cross_site"]["rows"]
    ctx.check("cross-region claims = summary.json", sum(got) == want,
              "%s = %d vs %d (rate %.4f)" % ("+".join(map(str, got)), sum(got), want, sum(got) / float(rows["claim"])))
    types = ctx.summary["jsonb_types"]["claim.claim_type"]
    got = Counter()
    for s in STATIONS:
        got.update(dict(ctx.conn(s).execute("SELECT claim_type, count(*) FROM claim WHERE claim_id <= %s "
                                            "GROUP BY 1", (ctx.gen_max["claim_id"],)).fetchall()))
    ctx.check("claims per claim_type = summary.json", dict(got) == types, str(dict(got)))


@group("Sequences", order=110)
def sequences(ctx):
    issued = {}
    for s in STATIONS:
        off = db.station_offset(s)
        for table, col, seq in db.SEQUENCES:
            r = ctx.conn(s).execute("SELECT start_value, increment_by, last_value FROM pg_sequences "
                                    "WHERE schemaname = 'public' AND sequencename = %s", (seq,)).fetchone()
            gmax = ctx.gen_max[col]
            if r is None:
                ctx.fail("%s.%s exists" % (s, seq))
                continue
            start, inc, last = r
            nxt = start if last is None else last + inc
            above = ctx.conn(s).execute("SELECT count(*), count(*) FILTER (WHERE %s %% 3 <> %s), max(%s) "
                                        "FROM %s WHERE %s > %s" % (col, off, col, table, col, gmax)).fetchone()
            why = []
            if inc != 3:
                why.append("increment %d, not 3" % inc)
            if start % 3 != off:
                why.append("start residue %d, not %d" % (start % 3, off))
            if start <= gmax:
                why.append("start %d <= generator max %d" % (start, gmax))
            if above[1]:
                why.append("%d row(s) above the generator max with another station's residue" % above[1])
            if above[2] is not None and above[2] >= nxt:
                why.append("max key %d >= next value %d" % (above[2], nxt))
            ctx.check("%s.%s: step 3, residue %d, starts above generator max %d" % (s, seq, off, gmax), not why,
                      "start %d, next %d, %d new rows%s" % (start, nxt, above[0],
                      "" if not why else "; " + "; ".join(why)))
            issued.setdefault(col, []).append((s, start % 3))
    for col, lst in issued.items():
        ctx.check("%s sequences of the 3 stations use disjoint residues" % col,
                  len(set(r for _, r in lst)) == len(lst), str(lst))
