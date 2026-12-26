#!/usr/bin/env python3
"""Demo driver for D7/D8 through the entry UI's HTTP API, timed against the dashboard.

Host side, Python >= 3.8, standard library only. It needs a checkout with deploy.toml (for the
URLs) and talks only HTTP to the entry UI and dashboard, so it runs on any machine of the
deployment, not only central's. The Q3 office/month come from the entry API (/api/config).
`d8` and `refdown` also run `make stop/start STATION=..`, which run locally or are forwarded
over SSH to the station's machine as usual (that needs SSH from the device running the script).

  python3 scripts/demo.py d7                 holder + policy on south, a cross-region claim at the
                                             Q3 office/month, then 100 random claims; each step
                                             timed until the dashboard shows it
  python3 scripts/demo.py kinds              one claim of each type (motor, health, property)
  python3 scripts/demo.py rollback           forced detail-row failure per type: no header left
  python3 scripts/demo.py d8 [--station S]   stop S (default south): tile red, writes refused,
                                             random rows fail for S only; start S: green again
  python3 scripts/demo.py refdown            stop the reference; timed single writes and 100
                                             random rows (no stall); start it: queue replayed
Every ID comes from the API responses, so a run never depends on rows of an earlier run.
"""
import argparse
import json
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from ridb import config  # noqa: E402

CFG = config.load()
APPS = CFG["machines"][CFG["apps_machine"]]["host"]
ENTRY = "http://%s:%d" % (APPS, CFG["ports"]["entry"])
DASH = "http://%s:%d" % (APPS, CFG["ports"]["dash"])
PAGE_REFRESH_S = 1.0       # the dashboard page fetches /api/state every second
FAILURES = []


def http(method, url, data=None, timeout=120):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json"} if body else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "{}")


def post(path, data):
    return http("POST", ENTRY + path, data)


def state():
    return http("GET", DASH + "/api/state", timeout=5)[1]


def counts(st, svc):
    t = st["tiles"][svc]
    return dict(t["counts"]) if t["counts"] else None


def check(cond, text):
    print("   %s %s" % ("PASS" if cond else "FAIL", text))
    if not cond:
        FAILURES.append(text)
    return cond


def wait_until(pred, t0, timeout=5.0):
    """Poll the dashboard's /api/state until pred(state) is true. Seconds since t0, or None."""
    while time.time() - t0 < timeout:
        st = state()
        if pred(st):
            return round(time.time() - t0, 3), st
        time.sleep(0.02)
    return None, state()


def settled_counts(svc, timeout=5.0):
    """A station's counts once the dashboard has caught up with earlier writes: two polls
    PAGE_REFRESH_S apart that agree (so a write of the previous command is not missed)."""
    t0 = time.time()
    prev = counts(state(), svc)
    while time.time() - t0 < timeout:
        time.sleep(PAGE_REFRESH_S)
        cur = counts(state(), svc)
        if cur == prev:
            return cur
        prev = cur
    return prev


def timed_tile(t0, svc, table, before, delta=1):
    lat, st = wait_until(lambda s: (counts(s, svc) or {}).get(table, -1) >= before + delta, t0)
    if lat is None:
        check(False, "dashboard %s.%s did not reach %d within 5 s" % (svc, table, before + delta))
        return None
    check(lat + PAGE_REFRESH_S <= 2.0,
          "dashboard tile %s.%s %d -> %d after %.3f s (from request start; page refresh adds <= %.1f s -> <= %.2f s)"
          % (svc, table, before, counts(st, svc)[table], lat, PAGE_REFRESH_S, lat + PAGE_REFRESH_S))
    return lat


def show(code, j):
    msg = j.get("message") or j.get("error")
    print("   HTTP %d: %s" % (code, msg))
    m = j.get("mirror")
    if isinstance(m, dict) and "mirrored" in m:
        print("   reference mirror: %s" % ("applied" if m["mirrored"] else "QUEUED (%s pending): %s"
                                           % (m["pending"], m.get("error"))))


def q3():
    """Q3 office/month as the entry UI knows them (results/q3_params.json on central's
    machine); falls back to the local file."""
    try:
        code, c = http("GET", ENTRY + "/api/config", timeout=5)
        if code == 200 and c.get("q3"):
            return c["q3"]
    except (OSError, ValueError):
        pass
    with open(os.path.join(ROOT, "results", "q3_params.json"), encoding="utf-8") as f:
        return json.load(f)


