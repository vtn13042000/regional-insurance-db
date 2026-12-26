"""Dashboard (plan 5.2): `make dash` runs this in the tools image on central's machine.

One poller thread per station and one for the reference. Each has its OWN direct psycopg
connection to that database's LAN address and published port (connect timeout 1 s, statement
timeout, tcp_user_timeout). Nothing goes through central or postgres_fdw: the count query below
runs on the station itself, on its local tables. A dead station only stalls its own thread.

This app is also the web app: every page it serves sits in the shared shell (ridb/shell.py:
vertical navigation on the left, themes, icon, UTC+7 clock).

GET /            Monitoring: overall status, station tiles, fragments vs reference, event log
                 (refreshes every second)
GET /api/state   tiles, summary against the reference, event log (JSON, for curl and scripts).
                 `at` (and each event's `at`) is the date and time in UTC+7; the older `time`
                 fields are kept as they were (HH:MM:SS in the container's zone, UTC).
GET /entry       Add records: the entry page. Its API calls go to /entry/api/<name>, which this
                 app passes on to the entry service over the compose network `apps` that the two
                 app containers share (ENTRY_INTERNAL, default http://entry:8001), so the browser
                 needs this one port only. The entry service keeps its own page and API on its port.

The query page (/query, /api/query: an extra beyond the assignment) is a separate blueprint in
ridb/query_app.py, registered below, and so is Records (/records, /api/records/*: search, browse,
find a row on each station) in ridb/records_app.py. Neither touches the pollers; if one fails to
load, the dashboard still runs.
"""
import http.client
import logging
import os
import socket
import threading
import time
import urllib.parse

import psycopg
from flask import Flask, Response, jsonify, redirect, request

from ridb import clock, config, shell

POLL_S = 0.5               # each poller's period
# The entry writes the station first and the reference right after, and the pollers sample
# at different moments, so a fresh write can show "fragments != reference" for one poll.
# A table is reported "differs" only if the mismatch lasts SETTLE_S; before that "settling".
SETTLE_S = 1.5
CONNECT_TIMEOUT_S = 1
STATEMENT_TIMEOUT_MS = 1500
TABLES = config.LOAD_ORDER  # plan, office + the 8 fragmented tables
# One statement, local tables only (no all_* view, no foreign table): exact row counts.
COUNT_SQL = "SELECT " + ", ".join("(SELECT count(*) FROM public.%s)" % t for t in TABLES)

app = Flask(__name__)
CFG = config.load()
LOCK = threading.Lock()
EVENTS = []                # newest last
STATE = {}
T0 = time.time()
DIFF_SINCE = {}            # table -> time the summary first saw fragments != reference


def now():
    return time.time()


def event(svc, kind, text):
    with LOCK:
        t = now()
        # `time` is kept as it was (container zone); `at` is what the page shows: date + UTC+7
        EVENTS.append({"t": round(t, 3), "time": time.strftime("%H:%M:%S"), "at": clock.stamp(t),
                       "station": svc, "kind": kind, "text": text})
        del EVENTS[:-200]


def connect(svc):
    s = CFG["services"][svc]
    # direct connection to the station itself (LAN address + published port), autocommit
    return psycopg.connect(host=s["host"], port=s["port"], dbname=CFG["db"]["name"],
                           user=CFG["db"]["user"], password=config.password(),
                           connect_timeout=CONNECT_TIMEOUT_S, autocommit=True,
                           application_name="ridb-dash", tcp_user_timeout=1500,
                           keepalives=1, keepalives_idle=1, keepalives_interval=1, keepalives_count=1,
                           options="-c statement_timeout=%d" % STATEMENT_TIMEOUT_MS)


def short(e):
    diag = getattr(e, "diag", None)
    msg = (diag.message_primary if diag is not None and diag.message_primary else str(e)).strip()
    # the first line says what happened; libpq's further lines are hints
    return ([l.strip() for l in msg.splitlines() if l.strip()] or [e.__class__.__name__])[0][:200]


