"""Entry UI (plan 5.1): `make entry` runs this in the tools image on central's machine.

HTML page at /, JSON API for curl:
  POST /api/holder   {full_name, birth_year, home_region}
  POST /api/policy   {holder_id, plan_code, start_date?, end_date?, premium}
  POST /api/claim    {policy_id, office_id, claim_date?, claim_type?, amount?, status?,
                      (claim_type defaults to the policy's plan line; a different one is refused)
                      motor: plate, damage_level, garage, parts[] | "a,b"
                      health: hospital, days_inpatient, items[{code,cost}] | "CODE:COST,..."
                      property: damaged_area_m2, cause, photos_count
                      force_fail: 1  (test: duplicate the last detail row -> rollback)}
  POST /api/random   {n}
  GET  /api/catalog  plans and offices;  GET /api/sample?station=north&table=policy[&line=health]
  GET  /api/policy-info?policy_id=N   owner station and plan line (the form picks the claim type)
  GET  /api/status   reference mirror queue;  GET /healthz
Form-encoded bodies work too. HTTP status: 200 written, 4xx refused/invalid, 503 station down.
"""
import logging
import os
import threading
import time

from flask import Flask, jsonify, request

from ridb import config, entry

app = Flask(__name__)
CFG = config.load()
MIRROR = entry.Mirror(CFG)
LOCK_RANDOM = threading.Lock()


def body():
    if request.is_json:
        return request.get_json(silent=True) or {}
    data = {}
    for k in request.values:
        vals = request.values.getlist(k)
        data[k] = vals if len(vals) > 1 or k.endswith("[]") else vals[0]
        if k.endswith("[]"):
            data[k[:-2]] = data.pop(k)
    return data


def run(fn, *args):
    sess = entry.Session(CFG)
    try:
        res = fn(sess, MIRROR, *args)
        res["ok"] = True
        app.logger.warning("OK %s", res.get("message"))
        return jsonify(res), 200
    except entry.EntryError as e:
        out = {"ok": False, "error": e.message}
        out.update(e.info)
        app.logger.warning("REFUSED %s", e.message)
        return jsonify(out), e.http
    finally:
        sess.close()


@app.post("/api/holder")
def api_holder():
    return run(entry.add_holder, body())


@app.post("/api/policy")
def api_policy():
    return run(entry.add_policy, body())


@app.post("/api/claim")
def api_claim():
    return run(entry.add_claim, body())


@app.post("/api/random")
def api_random():
    data = body()
    try:
        n = entry.v_int(data, "n", 1, 10000)
    except entry.EntryError as e:
        return jsonify({"ok": False, "error": e.message}), 400
    seed = data.get("seed")
    with LOCK_RANDOM:
        return run(entry.add_random, n, seed)


@app.get("/api/catalog")
def api_catalog():
    sess = entry.Session(CFG)
    try:
        return jsonify(entry.catalogs(sess))
    except entry.EntryError as e:
        return jsonify({"ok": False, "error": e.message}), e.http
    finally:
        sess.close()


@app.get("/api/sample")
def api_sample():
    sess = entry.Session(CFG)
    try:
        return jsonify(entry.sample(sess, request.args.get("station", ""), request.args.get("table", "policy"),
                                    request.args.get("line") or None))
    except entry.EntryError as e:
        return jsonify({"ok": False, "error": e.message}), e.http
    finally:
        sess.close()


@app.get("/api/policy-info")
def api_policy_info():
    sess = entry.Session(CFG)
    try:
        return jsonify(entry.policy_info(sess, request.args.get("policy_id", "")))
    except entry.EntryError as e:
        out = {"ok": False, "error": e.message}
        out.update(e.info)
        return jsonify(out), e.http
    finally:
        sess.close()


@app.get("/api/status")
def api_status():
    st = MIRROR.status()
    st["stations"] = {s: entry.where(CFG, s) for s in config.DB_SERVICES}
    return jsonify(st)


@app.get("/api/config")
def api_config():
    return jsonify({"stations": {s: entry.where(CFG, s) for s in config.DB_SERVICES},
                    "dash": "http://%s:%d/" % (CFG["machines"][CFG["apps_machine"]]["host"], CFG["ports"]["dash"]),
                    "q3": q3_params()})


def q3_params():
    import json
    path = os.path.join(config.ROOT, "results", "q3_params.json")
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


@app.get("/healthz")
def healthz():
    return "ok\n"


@app.get("/")
def index():
    return PAGE