def claim_fields(ctype, r):
    if ctype == "motor":
        return {"plate": "51F-%d.%d" % (r.randint(100, 999), r.randint(10, 99)), "damage_level": "medium",
                "garage": "Gara Demo", "parts": ["door", "mirror", "hood"], "amount": 12000000}
    if ctype == "health":
        return {"hospital": "BV Demo", "days_inpatient": 6,
                "items": [{"code": "SURG", "cost": 18000000}, {"code": "DRUG", "cost": 4500000},
                          {"code": "LAB", "cost": 700000}]}
    return {"damaged_area_m2": "35.5", "cause": "storm", "photos_count": 8, "amount": 40000000}


# --------------------------------------------------------------------------------------- D7
def d7(args):
    r = random.Random()
    p = q3()
    st = state()
    print("== D7 through %s, dashboard %s" % (ENTRY, DASH))
    print("[1] holder for south (machine %s)" % CFG["services"]["south"]["machine"])
    before = counts(st, "south")["policyholder"]
    t0 = time.time()
    code, j = post("/api/holder", {"full_name": "Trần Thị Demo %d" % r.randint(1, 999), "birth_year": 1988,
                                    "home_region": "south"})
    show(code, j)
    check(code == 200 and j.get("station") == "south", "written to south, machine %s" % j.get("machine"))
    holder = j.get("key")
    timed_tile(t0, "south", "policyholder", before)

    print("[2] policy for holder %s (owner found by asking each station)" % holder)
    before = counts(state(), "south")["policy"]
    t0 = time.time()
    code, j = post("/api/policy", {"holder_id": holder, "plan_code": "PL01", "premium": 6500000})
    show(code, j)
    check(code == 200 and j.get("station") == "south", "policy %s on south" % j.get("key"))
    policy = j.get("key")
    timed_tile(t0, "south", "policy", before)

    print("[3] cross-region claim: a north policy filed at southern office %d in %s (Q3 parameters)"
          % (p["office_id"], p["month"]))
    code, s = http("GET", ENTRY + "/api/sample?station=north&table=policy")
    npol, line = s["key"], s["plan_line"]
    st = state()
    nb, sb = counts(st, "north")["claim"], counts(st, "south")["claim"]
    t0 = time.time()
    data = {"policy_id": npol, "office_id": p["office_id"], "claim_date": "%s-%02d" % (p["month"], r.randint(1, 28)),
            "claim_type": line, "status": "approved"}
    data.update(claim_fields(line, r))
    code, j = post("/api/claim", data)
    show(code, j)
    claim = j.get("key")
    check(code == 200 and j.get("station") == "north" and j.get("cross_region") is True,
          "claim %s stored on north with its policy %s, flagged cross-region" % (claim, npol))
    timed_tile(t0, "north", "claim", nb)
    time.sleep(1.0)
    check(counts(state(), "south")["claim"] == sb, "south claim count unchanged (%d)" % sb)

    print("[4] 100 random claims")
    st = state()
    cb = {s: counts(st, s)["claim"] for s in config.STATIONS}
    t0 = time.time()
    code, j = post("/api/random", {"n": 100})
    t1 = time.time()
    show(code, j)
    check(code == 200 and j.get("written") == 100, "100 written (%.2f s): %s" % (t1 - t0, json.dumps(
        {s: v["ok"] for s, v in j.get("by_station", {}).items()})))
    want = {s: cb[s] + j["by_station"][s]["ok"] for s in config.STATIONS}
    lat, st = wait_until(lambda s: all(counts(s, x)["claim"] >= want[x] for x in config.STATIONS), t1)
    check(lat is not None and lat + PAGE_REFRESH_S <= 2.0,
          "all three claim tiles show the final counts %.3f s after the batch returned "
          "(page refresh adds <= %.1f s)" % (lat if lat is not None else -1, PAGE_REFRESH_S))
    print("RESULT d7 holder=%s policy=%s cross_claim=%s office=%s month=%s random_keys_first=%s"
          % (holder, policy, claim, p["office_id"], p["month"],
             {s: (v[0], v[-1]) for s, v in j.get("keys", {}).items()}))


# --------------------------------------------------------------------------------------- kinds
def kinds(args):
    r = random.Random()
    print("== one claim per type")
    for ctype in ("motor", "health", "property"):
        svc = r.choice(config.STATIONS)
        code, s = http("GET", ENTRY + "/api/sample?station=%s&table=policy&line=%s" % (svc, ctype))
        data = {"policy_id": s["key"], "office_id": r.randint(1, 30), "claim_type": ctype, "status": "pending"}
        data.update(claim_fields(ctype, r))
        code, j = post("/api/claim", data)
        show(code, j)
        check(code == 200, "%s claim %s on %s: rows %s" % (ctype, j.get("key"), j.get("station"), j.get("rows")))
        print("RESULT kinds %s claim=%s station=%s" % (ctype, j.get("key"), j.get("station")))