def poller(svc):
    s = CFG["services"][svc]
    st = {"station": svc, "machine": s["machine"], "address": "%s:%d" % (s["host"], s["port"]),
          "state": "unknown", "counts": None, "last_ok": None, "last_poll": None, "error": None,
          "since": now(), "ms": None, "polls": 0}
    with LOCK:
        STATE[svc] = st
    conn = None
    while True:
        t = now()
        try:
            if conn is None or conn.closed or conn.broken:
                conn = connect(svc)
            row = conn.execute(COUNT_SQL).fetchone()
            counts = dict(zip(TABLES, row))
            ms = round((now() - t) * 1000, 1)
            with LOCK:
                prev_state, prev = st["state"], st["counts"]
                st.update(state="up", counts=counts, last_ok=now(), error=None, ms=ms)
                if prev_state != "up":
                    st["since"] = now()
            if prev_state == "down":
                event(svc, "restored", "connection restored (%s, machine %s)" % (st["address"], st["machine"]))
            elif prev_state == "unknown":
                event(svc, "connected", "connected (%s, machine %s)" % (st["address"], st["machine"]))
            if prev is not None:
                diff = ["%+d %s" % (counts[k] - prev[k], k) for k in TABLES if counts[k] != prev[k]]
                if diff:
                    event(svc, "rows", ", ".join(diff))
        except psycopg.Error as e:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            conn = None
            with LOCK:
                prev_state = st["state"]
                st.update(state="down", error=short(e))
                if prev_state != "down":
                    st["since"] = now()
            if prev_state != "down":
                event(svc, "lost", "connection lost: %s" % short(e))
        with LOCK:
            st["last_poll"] = now()
            st["polls"] += 1
        time.sleep(max(0.05, POLL_S - (now() - t)))


def summary(tiles):
    ref = tiles.get("reference", {})
    ref_counts = ref.get("counts") if ref.get("state") == "up" else None
    down = [s for s in config.STATIONS if tiles[s]["state"] != "up"]
    rows = []
    for t in TABLES:
        r = {"table": t, "reference": ref_counts[t] if ref_counts else None}
        if t in config.CATALOGS:
            reps = {s: tiles[s]["counts"][t] for s in config.STATIONS if tiles[s]["state"] == "up"}
            r["kind"] = "replicated"
            r["stations"] = reps
            r["total"] = None
            vals = set(reps.values())
            if down:
                r["status"] = "incomplete"
            elif ref_counts is None:
                r["status"] = "no reference"
            else:
                r["status"] = "ok" if vals == {ref_counts[t]} else "differs"
        else:
            r["kind"] = "fragmented"
            r["stations"] = {s: tiles[s]["counts"][t] if tiles[s]["state"] == "up" else None
                             for s in config.STATIONS}
            if down:
                r["total"] = None
                r["status"] = "incomplete"
            else:
                r["total"] = sum(r["stations"].values())
                if ref_counts is None:
                    r["status"] = "no reference"
                else:
                    r["status"] = "ok" if r["total"] == ref_counts[t] else "differs"
        rows.append(r)
    t = now()
    with LOCK:
        for r in rows:
            if r["status"] == "differs":
                since = DIFF_SINCE.setdefault(r["table"], t)
                if t - since < SETTLE_S:
                    r["status"] = "settling"
                r["differs_for_s"] = round(t - since, 2)
            else:
                DIFF_SINCE.pop(r["table"], None)
    return {"rows": rows, "down": down, "reference_up": ref_counts is not None, "settle_s": SETTLE_S}


def snapshot():
    with LOCK:
        return {k: dict(v, counts=dict(v["counts"]) if v["counts"] else None) for k, v in STATE.items()}


def summarizer():
    """Evaluate the summary 4 times a second, so "differs since" does not depend on how often
    browsers ask for /api/state."""
    while True:
        try:
            tiles = snapshot()
            if all(s in tiles for s in config.DB_SERVICES):
                summary(tiles)
        except Exception:
            pass
        time.sleep(0.25)


