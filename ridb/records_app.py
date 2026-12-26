"""Records (extra beyond the assignment): search customers, browse tables, find one row on
each station. A Flask blueprint registered by the dashboard app, like the query page.

  GET /records                the page
  GET /api/records/meta       stations, tables, filters and their allowed values
  GET /api/records/search     ?name=&birth_year=&region=&on=all|north|central|south|reference&limit=
                              customers by name (contains; exact=1: the same name), birth year, region
  GET /api/records/customer   ?holder_id=N[&on=station]   the customer, their contracts and each
                              contract's claims, all read on the station that stores the customer
  GET /api/records/browse     ?on=<database>&table=<one of the 10>&region=&line=&claim_type=&status=
                              &page=1&size=25&order=asc|desc   row count and one page of rows
  GET /api/records/random-customer  [?on=station]   one existing customer picked at random
  GET /api/records/stored     ?on=<database>&holder_id=&policy_id=&claim_id=   the rows of one record
                              as stored, table by table (a claim: its header with the jsonb
                              detail and its relational detail rows)
  GET /api/records/find       ?table=policyholder|policy|claim&key=N&on=north|central|south|
                              reference|central-view   one key looked up on one database
                              (for a claim also the row counts of its five detail tables)

How it reads:
- Every lookup opens its OWN connection to the chosen database's LAN address and published port
  (deploy.toml) and reads that database's local tables. Nothing goes through central or
  postgres_fdw, except `on=central-view`, which runs on central over the three branches of the
  all_<table> view, each labelled with its station (central's own table + north and south
  through postgres_fdw).
- Read-only: default_transaction_read_only=on, and only the fixed SELECTs below. A request can
  choose a database, a table and filter VALUES from fixed lists, plus a name, numbers and a
  page; all values are bound as parameters. There is no free SQL.
- A dead database answers within a few seconds: connect timeout 2 s, tcp_user_timeout 3 s,
  statement timeout 5 s. With on=all the stations are asked in parallel and each one's answer
  (or error) is reported, so one dead station does not hide the others.

Name search: "contains", ignoring letter case and Vietnamese diacritics on both sides
("nguyen van" and "NGUYỄN VĂN" both find "Nguyễn Văn An"; đ = d).
"""
import concurrent.futures
import datetime
import decimal
import os
import time
import unicodedata

import psycopg
from flask import Blueprint, Response, jsonify, request

from ridb import config, shell

bp = Blueprint("records_page", __name__)
CFG = config.load()
PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "records_page.html")
POOL = concurrent.futures.ThreadPoolExecutor(max_workers=12, thread_name_prefix="records")

CONNECT_TIMEOUT_S = 2
STATEMENT_TIMEOUT_MS = 5000
STATIONS = config.STATIONS
DATABASES = config.DB_SERVICES                 # the three stations + the reference
LINES = ["motor", "health", "property"]
STATUSES = ["pending", "approved", "rejected"]
MAX_SIZE = 100
MAX_OFFSET = 10000000
SEARCH_LIMIT = 50
CLAIM_LIMIT = 200

# table -> primary key (the page order) and the filters that make sense for it.
# A filter is (allowed values, SQL condition with one %s).
TABLES = {
    "plan": (["plan_code"], {"line": (LINES, "line = %s")}),
    "office": (["office_id"], {"region": (STATIONS, "region = %s")}),
    "policyholder": (["holder_id"], {"region": (STATIONS, "home_region = %s")}),
    "policy": (["policy_id"], {"line": (LINES, "plan_code IN (SELECT plan_code FROM public.plan WHERE line = %s)")}),
    "claim": (["claim_id"], {"claim_type": (LINES, "claim_type = %s"), "status": (STATUSES, "status = %s")}),
    "claim_motor": (["claim_id"], {}),
    "claim_motor_part": (["claim_id", "part"], {}),
    "claim_health": (["claim_id"], {}),
    "claim_health_item": (["claim_id", "code"], {}),
    "claim_property": (["claim_id"], {}),
}
assert sorted(TABLES) == sorted(config.LOAD_ORDER)

