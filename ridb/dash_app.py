"""Dashboard (plan 5.2): `make dash` runs this in the tools image on central's machine.

One poller thread per station and one for the reference. Each has its OWN direct psycopg
connection to that database's LAN address and published port (connect timeout 1 s, statement
timeout, tcp_user_timeout). Nothing goes through central or postgres_fdw: the count query below
runs on the station itself, on its local tables. A dead station only stalls its own thread.

GET /            the page (refreshes every second)
GET /api/state   tiles, summary against the reference, event log (JSON, for curl)

The query page (/query, /api/query: an extra beyond the assignment) is a separate blueprint in
ridb/query_app.py, registered below. It never touches the pollers; if it fails to load, the
dashboard still runs.
"""
import logging
import os
import threading
import time

import psycopg
from flask import Flask, jsonify

from ridb import config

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
        EVENTS.append({"t": round(now(), 3), "time": time.strftime("%H:%M:%S"), "station": svc,
                       "kind": kind, "text": text})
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
    return (msg.splitlines() or [e.__class__.__name__])[-1][:200]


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
    return jsonify({"now": round(t, 3), "time": time.strftime("%H:%M:%S"), "poll_s": POLL_S,
                    "tiles": tiles, "order": config.DB_SERVICES, "summary": summary(tiles),
                    "events": events, "entry": "http://%s:%d/" % (CFG["machines"][CFG["apps_machine"]]["host"],
                                                                   CFG["ports"]["entry"])})


@app.get("/healthz")
def healthz():
    return "ok\n"