def mirror_loop():
    while True:
        time.sleep(1)
        try:
            MIRROR.tick()
        except Exception as e:          # keep retrying whatever happens
            app.logger.warning("mirror retry: %s", e)


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Nhập liệu · Entry</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2330;--mute:#667085;--line:#d9dde3;--ok:#127a3e;--okbg:#e7f6ec;--err:#b42318;--errbg:#fdecea;--acc:#2456c9}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
header{padding:12px 16px;background:#1d2330;color:#fff;display:flex;gap:16px;align-items:baseline;flex-wrap:wrap}
header h1{font-size:17px;margin:0}header a{color:#9cc0ff}header .st{font-size:12px;color:#c7cbd4}
main{display:grid;grid-template-columns:repeat(auto-fit,minmax(310px,1fr));gap:12px;padding:12px 16px}
section{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}
h2{font-size:15px;margin:0 0 8px}label{display:block;font-size:12px;color:var(--mute);margin-top:6px}
input,select,textarea{width:100%;padding:5px 7px;border:1px solid var(--line);border-radius:5px;font:inherit}
textarea{height:52px}.row{display:flex;gap:8px}.row>*{flex:1}
button{margin-top:10px;padding:6px 12px;border:0;border-radius:5px;background:var(--acc);color:#fff;font:inherit;cursor:pointer}
button.ghost{background:#eef1f6;color:var(--ink)}.hint{font-size:12px;color:var(--mute)}
.typef{border-left:3px solid var(--acc);padding-left:8px;margin-top:8px}
#log{grid-column:1/-1}#log .r{border:1px solid var(--line);border-radius:6px;padding:7px 9px;margin:6px 0;white-space:pre-wrap;font-size:13px}
.r.ok{background:var(--okbg);border-color:#b7e1c5}.r.err{background:var(--errbg);border-color:#f3b8b0}
.r .t{font-size:11px;color:var(--mute)}.x{font-weight:600;color:#9a5b00}
</style></head><body>
<header><h1>Nhập liệu bảo hiểm · Entry</h1><span class="st" id="stmap"></span><a id="dash" href="#">dashboard</a><a id="qpage" href="#">query</a></header>
<main>
<section><h2>1 · Người được bảo hiểm / Holder</h2>
<form data-api="holder">
<label>Họ tên / full name</label><input name="full_name" required value="Nguyễn Văn Demo">
<div class="row"><div><label>Năm sinh / birth year</label><input name="birth_year" type="number" value="1990" required></div>
<div><label>Vùng / home region → station</label><select name="home_region"><option>north</option><option>central</option><option selected>south</option></select></div></div>
<button>Thêm / Add holder</button></form></section>

<section><h2>2 · Hợp đồng / Policy</h2>
<form data-api="policy">
<label>Holder ID (station found by asking each station)</label><input name="holder_id" type="number" required>
<label>Gói / plan</label><select name="plan_code" class="plans"></select>
<div class="row"><div><label>Start</label><input name="start_date" type="date"></div><div><label>End (default +1 year)</label><input name="end_date" type="date"></div></div>
<label>Phí / premium (VND)</label><input name="premium" value="5000000" required>
<button>Thêm / Add policy</button></form></section>

<section><h2>3 · Hồ sơ bồi thường / Claim</h2>
<form data-api="claim">
<div class="row"><div><label>Policy ID</label><input name="policy_id" id="polid" type="number" required></div>
<div><label>&nbsp;</label><button type="button" class="ghost" id="pickpol">random north policy</button></div></div>
<label>Văn phòng nộp / filing office</label><select name="office_id" class="offices"></select>
<div class="row"><div><label>Ngày / date</label><input name="claim_date" type="date"></div>
<div><label>Status</label><select name="status"><option>pending</option><option>approved</option><option>rejected</option></select></div></div>
<p class="hint" id="polinfo"></p>
<div class="row"><div><label>Loại / claim type (jsonb) = policy's plan line</label><select name="claim_type" id="ctype"><option>motor</option><option>health</option><option>property</option></select></div>
<div><label>Số tiền / amount (health: blank = sum of items)</label><input name="amount" value="12000000"></div></div>
<div class="typef" data-type="motor"><div class="row"><div><label>plate</label><input name="plate" value="51F-123.45"></div>
<div><label>damage_level</label><select name="damage_level"><option>light</option><option selected>medium</option><option>heavy</option></select></div></div>
<label>garage</label><input name="garage" value="Gara Phú Mỹ"><label>parts (comma separated)</label><input name="parts" value="door,mirror"></div>
<div class="typef" data-type="health"><div class="row"><div><label>hospital</label><input name="hospital" value="BV Chợ Rẫy"></div>
<div><label>days_inpatient</label><input name="days_inpatient" type="number" value="6"></div></div>
<label>items (CODE:COST, one per line or comma separated)</label><textarea name="items">SURG:18000000
DRUG:4500000</textarea></div>
<div class="typef" data-type="property"><div class="row"><div><label>damaged_area_m2</label><input name="damaged_area_m2" value="35.5"></div>
<div><label>photos_count</label><input name="photos_count" type="number" value="8"></div></div>
<label>cause</label><select name="cause"><option>flood</option><option>fire</option><option>storm</option><option>theft</option></select></div>
<label style="margin-top:10px"><input type="checkbox" name="force_fail" value="1" style="width:auto"> test rollback: make a detail row fail after the header insert</label>
<button>Thêm / Add claim</button></form></section>

<section><h2>4 · Thêm N dòng ngẫu nhiên / Add N random claims</h2>
<form data-api="random"><label>N</label><input name="n" type="number" value="100" min="1" max="10000">
<p class="hint">Random existing policies, station by region share 40/17/43, about 7% filed at another region's office. Rows for an unreachable station are reported as failed.</p>
<button>Thêm N / Add N</button></form>
<p class="hint" id="mirror"></p></section>

<section id="log"><h2>Kết quả / Results</h2><div id="out"></div></section>
</main>
<script>
const $=s=>document.querySelector(s);
function show(ok,text){const d=document.createElement('div');d.className='r '+(ok?'ok':'err');
 d.innerHTML='<div class="t">'+new Date().toLocaleTimeString()+'</div>';d.appendChild(document.createTextNode(text));
 $('#out').prepend(d);}
function fmt(j){let s=j.ok?j.message:('ERROR: '+j.error);
 if(j.failed_statement)s+='\nfailed at '+j.failed_statement;
 if('header_left' in j)s+='\nclaim header '+j.key+' left on '+j.station+': '+(j.header_left?'YES (bug)':'no');
 if(j.mirror&&j.mirror.mirrored===false)s+='\nreference mirror: queued ('+j.mirror.pending+' pending): '+j.mirror.error;
 else if(j.mirror&&j.mirror.mirrored)s+='\nreference mirror: applied';
 if(j.errors&&j.errors.length)s+='\n'+j.errors.join('\n');return s;}
document.querySelectorAll('form').forEach(f=>f.addEventListener('submit',async e=>{e.preventDefault();
 const fd=new FormData(f),o={};for(const[k,v]of fd.entries()){if(v!=='')o[k]=v;}
 if(f.dataset.api==='claim'){const t=o.claim_type;f.querySelectorAll('.typef').forEach(x=>{if(x.dataset.type!==t)x.querySelectorAll('[name]').forEach(i=>delete o[i.name]);});}
 const b=f.querySelector('button:not([type=button])');b.disabled=true;
 try{const r=await fetch('/api/'+f.dataset.api,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(o)});
  const j=await r.json();show(j.ok,fmt(j));
  if(j.ok&&f.dataset.api==='holder')document.querySelector('[name=holder_id]').value=j.key;
  if(j.ok&&f.dataset.api==='policy'){$('#polid').value=j.key;polinfo();}}
 catch(err){show(false,'ERROR: '+err);}finally{b.disabled=false;status();}}));
function types(){const t=$('#ctype').value;document.querySelectorAll('.typef').forEach(x=>x.style.display=x.dataset.type===t?'':'none');}
$('#ctype').addEventListener('change',types);types();
async function polinfo(){const v=$('#polid').value;if(!v){$('#polinfo').textContent='';return;}
 try{const j=await (await fetch('/api/policy-info?policy_id='+encodeURIComponent(v))).json();
  if(j.plan_line){$('#ctype').value=j.plan_line;types();
   $('#polinfo').textContent='policy '+j.policy_id+': '+j.plan_line+' plan, on '+j.station+' (machine '+j.machine+', '+j.address+'), holder region '+j.holder_region;}
  else $('#polinfo').textContent=j.error;}catch(e){$('#polinfo').textContent=''+e;}}
$('#polid').addEventListener('change',polinfo);
$('#pickpol').onclick=async()=>{const r=await fetch('/api/sample?station=north&table=policy');const j=await r.json();
 if(j.key){$('#polid').value=j.key;polinfo();}else show(false,'ERROR: '+j.error);};
async function status(){try{const j=await (await fetch('/api/status')).json();
 $('#mirror').textContent='Reference mirror: '+(j.pending?j.pending+' write(s) queued, last error: '+j.last_error:'up to date')+(j.unverified?', '+j.unverified+' unknown-outcome write(s) to check':'');}catch(e){}}
(async()=>{const c=await (await fetch('/api/config')).json();$('#dash').href=c.dash;$('#qpage').href=c.dash+'query';
 $('#stmap').textContent=Object.entries(c.stations).map(([s,w])=>s+' @ '+w.machine+' '+w.address).join(' · ');
 if(c.q3){const d=document.querySelector('[name=claim_date]');d.value=c.q3.month+'-15';}
 const k=await (await fetch('/api/catalog')).json();
 if(k.plans)$('.plans').innerHTML=k.plans.map(p=>'<option value="'+p[0]+'">'+p[0]+' · '+p[1]+' ('+p[2]+')</option>').join('');
 if(k.offices)$('.offices').innerHTML=k.offices.map(o=>'<option value="'+o[0]+'"'+(c.q3&&o[0]==c.q3.office_id?' selected':'')+'>'+o[0]+' · '+o[1]+' ('+o[2]+')</option>').join('');
 status();})();
</script></body></html>"""


def main():
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    threading.Thread(target=mirror_loop, daemon=True).start()
    port = int(os.environ.get("ENTRY_LISTEN", "8001"))
    print("entry UI listening on 0.0.0.0:%d (published as http://%s:%d/)"
          % (port, CFG["machines"][CFG["apps_machine"]]["host"], CFG["ports"]["entry"]), flush=True)
    app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    main()