# one key on one database: table -> (key column, columns shown)
FIND = {
    "policyholder": ("holder_id", "holder_id, full_name, birth_year, home_region"),
    "policy": ("policy_id", "policy_id, holder_id, plan_code, start_date, end_date, premium"),
    "claim": ("claim_id", "claim_id, policy_id, office_id, claim_date, claim_type, amount, status"),
}


CLAIM_DETAIL = ["claim_motor", "claim_motor_part", "claim_health", "claim_health_item", "claim_property"]


class Refused(Exception):
    """A request the API does not accept (HTTP 400)."""


def where(svc):
    s = CFG["services"][svc]
    return {"station": svc, "machine": s["machine"], "address": "%s:%d" % (s["host"], s["port"])}


def connect(svc):
    s = CFG["services"][svc]
    return psycopg.connect(host=s["host"], port=s["port"], dbname=CFG["db"]["name"],
                           user=CFG["db"]["user"], password=config.password(),
                           connect_timeout=CONNECT_TIMEOUT_S, autocommit=True,
                           application_name="ridb-records", tcp_user_timeout=3000,
                           keepalives=1, keepalives_idle=2, keepalives_interval=1, keepalives_count=2,
                           options="-c statement_timeout=%d -c default_transaction_read_only=on "
                                   "-c client_min_messages=warning" % STATEMENT_TIMEOUT_MS)


def short(e):
    diag = getattr(e, "diag", None)
    msg = (diag.message_primary if diag is not None and diag.message_primary else str(e)).strip()
    return (msg.splitlines() or [e.__class__.__name__])[-1][:300]