# --------------------------------------------------------------------------------------- rollback
def rollback(args):
    r = random.Random()
    print("== forced detail-row failure after the claim header insert")
    for ctype in ("motor", "health", "property"):
        svc = r.choice(config.STATIONS)
        code, s = http("GET", ENTRY + "/api/sample?station=%s&table=policy&line=%s" % (svc, ctype))
        before = settled_counts(svc)
        data = {"policy_id": s["key"], "office_id": r.randint(1, 30), "claim_type": ctype, "force_fail": 1}
        data.update(claim_fields(ctype, r))
        code, j = post("/api/claim", data)
        show(code, j)
        print("   failed at: %s" % j.get("failed_statement"))
        check(code == 422 and j.get("header_left") is False,
              "%s: claim %s refused, header left on %s: %s" % (ctype, j.get("key"), svc, j.get("header_left")))
        time.sleep(1.2)
        after = counts(state(), svc)
        check(after == before, "%s counts unchanged on the dashboard (claim %d)" % (svc, after["claim"]))
        print("RESULT rollback %s key=%s station=%s" % (ctype, j.get("key"), svc))


# --------------------------------------------------------------------------------------- D8
def make(*a):
    t = time.time()
    p = subprocess.run(["make", "--no-print-directory"] + list(a), cwd=ROOT,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, universal_newlines=True)
    print("   $ make %s  (exit %d, %.2f s)" % (" ".join(a), p.returncode, time.time() - t))
    for line in p.stdout.strip().splitlines()[-3:]:
        print("     | " + line)
    return p.returncode


def d8(args):
    s = args.station
    others = [x for x in config.DB_SERVICES if x != s]
    print("== D8: stop %s (machine %s)" % (s, CFG["services"][s]["machine"]))
    code, h = http("GET", ENTRY + "/api/sample?station=%s&table=policyholder" % s)
    code, pol = http("GET", ENTRY + "/api/sample?station=%s&table=policy" % s)
    print("   existing %s holder %s and policy %s (sampled while up)" % (s, h["key"], pol["key"]))
    st = state()
    base = {x: counts(st, x) for x in others}
    t0 = time.time()
    make("stop", "STATION=%s" % s)
    t1 = time.time()
    lat, st = wait_until(lambda x: x["tiles"][s]["state"] == "down", t0, timeout=10)
    check(lat is not None and (lat - (t1 - t0)) + PAGE_REFRESH_S <= 2.0,
          "%s tile red %.3f s after `make stop` started, %.3f s after it returned (page refresh adds <= %.1f s)"
          % (s, lat or -1, (lat or 0) - (t1 - t0), PAGE_REFRESH_S))
    print("   tile error: %s" % st["tiles"][s]["error"])
    polls = {x: st["tiles"][x]["polls"] for x in others}
    time.sleep(3)
    st = state()
    for x in others:
        t = st["tiles"][x]
        check(t["state"] == "up" and t["polls"] >= polls[x] + 4 and t["age_s"] < 1.0,
              "%s keeps updating: +%d polls in 3 s, last data %.2f s old" % (x, t["polls"] - polls[x], t["age_s"]))
    inc = [r["table"] for r in st["summary"]["rows"] if r["status"] == "incomplete" and r["total"] is None]
    check(len(inc) == len(st["summary"]["rows"]),
          "summary: all %d tables 'incomplete' (no total shown), down=%s" % (len(inc), st["summary"]["down"]))

    print("[write] holder with home_region=%s" % s)
    code, j = post("/api/holder", {"full_name": "Lê Văn Down", "birth_year": 1979, "home_region": s})
    show(code, j)
    check(code == 503, "refused with an error, not redirected")
    print("[write] policy for %s holder %s" % (s, h["key"]))
    code, j = post("/api/policy", {"holder_id": h["key"], "plan_code": "PL02", "premium": 1000000})
    show(code, j)
    check(code == 503, "refused: parent may be on the unreachable station")
    print("[write] claim for %s policy %s" % (s, pol["key"]))
    data = {"policy_id": pol["key"], "office_id": 1, "claim_type": pol["plan_line"]}
    data.update(claim_fields(pol["plan_line"], random.Random()))
    code, j = post("/api/claim", data)
    show(code, j)
    check(code == 503, "refused")
    time.sleep(1.2)
    st = state()
    for x in others:
        check(counts(st, x) == base[x], "%s counts unchanged after the refused writes" % x)
    code, ms = http("GET", ENTRY + "/api/status")
    check(ms["pending"] == 0, "reference mirror queue empty (%d pending)" % ms["pending"])

    print("[random] 50 random claims while %s is down" % s)
    code, j = post("/api/random", {"n": 50})
    show(code, j)
    for e in j.get("errors", []):
        print("   error line: %s" % e)
    bs = j.get("by_station", {})
    check(bs.get(s, {}).get("ok") == 0 and all(bs[x]["failed"] == 0 for x in config.STATIONS if x != s)
          and bs.get(s, {}).get("failed", 0) > 0,
          "failures only for %s: %s" % (s, json.dumps({x: [v["ok"], v["failed"]] for x, v in bs.items()})))

    print("== start %s" % s)
    t0 = time.time()
    make("start", "STATION=%s" % s)
    t1 = time.time()
    lat, st = wait_until(lambda x: x["tiles"][s]["state"] == "up", t0, timeout=60)
    check(lat is not None, "%s tile green %.3f s after `make start` started (%.3f s after it returned)"
          % (s, lat or -1, (lat or 0) - (t1 - t0)))
    before = counts(st, s)["policyholder"]
    t0 = time.time()
    code, j = post("/api/holder", {"full_name": "Lê Văn Back", "birth_year": 1980, "home_region": s})
    show(code, j)
    check(code == 200 and j.get("station") == s, "write to %s works again (holder %s)" % (s, j.get("key")))
    timed_tile(t0, s, "policyholder", before)
    ev = [e for e in state()["events"] if e["station"] == s and e["kind"] in ("lost", "restored")]
    for e in ev[-2:]:
        print("   event %s %s: %s" % (e.get("at", e["time"]), e["kind"], e["text"]))   # at: date + UTC+7
    check([e["kind"] for e in ev[-2:]] == ["lost", "restored"], "event log shows lost then restored")