@app.get("/api/state")
def api_state():
    tiles = snapshot()
    with LOCK:
        events = list(EVENTS[-60:])
    t = now()
    for v in tiles.values():
        v["age_s"] = round(t - v["last_ok"], 2) if v["last_ok"] else None
    res = jsonify({"now": round(t, 3), "time": time.strftime("%H:%M:%S"), "at": clock.stamp(t),
                   "tz": clock.TZ_NAME, "poll_s": POLL_S,
                   "tiles": tiles, "order": config.DB_SERVICES, "summary": summary(tiles),
                   "events": events, "entry": "http://%s:%d/" % (CFG["machines"][CFG["apps_machine"]]["host"],
                                                                  CFG["ports"]["entry"])})
    # read-only state; lets the entry service's own page (other port) show the database list
    res.headers["Access-Control-Allow-Origin"] = "*"
    return res


@app.get("/healthz")
def healthz():
    return "ok\n"


@app.get("/favicon.ico")
def favicon():
    return Response(shell.ICON, mimetype="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


@app.get("/")
def index():
    return shell.wrap(PAGE, "monitor")


# ---------------------------------------------------------------- Add records (/entry)
# The databases are always reached over <LAN address>:<published port> (docker-compose.yml
# explains why). This one hop is different on purpose: the dash and entry containers are both
# on the compose network `apps` of central's machine, so the dashboard app calls the entry
# service by its service name there. Going out to the published port instead would be the
# "container to its own machine's published port over a shared bridge" path that the host
# firewall drops.
ENTRY_INTERNAL = os.environ.get("ENTRY_INTERNAL", "http://entry:8001").rstrip("/")
ENTRY_CONNECT_S = 3        # name lookup + TCP connect: an absent entry service fails within this
ENTRY_READ_S = 900         # a write can be long (N = 10,000 random claims)
ENTRY_PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "entry_page.html")
ENTRY_API = {"GET": {"catalog", "sample", "policy-info", "status", "config"},
             "POST": {"contract", "holder", "policy", "claim", "random"}}


@app.get("/entry")
def entry_page():
    with open(ENTRY_PAGE, encoding="utf-8") as f:
        return shell.wrap(f.read().replace("__API__", "/entry").replace("__DASH__", ""), "entry")


@app.get("/entry/")
def entry_slash():
    return redirect("/entry", code=308)


def entry_address():
    """(host, port) of the entry service, the name resolved within ENTRY_CONNECT_S. The lookup
    runs in its own thread because a resolver cannot be given a timeout, and on a LAN without
    internet a lookup of a stopped container's name can wait for the upstream DNS."""
    u = urllib.parse.urlsplit(ENTRY_INTERNAL)
    host, port, box = u.hostname, u.port or 80, {}

    def look():
        try:
            box["ip"] = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)[0][4][0]
        except OSError as e:
            box["err"] = e

    th = threading.Thread(target=look, daemon=True)
    th.start()
    th.join(ENTRY_CONNECT_S)
    if "ip" in box:
        return box["ip"], port
    raise OSError("name '%s' not found" % host if "err" in box
                  else "name lookup for '%s' did not finish in %d s" % (host, ENTRY_CONNECT_S))


@app.route("/entry/api/<name>", methods=["GET", "POST"])
def entry_api(name):
    """Pass one entry API call on to the entry service and return its answer and status code
    unchanged (200 written, 4xx refused, 409 same record again, 422 rolled back, 503 station
    down). 502 if the service does not answer."""
    if name not in ENTRY_API[request.method]:
        return jsonify({"ok": False, "error": "unknown entry API call"}), 404
    path = "/api/%s" % name
    if request.query_string:
        path += "?" + request.query_string.decode("ascii", "replace")
    conn = None
    try:
        host, port = entry_address()
        conn = http.client.HTTPConnection(host, port, timeout=ENTRY_CONNECT_S)
        conn.connect()
        conn.sock.settimeout(ENTRY_READ_S)
        if request.method == "POST":
            conn.request("POST", path, body=request.get_data(),
                         headers={"Content-Type": request.content_type or "application/json"})
        else:
            conn.request("GET", path)
        r = conn.getresponse()
        return Response(r.read(), status=r.status, mimetype="application/json")
    except (OSError, http.client.HTTPException) as e:
        return jsonify({"ok": False, "entry_service": "down",
                        "error": "The entry service does not answer (%s: %s). Nothing was written. "
                                 "Start it with `make entry`." % (ENTRY_INTERNAL, e)}), 502
    finally:
        if conn is not None:
            conn.close()


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Monitoring · Regional Insurance DB</title>
<!-- Monitoring page. Colours, base typography, the page header and the navigation come from
     ridb/shell.py. No external resources. -->