def plain(v):
    """A value as JSON can carry it; numbers with decimals and dates as the text PostgreSQL prints."""
    if isinstance(v, (datetime.date, datetime.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return str(v)
    return v


def literal(v):
    if isinstance(v, bool) or v is None:
        return str(v).upper() if v is not None else "NULL"
    if isinstance(v, (int, float, decimal.Decimal)):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def shown(sql, params):
    """The statement with its parameter values written in, for display only. What runs is the
    statement with bound parameters."""
    parts = sql.split("%s")
    if len(parts) != len(params) + 1:
        return sql
    out = parts[0]
    for p, rest in zip(params, parts[1:]):
        out += literal(p) + rest
    return " ".join(out.split())


def read(svc, statements):
    """Run fixed SELECTs on one database over its own connection.
    statements: list of (name, sql, params). Returns where(svc) + ok, ms and per name
    {columns, rows, sql}; or ok False with the error."""
    out = where(svc)
    t0 = time.time()
    conn = None
    out["connected"] = False
    try:
        conn = connect(svc)
        out["connected"] = True
        for name, sql, params in statements:
            cur = conn.execute(sql, params)
            out[name] = {"columns": [d.name for d in cur.description],
                         "rows": [[plain(v) for v in row] for row in cur.fetchall()],
                         "sql": shown(sql, params)}
        out["ok"] = True
    except psycopg.Error as e:
        out["ok"] = False
        out["error"] = ("%s (machine %s, %s) %s: %s" % (svc, out["machine"], out["address"],
                        "answered, but the statement failed" if out["connected"] else "did not answer", short(e)))
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    out["ms"] = round((time.time() - t0) * 1000, 1)
    return out


def read_many(svcs, statements):
    """The same statements on several databases in parallel; answers in the order asked."""
    return list(POOL.map(lambda s: read(s, statements), svcs))


# ------------------------------------------------------------------------------ arguments
def arg_int(name, lo, hi, default=None, required=False):
    raw = (request.args.get(name) or "").strip()
    if raw == "":
        if required:
            raise Refused("missing '%s'" % name)
        return default
    try:
        n = int(raw)
    except ValueError:
        raise Refused("'%s' must be a whole number, got %r" % (name, raw[:40]))
    if n < lo or n > hi:
        raise Refused("'%s' must be between %d and %d, got %s" % (name, lo, hi, raw[:40]))
    return n


def arg_choice(name, choices, default=None, required=False):
    raw = (request.args.get(name) or "").strip()
    if raw == "":
        if required:
            raise Refused("missing '%s' (one of: %s)" % (name, ", ".join(choices)))
        return default
    if raw not in choices:
        raise Refused("'%s' must be one of %s, got %r" % (name, ", ".join(choices), raw[:40]))
    return raw


# --------------------------------------------------------------------------- name folding
def _fold_map():
    src, dst = "đĐ", "dd"
    for base, to in (("a", "a"), ("ă", "a"), ("â", "a"), ("e", "e"), ("ê", "e"), ("i", "i"), ("o", "o"),
                     ("ô", "o"), ("ơ", "o"), ("u", "u"), ("ư", "u"), ("y", "y")):
        for tone in ("", "\u0300", "\u0301", "\u0309", "\u0303", "\u0323"):
            for ch in (base, base.upper()):
                c = unicodedata.normalize("NFC", ch + tone)
                if len(c) == 1 and c not in src and not ("a" <= c <= "z"):
                    src += c
                    dst += to
    return src, dst


FOLD_FROM, FOLD_TO = _fold_map()          # e.g. 'ễ' -> 'e', 'Đ' -> 'd', 'A' -> 'a'
FOLD_TABLE = {ord(a): b for a, b in zip(FOLD_FROM, FOLD_TO)}
# the same folding in SQL: accented letters to their base letter, then lower() for A-Z
FOLD_SQL = "lower(translate(full_name, %s, %s))"


def fold(text):
    t = unicodedata.normalize("NFC", text).translate(FOLD_TABLE)
    t = "".join(c for c in unicodedata.normalize("NFD", t) if not unicodedata.combining(c))
    return t.lower()


def like_pattern(text):
    t = fold(" ".join(text.split()))
    return "%" + t.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# ------------------------------------------------------------------------------------ API
@bp.after_request
def cors(res):
    # read-only GETs; lets the entry service's own page (other port) use "Find it"
    res.headers["Access-Control-Allow-Origin"] = "*"
    res.headers["Cache-Control"] = "no-store"
    return res


@bp.errorhandler(Refused)
def refused(e):
    return jsonify({"ok": False, "error": str(e)}), 400


@bp.get("/api/records/meta")
def api_meta():
    return jsonify({
        "ok": True, "stations": [where(s) for s in STATIONS], "databases": [where(s) for s in DATABASES],
        "tables": [{"table": t, "key": pk, "filters": {f: v[0] for f, v in fl.items()}} for t, (pk, fl) in TABLES.items()],
        "find_tables": {t: k for t, (k, _c) in FIND.items()},
        "limits": {"page_size_max": MAX_SIZE, "search_limit": SEARCH_LIMIT, "claims_shown": CLAIM_LIMIT,
                   "connect_timeout_s": CONNECT_TIMEOUT_S, "statement_timeout_ms": STATEMENT_TIMEOUT_MS},
        "name_rule": "contains, ignoring letter case and Vietnamese diacritics (đ = d)"})


@bp.get("/api/records/search")
def api_search():
    name = (request.args.get("name") or "").strip()
    if len(name) > 100:
        raise Refused("'name' is longer than 100 characters")
    year = arg_int("birth_year", 1900, 2100)
    region = arg_choice("region", STATIONS)
    on = arg_choice("on", ["all"] + DATABASES, default="all")
    limit = arg_int("limit", 1, 200, default=SEARCH_LIMIT)
    conds, params = [], []
    exact = (request.args.get("exact") or "") in ("1", "true")
    if name and exact:                      # the same name, letter for letter (the contract form's check)
        conds.append("full_name = %s")
        params.append(name)
    elif name:
        conds.append(FOLD_SQL + " LIKE %s ESCAPE '\\'")
        params += [FOLD_FROM, FOLD_TO, like_pattern(name)]
    if year is not None:
        conds.append("birth_year = %s")
        params.append(year)
    if region:
        conds.append("home_region = %s")
        params.append(region)
    cond = (" WHERE " + " AND ".join(conds)) if conds else ""
    stmts = [("count", "SELECT count(*) FROM public.policyholder" + cond, params),
             ("rows", "SELECT h.holder_id, h.full_name, h.birth_year, h.home_region, "
                      "(SELECT count(*) FROM public.policy p WHERE p.holder_id = h.holder_id) AS contracts "
                      "FROM public.policyholder h" + cond + " ORDER BY h.holder_id DESC LIMIT %s", params + [limit])]
    svcs = STATIONS if on == "all" else [on]
    answers, rows = [], []
    for a in read_many(svcs, stmts):
        one = {k: a[k] for k in ("station", "machine", "address", "ok", "ms")}
        if a["ok"]:
            one["matches"] = a["count"]["rows"][0][0]
            one["sql"] = a["rows"]["sql"].replace(literal(FOLD_FROM), "'<accented letters>'").replace(
                literal(FOLD_TO), "'<their base letters>'")
            for r in a["rows"]["rows"]:
                rows.append(dict(zip(a["rows"]["columns"], r), stored_on=a["station"], machine=a["machine"]))
        else:
            one["error"] = a["error"]
        answers.append(one)
    rows.sort(key=lambda r: -r["holder_id"])
    return jsonify({"ok": all(a["ok"] for a in answers), "on": on,
                    "criteria": {"name": name, "name_folded": fold(name) if name else "", "birth_year": year, "region": region},
                    "order": "newest customer first (holder_id descending)", "limit_per_database": limit,
                    "asked": answers, "rows": rows,
                    "matches": sum(a.get("matches", 0) for a in answers)})


HOLDER_SQL = "SELECT holder_id, full_name, birth_year, home_region FROM public.policyholder WHERE holder_id = %s"
POLICIES_SQL = ("SELECT p.policy_id, p.plan_code, pl.name AS plan_name, pl.line, p.start_date, p.end_date, p.premium, "
                "(SELECT count(*) FROM public.claim c WHERE c.policy_id = p.policy_id) AS claims "
                "FROM public.policy p JOIN public.plan pl USING (plan_code) WHERE p.holder_id = %s ORDER BY p.policy_id")
CLAIMS_SQL = ("SELECT c.claim_id, c.policy_id, c.claim_date, c.claim_type, c.amount, c.status, c.office_id, "
              "o.name AS office_name, o.region AS office_region, c.detail "
              "FROM public.claim c JOIN public.office o USING (office_id) "
              "WHERE c.policy_id IN (SELECT policy_id FROM public.policy WHERE holder_id = %s) "
              "ORDER BY c.claim_date DESC, c.claim_id DESC LIMIT %s")


@bp.get("/api/records/customer")
def api_customer():
    hid = arg_int("holder_id", 1, 2 ** 31 - 1, required=True)
    on = arg_choice("on", DATABASES)
    svcs = [on] if on else STATIONS
    asked = []
    owner = None
    for a in read_many(svcs, [("holder", HOLDER_SQL, [hid])]):
        one = {k: a[k] for k in ("station", "machine", "address", "ok", "ms")}
        if a["ok"]:
            one["rows"] = len(a["holder"]["rows"])
            one["sql"] = a["holder"]["sql"]
            if one["rows"] and owner is None:
                owner = a
        else:
            one["error"] = a["error"]
        asked.append(one)
    out = {"ok": True, "holder_id": hid, "asked": asked, "found": owner is not None}
    if owner is None:
        down = [a["station"] for a in asked if not a["ok"]]
        out["message"] = ("holder %d: 0 rows on %s" % (hid, ", ".join(a["station"] for a in asked if a["ok"]) or "no database")
                          + ("; %s did not answer, so it may be there" % ", ".join(down) if down else ""))
        out["ok"] = not down
        return jsonify(out)
    svc = owner["station"]
    d = read(svc, [("policies", POLICIES_SQL, [hid]), ("claims", CLAIMS_SQL, [hid, CLAIM_LIMIT])])
    out["stored_on"] = where(svc)
    out["customer"] = dict(zip(owner["holder"]["columns"], owner["holder"]["rows"][0]))
    if not d["ok"]:
        out.update(ok=False, error=d["error"])
        return jsonify(out)
    region = out["customer"]["home_region"]
    claims = {}
    for r in d["claims"]["rows"]:
        c = dict(zip(d["claims"]["columns"], r))
        c["cross_region"] = c["office_region"] != region
        claims.setdefault(c["policy_id"], []).append(c)
    out["contracts"] = []
    for r in d["policies"]["rows"]:
        p = dict(zip(d["policies"]["columns"], r))
        p["claim_rows"] = claims.get(p["policy_id"], [])
        out["contracts"].append(p)
    out["read_on"] = "%s only: the customer, the contracts and the claims are all stored there" % svc
    out["sql"] = {"contracts": d["policies"]["sql"], "claims": d["claims"]["sql"]}
    out["claims_shown_limit"] = CLAIM_LIMIT
    out["ms"] = d["ms"]
    return jsonify(out)


@bp.get("/api/records/browse")
def api_browse():
    on = arg_choice("on", DATABASES, required=True)
    table = arg_choice("table", list(TABLES), required=True)
    pk, filters = TABLES[table]
    size = arg_int("size", 1, MAX_SIZE, default=25)
    page = arg_int("page", 1, MAX_OFFSET, default=1)
    order = arg_choice("order", ["asc", "desc"], default="asc")
    offset = (page - 1) * size
    if offset > MAX_OFFSET:
        raise Refused("page %d of %d rows is beyond the first %d rows" % (page, size, MAX_OFFSET))
    conds, params, used = [], [], {}
    for name in ("region", "line", "claim_type", "status"):
        if (request.args.get(name) or "").strip() == "":
            continue
        if name not in filters:
            raise Refused("table %s has no '%s' filter (it has: %s)" % (table, name, ", ".join(filters) or "none"))
        used[name] = arg_choice(name, filters[name][0])
        conds.append(filters[name][1])
        params.append(used[name])
    cond = (" WHERE " + " AND ".join(conds)) if conds else ""
    direction = " DESC" if order == "desc" else ""
    a = read(on, [("count", "SELECT count(*) FROM public.%s%s" % (table, cond), params),
                  ("rows", "SELECT * FROM public.%s%s ORDER BY %s LIMIT %%s OFFSET %%s"
                   % (table, cond, ", ".join(c + direction for c in pk)), params + [size, offset])])
    out = {k: a[k] for k in ("station", "machine", "address", "ok", "ms")}
    out.update({"table": table, "filters": used, "page": page, "size": size, "order": order, "key": pk})
    if not a["ok"]:
        out["error"] = a["error"]
        return jsonify(out), 503
    total = a["count"]["rows"][0][0]
    out.update({"total": total, "pages": max(1, -(-total // size)), "columns": a["rows"]["columns"],
                "rows": a["rows"]["rows"], "sql": a["rows"]["sql"], "count_sql": a["count"]["sql"]})
    return jsonify(out)


@bp.get("/api/records/find")
def api_find():
    table = arg_choice("table", list(FIND), required=True)
    key = arg_int("key", 1, 2 ** 31 - 1, required=True)
    on = arg_choice("on", DATABASES + ["central-view"], required=True)
    keycol, cols = FIND[table]
    if on == "central-view":
        svc = "central"
        sql = " UNION ALL ".join("SELECT '%s' AS stored_on, %s FROM %s.%s WHERE %s = %%s"
                                 % (s, cols, "public" if s == "central" else s, table, keycol) for s in STATIONS)
        params = [key] * len(STATIONS)
        how = ("on central, over the three branches of the all_%s view, each labelled with its station: "
               "central's own table, north and south through postgres_fdw" % table)
    else:
        svc = on
        sql = "SELECT %s FROM public.%s WHERE %s = %%s" % (cols, table, keycol)
        params = [key]
        how = ("direct connection to %s, its own local table (not through central, no postgres_fdw)" % on
               if on != "reference" else "direct connection to the reference: the centralised copy of all data, kept for checking")
    stmts = [("rows", sql, params)]
    if table == "claim" and on != "central-view":
        # a claim is its header plus its relational detail rows: count those too
        stmts += [(t, "SELECT count(*) FROM public.%s WHERE claim_id = %%s" % t, [key]) for t in CLAIM_DETAIL]
    a = read(svc, stmts)
    out = {k: a[k] for k in ("station", "machine", "address", "ok", "ms")}
    out.update({"on": on, "table": table, "key_column": keycol, "key": key, "how": how})
    if not a["ok"]:
        out["error"] = a["error"]
        if on == "central-view" and a["connected"]:
            # central is up: what failed is its read of another station through postgres_fdw
            out["failed"] = "central's read of a station"
            out["error"] = ("central (machine %s, %s) answered, but it could not read every station through "
                            "postgres_fdw: %s. A query through central needs all three stations; look on each "
                            "station directly instead." % (a["machine"], a["address"], a["error"].split(": ", 1)[-1]))
        return jsonify(out), 503
    out.update({"columns": a["rows"]["columns"], "rows": a["rows"]["rows"], "row_count": len(a["rows"]["rows"]),
                "sql": a["rows"]["sql"]})
    if on == "central-view" and out["rows"]:
        out["stored_on"] = [r[0] for r in out["rows"]]
    if len(stmts) > 1:
        out["detail_tables"] = [{"table": t, "row_count": a[t]["rows"][0][0], "sql": a[t]["sql"]} for t in CLAIM_DETAIL]
    return jsonify(out)


@bp.get("/api/records/random-customer")
def api_random_customer():
    """One existing customer picked at random on one station (for the search form's
    "Fill with random data": a name that exists)."""
    on = arg_choice("on", STATIONS)
    import random
    svc = on or random.choice(STATIONS)
    a = read(svc, [("row", "SELECT holder_id, full_name, birth_year, home_region FROM public.policyholder "
                           "ORDER BY random() LIMIT 1", [])])
    out = {k: a[k] for k in ("station", "machine", "address", "ok", "ms")}
    if not a["ok"]:
        out["error"] = a["error"]
        return jsonify(out), 503
    if a["row"]["rows"]:
        out.update(dict(zip(a["row"]["columns"], a["row"]["rows"][0])))
    return jsonify(out)


STORED = [   # key argument -> the tables that hold rows of that record, with the key column
    ("holder_id", [("policyholder", "holder_id", "holder_id")]),
    ("policy_id", [("policy", "policy_id", "policy_id")]),
    ("claim_id", [("claim", "claim_id", "claim_id"), ("claim_motor", "claim_id", "claim_id"),
                  ("claim_motor_part", "claim_id", "claim_id, part"), ("claim_health", "claim_id", "claim_id"),
                  ("claim_health_item", "claim_id", "claim_id, code"), ("claim_property", "claim_id", "claim_id")]),
]


@bp.get("/api/records/stored")
def api_stored():
    """The rows of one record as they are stored on one database, table by table: read back
    with SELECT on that database, not echoed from the request that wrote them."""
    on = arg_choice("on", DATABASES, required=True)
    stmts, order = [], []
    for arg, tables in STORED:
        key = arg_int(arg, 1, 2 ** 31 - 1)
        if key is None:
            continue
        for table, col, by in tables:
            stmts.append((table, "SELECT * FROM public.%s WHERE %s = %%s ORDER BY %s" % (table, col, by), [key]))
            order.append(table)
    if not stmts:
        raise Refused("give at least one of holder_id, policy_id, claim_id")
    a = read(on, stmts)
    out = {k: a[k] for k in ("station", "machine", "address", "ok", "ms")}
    if not a["ok"]:
        out["error"] = a["error"]
        return jsonify(out), 503
    out["tables"] = [{"table": t, "row_count": len(a[t]["rows"]), "columns": a[t]["columns"], "rows": a[t]["rows"],
                      "sql": a[t]["sql"]} for t in order]
    out["read"] = "SELECT on %s itself, over its own connection, after the write" % on
    return jsonify(out)


@bp.get("/records")
def page():
    with open(PAGE_FILE, encoding="utf-8") as f:
        return Response(shell.wrap(f.read(), "records"), mimetype="text/html")