@app.get("/")
def index():
    return PAGE


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Dashboard · trạm</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2330;--mute:#667085;--line:#d9dde3;--up:#127a3e;--upbg:#e7f6ec;--down:#b42318;--downbg:#fdecea;--warn:#9a5b00}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{padding:12px 16px;background:#1d2330;color:#fff;display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}
header h1{font-size:17px;margin:0}header a{color:#9cc0ff}#clock{font-size:12px;color:#c7cbd4;font-variant-numeric:tabular-nums}
.wrap{padding:12px 16px;display:grid;gap:12px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}
.tile{background:var(--card);border:2px solid var(--line);border-radius:8px;padding:10px 12px}
.tile.up{border-color:var(--up);background:linear-gradient(var(--upbg),var(--card) 60px)}
.tile.down{border-color:var(--down);background:var(--downbg)}
.tile h2{margin:0;font-size:16px;display:flex;justify-content:space-between;align-items:center}
.badge{font-size:12px;padding:1px 8px;border-radius:10px;color:#fff}.up .badge{background:var(--up)}.down .badge{background:var(--down)}.unknown .badge{background:#888}
.meta{font-size:12px;color:var(--mute)}.err{font-size:12px;color:var(--down);margin-top:4px;word-break:break-word}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{padding:2px 4px;text-align:right;font-size:13px}
td:first-child,th:first-child{text-align:left}th{color:var(--mute);font-weight:500;border-bottom:1px solid var(--line)}
.changed{background:#fff3c4;transition:background 0s}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;overflow-x:auto}
.card h3{margin:0 0 6px;font-size:15px}.ok{color:var(--up)}.bad{color:var(--down);font-weight:600}.inc{color:var(--warn);font-weight:600}
.ev{font-size:13px;max-height:340px;overflow-y:auto}.ev div{padding:2px 0;border-bottom:1px dashed #eee}
.ev .lost{color:var(--down);font-weight:600}.ev .restored,.ev .connected{color:var(--up);font-weight:600}
.two{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:12px}
</style></head><body>
<header><h1>Dashboard · 3 trạm + reference</h1><span id="clock"></span><a id="entry" href="#">entry UI</a><a href="/query">query</a><a href="/figures">figures</a></header>
<div class="wrap">
<div class="tiles" id="tiles"></div>
<div class="two">
<div class="card"><h3>Tổng hợp / Summary: fragments vs reference</h3><table id="sum"></table>
<p class="meta">Fragmented tables: north + central + south against the reference. If a station is down the total is shown as incomplete, not as a number. Right after a write the station and the reference are sampled at different moments: a difference shorter than 1.5 s is shown as "settling", a longer one as ≠. Read directly from each station, not through postgres_fdw.</p></div>
<div class="card"><h3>Sự kiện / Event log</h3><div class="ev" id="ev"></div></div>
</div></div>
<script>
const $=s=>document.querySelector(s);let last={};
const fmt=n=>n==null?'—':n.toLocaleString('en-US');
function tile(s,v){const c=v.counts||{};const rows=Object.keys(c).map(t=>{const ch=last[s]&&last[s][t]!==undefined&&last[s][t]!==c[t];
 return '<tr><td>'+t+'</td><td class="'+(ch?'changed':'')+'">'+fmt(c[t])+'</td></tr>';}).join('');
 const st=v.state==='up'?'UP':v.state==='down'?'DOWN':'…';
 return '<div class="tile '+v.state+'"><h2>'+s+'<span class="badge">'+st+'</span></h2>'+
 '<div class="meta">machine '+v.machine+' · '+v.address+(v.ms!=null&&v.state==='up'?' · '+v.ms+' ms':'')+'</div>'+
 (v.state==='down'?'<div class="err">'+(v.error||'')+'<br>down for '+Math.round(Date.now()/1000-v.since)+' s; last data '+(v.age_s!=null?v.age_s+' s ago':'never')+'</div>':'')+
 '<table><tr><th>table</th><th>rows'+(v.state==='down'?' (last seen)':'')+'</th></tr>'+rows+'</table></div>';}
function render(j){$('#clock').textContent='updated '+j.time+' · pollers every '+j.poll_s+' s';$('#entry').href=j.entry;
 $('#tiles').innerHTML=j.order.filter(s=>j.tiles[s]).map(s=>tile(s,j.tiles[s])).join('');
 const sm=j.summary;let h='<tr><th>table</th><th>north</th><th>central</th><th>south</th><th>total</th><th>reference</th><th></th></tr>';
 for(const r of sm.rows){const st=r.stations;const tot=r.kind==='replicated'?'3 copies':(r.total==null?'<span class="inc">incomplete</span>':fmt(r.total));
  const flag=r.status==='ok'?'<span class="ok">= ✓</span>':r.status==='incomplete'?'<span class="inc">incomplete ('+sm.down.join(', ')+' down)</span>':r.status==='differs'?'<span class="bad">≠ ('+r.differs_for_s+' s)</span>':r.status==='settling'?'<span class="inc">settling…</span>':'<span class="inc">'+r.status+'</span>';
  h+='<tr><td>'+r.table+'</td><td>'+fmt(st.north)+'</td><td>'+fmt(st.central)+'</td><td>'+fmt(st.south)+'</td><td>'+tot+'</td><td>'+fmt(r.reference)+'</td><td>'+flag+'</td></tr>';}
 $('#sum').innerHTML=h;
 $('#ev').innerHTML=j.events.slice().reverse().map(e=>'<div class="'+e.kind+'">'+e.time+' · <b>'+e.station+'</b> · '+e.text+'</div>').join('');
 last={};for(const s in j.tiles)last[s]=j.tiles[s].counts||{};}
async function tick(){try{const r=await fetch('/api/state',{cache:'no-store'});render(await r.json());}catch(e){$('#clock').textContent='dashboard server unreachable: '+e;}}
tick();setInterval(tick,1000);
</script></body></html>"""


try:                       # extra: the query page, kept apart from the dashboard's code path
    from ridb import query_app
    app.register_blueprint(query_app.bp)
except Exception as _e:    # never let the extra break the dashboard
    import traceback
    traceback.print_exc()
    print("dashboard: query page disabled: %s" % _e, flush=True)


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