<style>
.wrap{display:grid;gap:16px}
.banner{border-radius:8px;padding:10px 14px;border:1px solid var(--line);border-left-width:6px;background:var(--card);display:flex;gap:4px 18px;flex-wrap:wrap;align-items:baseline;min-height:44px}
.banner b{font-size:15px}.banner span{font-size:13px;color:var(--ink2)}
.banner.good{background:var(--okbg);border-color:var(--okline);border-left-color:var(--ok-solid)}.banner.good b{color:var(--ok)}
.banner.bad{background:var(--badbg);border-color:var(--badline);border-left-color:var(--bad-solid)}.banner.bad b{color:var(--bad)}
.banner.mid{background:var(--warnbg);border-color:var(--warnline)}.banner.mid b{color:var(--warn)}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(228px,1fr));gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-top:4px solid var(--faint);border-radius:8px;padding:10px 12px 8px;min-width:0}
.tile.up{border-top-color:var(--ok-solid)}
.tile.down{background:var(--badbg);border-color:var(--badline);border-top-color:var(--bad-solid)}
.tile h2{margin:0;font-size:16px;font-weight:600;display:flex;align-items:center;gap:8px}
.tile h2 .sw{flex:0 0 10px;width:10px;height:10px;border-radius:2px}
.tile h2 .badge{margin-left:auto}
.badge{font-size:12px;font-weight:700;padding:1px 9px;border-radius:10px;white-space:nowrap;color:var(--card);background:var(--mute)}
.up .badge{background:var(--ok-solid);color:var(--on-solid)}.down .badge{background:var(--bad-solid);color:var(--on-solid)}
.meta{font-size:12px;color:var(--mute)}
.tile .meta{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;font-variant-numeric:tabular-nums}
.tile .st{font-size:12px;color:var(--mute);min-height:2.9em;margin-bottom:2px;word-break:break-word;font-variant-numeric:tabular-nums}
.tile.down .st{color:var(--bad);font-weight:500}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{padding:2px 4px;text-align:right;font-size:13px;white-space:nowrap}
td:first-child,th:first-child{text-align:left}
th{color:var(--mute);font-weight:600;border-bottom:1px solid var(--line)}
#sum td{border-bottom:1px solid var(--line2);padding:3px 6px}#sum th{padding:3px 6px}
td.changed{background:var(--hl)}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px 14px;min-width:0}
.card h2{margin:0 0 8px;font-size:15px;font-weight:600;display:flex;gap:6px 12px;align-items:baseline;flex-wrap:wrap}
.card h2 small{font-size:12px;font-weight:400;color:var(--mute)}
.tblwrap{overflow-x:auto}
.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:700}.inc{color:var(--warn);font-weight:600}
.ev{font-size:13px;max-height:372px;overflow-y:auto}
.ev div{display:grid;grid-template-columns:auto auto minmax(0,1fr);gap:0 10px;padding:3px 2px;border-bottom:1px solid var(--line2)}
.ev .t{color:var(--mute);font-variant-numeric:tabular-nums;white-space:nowrap}
.ev .s{font-weight:600;min-width:62px}
.ev .lost .x{color:var(--bad);font-weight:600}.ev .restored .x,.ev .connected .x{color:var(--ok);font-weight:600}
.ev .none{display:block;color:var(--mute)}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px;align-items:start}
@media (max-width:520px){.two{grid-template-columns:minmax(0,1fr)}}
</style></head><body>
<header><h1>Monitoring · Giám sát</h1><span class="note" id="clock">loading…</span></header>
<main class="wrap" id="main" tabindex="-1">
<div class="banner" id="banner" role="status"><b>Loading…</b></div>
<section class="tiles" id="tiles" aria-label="Databases: the three stations and the reference"></section>
<div class="two">
<section class="card" aria-labelledby="h-sum"><h2 id="h-sum">Fragments vs reference · Tổng hợp</h2>
<div class="tblwrap"><table id="sum"></table></div>
<p class="meta">Fragmented tables: north + central + south against the reference. If a station is down the total is shown as incomplete, not as a number. Right after a write the station and the reference are sampled at different moments: a difference shorter than 1.5 s is shown as "settling", a longer one as ≠. Read directly from each station, not through postgres_fdw.</p></section>
<section class="card" aria-labelledby="h-ev"><h2 id="h-ev">Event log · Sự kiện <small id="evtz"></small></h2>
<div class="ev" id="ev" role="log" aria-live="off" aria-labelledby="h-ev" tabindex="0"></div></section>
</div></main>
<script>
const $=s=>document.querySelector(s);let last={};const shown={};
const fmt=n=>n==null?'—':n.toLocaleString('en-US');
function esc(s){return String(s==null?'':s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}
// the page is redrawn every second: touch the DOM only where the content changed, so nothing
// jumps, a text selection survives and the event log keeps its scroll position
function put(sel,h){if(shown[sel]!==h){$(sel).innerHTML=h;shown[sel]=h;}}
function tile(s,v,now){const c=v.counts||{},up=v.state==='up',down=v.state==='down';
 const rows=Object.keys(c).map(t=>{const ch=last[s]&&last[s][t]!==undefined&&last[s][t]!==c[t];
  return '<tr><td>'+esc(t)+'</td><td class="'+(ch?'changed':'')+'">'+fmt(c[t])+'</td></tr>';}).join('');
 const badge=up?'<span aria-hidden="true">●</span> UP':down?'<span aria-hidden="true">✕</span> DOWN':'… connecting';
 const st=up?'answered in '+v.ms+' ms<br>up since '+RIDB.stamp(v.since*1000):down?esc(v.error||'no answer')+'<br>down for '+Math.max(0,Math.round(now-v.since))+' s · last data '+(v.age_s!=null?Math.round(v.age_s)+' s ago':'never'):'first connection…';
 return '<h2><i class="sw" style="background:var(--'+esc(s)+')" aria-hidden="true"></i>'+esc(s)+'<span class="badge">'+badge+'</span></h2>'+
 '<div class="meta" title="machine '+esc(v.machine)+' · '+esc(v.address)+'">machine '+esc(v.machine)+' · '+esc(v.address)+'</div><div class="st">'+st+'</div>'+
 '<table><tr><th scope="col">table</th><th scope="col">rows'+(down?' (last seen)':'')+'</th></tr>'+rows+'</table>';}
function render(j){const tz=j.tz||RIDB.tz;
 put('#clock','updated '+esc(j.at||RIDB.stamp(j.now*1000))+' ('+esc(tz)+') · each database polled every '+j.poll_s+' s');banner(j);
 const order=j.order.filter(s=>j.tiles[s]);
 if(shown.order!==order.join()){$('#tiles').innerHTML=order.map(s=>'<article class="tile" id="tile-'+s+'" aria-label="'+s+'"></article>').join('');shown.order=order.join();
  for(const k in shown)if(k.startsWith('#tile-'))delete shown[k];}
 for(const s of order){const v=j.tiles[s],e=$('#tile-'+s),cls='tile '+(v.state==='up'?'up':v.state==='down'?'down':'unknown');if(e.className!==cls)e.className=cls;put('#tile-'+s,tile(s,v,j.now));}
 const sm=j.summary;let h='<tr><th scope="col">table</th><th scope="col">north</th><th scope="col">central</th><th scope="col">south</th><th scope="col">total</th><th scope="col">reference</th><th scope="col">check</th></tr>';
 for(const r of sm.rows){const st=r.stations;const tot=r.kind==='replicated'?'3 copies':(r.total==null?'<span class="inc">incomplete</span>':fmt(r.total));
  const flag=r.status==='ok'?'<span class="ok">= ✓</span>':r.status==='incomplete'?'<span class="inc">'+esc(sm.down.join(', '))+' down</span>':r.status==='differs'?'<span class="bad">≠ ('+r.differs_for_s+' s)</span>':r.status==='settling'?'<span class="inc">settling…</span>':'<span class="inc">'+esc(r.status)+'</span>';
  h+='<tr><td>'+esc(r.table)+'</td><td>'+fmt(st.north)+'</td><td>'+fmt(st.central)+'</td><td>'+fmt(st.south)+'</td><td>'+tot+'</td><td>'+fmt(r.reference)+'</td><td>'+flag+'</td></tr>';}
 put('#sum',h);
 put('#evtz','date and time in '+esc(tz)+', newest first');
 const mark={lost:'✕ ',restored:'✓ ',connected:'✓ '};
 put('#ev',j.events.length?j.events.slice().reverse().map(e=>'<div class="'+esc(e.kind)+'"><span class="t">'+esc(e.at||RIDB.stamp(e.t*1000))+'</span><span class="s">'+esc(e.station)+'</span><span class="x">'+(mark[e.kind]||'')+esc(e.text)+'</span></div>').join(''):'<div class="none">No events yet.</div>');
 last={};for(const s in j.tiles)last[s]=j.tiles[s].counts||{};}
function banner(j){const all=j.order.filter(s=>j.tiles[s]),down=all.filter(s=>j.tiles[s].state!=='up');
 const rows=j.summary.rows,ok=rows.filter(r=>r.status==='ok').length,diff=rows.filter(r=>r.status==='differs').map(r=>r.table);
 let cls,head,sub;
 if(down.length){cls='bad';head='✕ '+down.length+' of '+all.length+' databases not reachable: '+down.join(', ');
  sub='Totals are shown as incomplete while a database is down. The others keep working; writes to a station that is down are refused, not redirected.';}
 else if(diff.length){cls='bad';head='✕ All '+all.length+' databases up, but '+diff.length+' table'+(diff.length>1?'s differ':' differs')+' from the reference: '+diff.join(', ');sub='north + central + south ≠ reference for longer than '+j.summary.settle_s+' s.';}
 else if(ok<rows.length){cls='mid';head='… All '+all.length+' databases up · '+ok+' of '+rows.length+' tables confirmed, the rest settling';sub='A write reaches the station first and the reference right after.';}
 else{cls='good';head='✓ All '+all.length+' databases up · all '+rows.length+' tables match the reference';sub='north + central + south = reference, read directly from each station.';}
 const b=$('#banner');if(b.className!=='banner '+cls)b.className='banner '+cls;put('#banner','<b>'+esc(head)+'</b><span>'+esc(sub)+'</span>');}
async function tick(){try{const r=await fetch('/api/state',{cache:'no-store'});render(await r.json());}
 catch(e){put('#clock','no answer from the dashboard app since '+RIDB.stamp()+' ('+RIDB.tz+')');const b=$('#banner');b.className='banner bad';
  put('#banner','<b>✕ The dashboard app does not answer</b><span>What is shown below is the last state received. '+esc(e)+'</span>');}}
tick();setInterval(tick,1000);
</script></body></html>"""


try:                       # extra: the query page, kept apart from the dashboard's code path
    from ridb import query_app
    app.register_blueprint(query_app.bp)
except Exception as _e:    # never let the extra break the dashboard
    import traceback
    traceback.print_exc()
    print("dashboard: query page disabled: %s" % _e, flush=True)


try:                       # extra: Records (search, browse, find a row on each station)
    from ridb import records_app
    app.register_blueprint(records_app.bp)
except Exception as _e:    # never let the extra break the dashboard
    import traceback
    traceback.print_exc()
    print("dashboard: records page disabled: %s" % _e, flush=True)


def main():
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    for svc in config.DB_SERVICES:
        threading.Thread(target=poller, args=(svc,), daemon=True, name="poll-" + svc).start()
    threading.Thread(target=summarizer, daemon=True, name="summary").start()
    port = int(os.environ.get("DASH_LISTEN", "8002"))
    print("dashboard listening on 0.0.0.0:%d (published as http://%s:%d/)"
          % (port, CFG["machines"][CFG["apps_machine"]]["host"], CFG["ports"]["dash"]), flush=True)
    app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    main()
