"""Entry UI (plan 5.1): `make entry` runs this in the tools image on central's machine.

HTML page at / (ridb/entry_page.html inside the shared shell, ridb/shell.py; its navigation links
point at the dashboard app). The dashboard app serves the same page at /entry and passes its
API calls on to this service, so the web app needs the dashboard port only. JSON API for curl:
  POST /api/contract {full_name, birth_year, home_region, plan_code, start_date?, end_date?, premium}
                     one business record: the customer and the contract, written as ONE local
                     transaction on the station of home_region (policyholder + policy), then
                     mirrored. With holder_id instead of the customer fields: a contract for an
                     existing customer (one policy row on the holder's station).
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
409: the same claim (same policy, claim date, type, amount and detail) or the same contract (same
customer, plan and start date) is already on the station; nothing is written. A deliberate repeat
is sent again with allow_duplicate: 1. 422: the database refused a statement and the whole
transaction was rolled back. Every write answers with `steps`: the transaction statement by
statement (the page draws the trace from it).
"""
import logging
import os
import threading
import time

from flask import Flask, Response, jsonify, request

from ridb import config, entry, shell

app = Flask(__name__)
CFG = config.load()
MIRROR = entry.Mirror(CFG)
LOCK_RANDOM = threading.Lock()
PAGE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "entry_page.html")


class BadBody(Exception):
    """The request body is JSON but not an object."""


@app.errorhandler(BadBody)
def bad_body(e):
    return jsonify({"ok": False, "error": str(e)}), 400


def body():
    if request.is_json:
        data = request.get_json(silent=True)
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise BadBody("The request body must be a JSON object such as {\"full_name\": ...}, got a JSON %s. "
                          "Nothing was written." % ("list" if isinstance(data, list) else type(data).__name__))
        return data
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


@app.post("/api/contract")
def api_contract():
    return run(entry.add_contract, body())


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


@app.get("/favicon.ico")
def favicon():
    return Response(shell.ICON, mimetype="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


def dash_url():
    """The dashboard app as this browser can reach it: the host name the browser used for this
    page, with the dashboard's published port (deploy.toml's address if the request has none)."""
    host = request.host or ""
    if host.startswith("["):                       # [IPv6]:port
        host = host[:host.find("]") + 1]
    else:
        host = host.split(":", 1)[0]
    if not host or not all(c.isalnum() or c in ".-[]:" for c in host):
        host = CFG["machines"][CFG["apps_machine"]]["host"]
    return "http://%s:%d" % (host, CFG["ports"]["dash"])


@app.get("/")
def index():
    with open(PAGE_FILE, encoding="utf-8") as f:
        page = f.read().replace("__API__", "").replace("__DASH__", dash_url())
    return shell.wrap(page, "entry", dash_url())


def mirror_loop():
    while True:
        time.sleep(1)
        try:
            MIRROR.tick()
        except Exception as e:          # keep retrying whatever happens
            app.logger.warning("mirror retry: %s", e)


def main():
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    threading.Thread(target=mirror_loop, daemon=True).start()
    port = int(os.environ.get("ENTRY_LISTEN", "8001"))
    print("entry UI listening on 0.0.0.0:%d (published as http://%s:%d/)"
          % (port, CFG["machines"][CFG["apps_machine"]]["host"], CFG["ports"]["entry"]), flush=True)
    app.run(host="0.0.0.0", port=port, threaded=True)


if __name__ == "__main__":
    main()