# --------------------------------------------------------------------------------------- reference down
def refdown(args):
    print("== the reference is down during writes")
    make("stop", "STATION=reference")
    time.sleep(1)
    keys = []
    for i in range(3):
        t = time.time()
        code, j = post("/api/holder", {"full_name": "Phạm Ref Down %d" % i, "birth_year": 1991,
                                        "home_region": config.STATIONS[i]})
        dt_ = time.time() - t
        show(code, j)
        check(code == 200 and j["mirror"]["mirrored"] is False,
              "single write %d: station committed in %.3f s, replay queued" % (i + 1, dt_))
        check(dt_ < 2.5 if i == 0 else dt_ < 0.5,
              "write %d did not stall (%.3f s; only the first write after the failure may pay one connect timeout)"
              % (i + 1, dt_))
        keys.append(j.get("key"))
    t = time.time()
    code, j = post("/api/random", {"n": 100})
    dt_ = time.time() - t
    show(code, j)
    check(code == 200 and j.get("written") == 100 and dt_ < 10,
          "100 random rows written in %.2f s with the reference down" % dt_)
    code, ms = http("GET", ENTRY + "/api/status")
    print("   mirror status: pending=%s last_error=%s" % (ms["pending"], ms["last_error"]))
    check(ms["pending"] >= 103, "%d replays queued" % ms["pending"])
    print("RESULT refdown holders=%s" % keys)
    make("start", "STATION=reference")
    t0 = time.time()
    while time.time() - t0 < 20:
        code, ms = http("GET", ENTRY + "/api/status")
        if ms["pending"] == 0:
            break
        time.sleep(0.2)
    check(ms["pending"] == 0, "queue drained %.1f s after the reference came back" % (time.time() - t0))
    for e in ms["log"][-3:]:
        print("   mirror log %s %s" % (e.get("at", e["time"]), e["text"]))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["d7", "kinds", "rollback", "d8", "refdown"])
    ap.add_argument("--station", default="south")
    args = ap.parse_args()
    {"d7": d7, "kinds": kinds, "rollback": rollback, "d8": d8, "refdown": refdown}[args.what](args)
    print("demo %s: %s" % (args.what, "OK" if not FAILURES else "%d FAILED" % len(FAILURES)))
    sys.exit(1 if FAILURES else 0)


if __name__ == "__main__":
    main()
