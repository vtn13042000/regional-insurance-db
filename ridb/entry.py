"""Entry application core (plan 5.1): routing, one-transaction writes, reference mirror.

Used by ridb/entry_app.py (HTTP) inside the tools image on central's machine.

Rules (plan 5.1, brief "Giao diện nhập liệu"):
- A holder goes to the station of its home_region. A policy or claim goes to the station that
  holds its parent, found by asking every station directly. Parent not found and a station
  unreachable -> refused (the parent may be there).
- Keys come from nextval('<table>_<key>_seq') on the owner station (plan 1.2).
- A claim, its detail jsonb, its subtype row and its child rows are written in ONE transaction
  on the owner station. Nothing is ever redirected to another station.
- After the station commit, the same INSERTs are replayed into the reference (plan 4) so that
  `make check` stays exact. If the reference is down, the replay is queued in
  .deploy/entry-mirror-queue.json and retried in order until it succeeds.
- A connection lost during COMMIT gives an unknown outcome: the key is looked up again after
  reconnecting, never retried blindly.
"""
import datetime as dt
import json
import os
import random
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

import psycopg

from ridb import clock, config

STATIONS = config.STATIONS
TYPES = ["motor", "health", "property"]
STATUSES = ["pending", "approved", "rejected"]
DAMAGE = ["light", "medium", "heavy"]
SEQ = {"policyholder": "policyholder_holder_id_seq", "policy": "policy_policy_id_seq",
       "claim": "claim_claim_id_seq"}
KEYCOL = {"policyholder": "holder_id", "policy": "policy_id", "claim": "claim_id"}
QUEUE_FILE = os.path.join(config.ROOT, ".deploy", "entry-mirror-queue.json")
# load stamp written by `make load` (ridb/load.py): a queued replay is only valid for the same load
STAMP_SQL = ("SELECT shobj_description(oid, 'pg_database') FROM pg_database "
             "WHERE datname = current_database()")


def load_id(conn):
    txt = conn.execute(STAMP_SQL).fetchone()[0]
    try:
        return json.loads(txt).get("load_id") if txt else None
    except ValueError:
        return None

# random rows follow the generator's distributions (datagen/de05_insurance/generate.py)
REGION_WEIGHTS = [0.40, 0.17, 0.43]
CROSS = 0.07
PARTS = ["bumper", "headlight", "door", "mirror", "windshield", "hood", "fender", "tail_light"]
ITEMS = [("BED", 500000, 3000000), ("DRUG", 200000, 20000000), ("SURG", 5000000, 80000000),
         ("LAB", 300000, 5000000), ("IMG", 500000, 8000000)]
HOSP = ["BV Đa khoa Tây Ninh", "BV Chợ Rẫy", "BV Bạch Mai", "BV Đà Nẵng", "BV Từ Dũ", "BV Hoàn Mỹ"]
GARAGES = ["Hoà Thành", "Thành Công", "Phú Mỹ", "An Phát", "Đông Á"]
CAUSES = ["flood", "fire", "storm", "theft"]


class EntryError(Exception):
    """A refused or failed write. http = status code for the API."""

    def __init__(self, message, http=400, **info):
        Exception.__init__(self, message)
        self.message = message
        self.http = http
        self.info = info


class StationDown(Exception):
    def __init__(self, svc, cause):
        Exception.__init__(self, "%s unreachable: %s" % (svc, cause))
        self.svc = svc
        self.cause = cause


def where(cfg, svc):
    s = cfg["services"][svc]
    return {"station": svc, "machine": s["machine"], "address": "%s:%d" % (s["host"], s["port"])}


def where_text(cfg, svc):
    w = where(cfg, svc)
    return "%s (machine %s, %s)" % (svc, w["machine"], w["address"])


def short_error(e):
    diag = getattr(e, "diag", None)
    msg = (diag.message_primary if diag is not None and diag.message_primary else str(e)).strip()
    return msg.splitlines()[0] if msg else e.__class__.__name__


def connect(cfg, svc, app="ridb-entry"):
    s = cfg["services"][svc]
    # Direct connection to the station's LAN address and published port. tcp_user_timeout and
    # keepalives bound the time to notice a dead peer on an open connection (T1 finding).
    return psycopg.connect(host=s["host"], port=s["port"], dbname=cfg["db"]["name"],
                           user=cfg["db"]["user"], password=config.password(),
                           connect_timeout=2, autocommit=False, application_name=app,
                           tcp_user_timeout=3000, keepalives=1, keepalives_idle=2,
                           keepalives_interval=1, keepalives_count=2,
                           options="-c statement_timeout=10000 -c lock_timeout=5000 "
                                   "-c idle_in_transaction_session_timeout=30000")


class Session:
    """Connections to the stations for one request or one batch. A station that failed once
    is not retried within the same session (so a dead host costs one timeout, not N)."""

    def __init__(self, cfg):
        self.cfg = cfg
        self.conns = {}
        self.down = {}
        self.lock = threading.Lock()

    def get(self, svc):
        with self.lock:
            if svc in self.down:
                raise StationDown(svc, self.down[svc])
            c = self.conns.get(svc)
        if c is not None and not c.closed and not c.broken:
            return c
        try:
            c = connect(self.cfg, svc)
        except psycopg.Error as e:
            self.mark_down(svc, e)
            raise StationDown(svc, self.down[svc])
        with self.lock:
            self.conns[svc] = c
        return c

    def mark_down(self, svc, e):
        with self.lock:
            self.down[svc] = short_error(e) if isinstance(e, Exception) else str(e)
            c = self.conns.pop(svc, None)
        if c is not None:
            try:
                c.close()
            except Exception:
                pass

    def close(self):
        for c in list(self.conns.values()):
            try:
                c.close()
            except Exception:
                pass
        self.conns = {}


# ------------------------------------------------------------------------- reference mirror
class Mirror:
    """Replays committed station writes into the reference, in commit order.

    queue  : items {label, ops, load_id} not yet applied to the reference (persisted to QUEUE_FILE)
    verify : writes whose COMMIT outcome is unknown; resolved by looking the key up on the
             station later, then queued (committed) or dropped (not committed)
    Replay uses INSERT ... ON CONFLICT DO NOTHING, so applying an item twice is harmless.

    Two locks, so a dead reference never stalls a write:
    - qlock guards the in-memory lists and the file; it is never held across network I/O.
    - drain_lock makes one drainer at a time (keeps commit order). A write drains inline only
      if no one else is draining and the last replay did not fail within BACKOFF_S; otherwise
      it just appends and returns "queued", and the background thread (tick, every second)
      retries. With the reference down, only the first write after the failure can pay a
      failing connect (at most the 2 s connect timeout); later writes return at once.
    """
    BACKOFF_S = 5.0

    def __init__(self, cfg, path=QUEUE_FILE):
        self.cfg = cfg
        self.path = path
        self.qlock = threading.Lock()
        self.drain_lock = threading.Lock()
        self.conn = None
        self.queue = []
        self.verify = []
        self.last_error = None
        self.last_fail = 0.0
        self.applied = 0
        self.log = []          # recent mirror events, newest last
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    saved = json.load(f)
                self.queue = saved.get("queue", [])
                self.verify = saved.get("verify", [])
                if self.queue or self.verify:
                    # so the first successful replay logs "resumed"
                    self.last_error = "queued before the entry restart"
                    self._note("loaded %d queued and %d unverified writes from %s"
                               % (len(self.queue), len(self.verify), os.path.relpath(path, config.ROOT)))
            except (OSError, ValueError) as e:
                self._note("could not read %s: %s" % (path, e))

    def _note(self, text):
        # `time` as before (container zone, UTC); `at` is the date and time in UTC+7
        self.log.append({"time": time.strftime("%H:%M:%S"), "at": clock.stamp(), "text": text})
        del self.log[:-30]

    def _persist(self):
        """Caller holds qlock."""
        tmp = self.path + ".tmp"
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"queue": self.queue, "verify": self.verify}, f, ensure_ascii=False)
        os.replace(tmp, self.path)

    def _ref(self):
        if self.conn is None or self.conn.closed or self.conn.broken:
            self.conn = connect(self.cfg, "reference", app="ridb-entry-mirror")
        return self.conn

    def _drop_conn(self):
        if self.conn is not None:
            try:
                self.conn.close()
            except Exception:
                pass
        self.conn = None

    def _queued(self, why):
        with self.qlock:
            return {"mirrored": False, "pending": len(self.queue), "error": why}

    def submit(self, label, ops, lid=None):
        with self.qlock:
            self.queue.append({"label": label, "ops": ops, "load_id": lid})
            self._persist()
        if time.time() - self.last_fail < self.BACKOFF_S:
            return self._queued("reference unreachable (%s); queued, retried in the background"
                                % self.last_error)
        if not self.drain_lock.acquire(blocking=False):
            return self._queued("reference replay busy in the background; queued")
        try:
            return self._drain()
        finally:
            self.drain_lock.release()

    def submit_unknown(self, label, ops, svc, table, key, lid=None):
        with self.qlock:
            self.verify.append({"label": label, "ops": ops, "station": svc, "table": table, "key": key,
                                "load_id": lid})
            self._persist()
            self._note("%s: commit outcome unknown, will check the key on %s" % (label, svc))

    def _drain(self):
        """Apply queued items in order; stop at the first failure. Caller holds drain_lock
        (only appends happen meanwhile, so the head item cannot change under us)."""
        while True:
            with self.qlock:
                if not self.queue:
                    return {"mirrored": True, "pending": 0}
                item = self.queue[0]
            try:
                conn = self._ref()
                ref_lid = load_id(conn)
                drop = bool(item.get("load_id")) and ref_lid != item["load_id"]
                if not drop:
                    for sql, params in item["ops"]:
                        conn.execute(sql + " ON CONFLICT DO NOTHING", params)
                    conn.commit()
                else:
                    conn.rollback()
            except psycopg.Error as e:
                err = short_error(e)
                try:
                    if self.conn is not None and not self.conn.broken:
                        self.conn.rollback()
                except Exception:
                    pass
                if self.conn is None or self.conn.broken or isinstance(e, psycopg.OperationalError):
                    self._drop_conn()
                with self.qlock:
                    if err != self.last_error or time.time() - self.last_fail > 30:
                        self._note("reference replay of %s failed (%d queued): %s"
                                   % (item["label"], len(self.queue), err))
                    self.last_error = err
                    self.last_fail = time.time()
                    return {"mirrored": False, "pending": len(self.queue), "error": err}
            with self.qlock:
                self.queue.pop(0)
                self._persist()
                if drop:
                    # the system was reloaded since this write: the station row is gone too
                    self._note("%s dropped: written under load %s, reference now holds load %s"
                               % (item["label"], item["load_id"], ref_lid))
                    continue
                self.applied += 1
                if self.last_error:
                    self._note("reference replay resumed: %s applied, %d still queued"
                               % (item["label"], len(self.queue)))
                    self.last_error = None
                    self.last_fail = 0.0

    def _resolve_unknown(self):
        with self.qlock:
            items = list(self.verify)
        done = []
        for item in items:
            try:
                found = key_exists(self.cfg, item["station"], item["table"], item["key"])
            except psycopg.Error:
                continue
            done.append(item)
            with self.qlock:
                if found:
                    self.queue.append({"label": item["label"], "ops": item["ops"], "load_id": item.get("load_id")})
                    self._note("%s: found on %s after reconnect -> committed, queued for the reference"
                               % (item["label"], item["station"]))
                else:
                    self._note("%s: not on %s after reconnect -> not committed, dropped"
                               % (item["label"], item["station"]))
        if done:
            with self.qlock:
                self.verify = [i for i in self.verify if i not in done]
                self._persist()

    def tick(self):
        """Background retry (entry_app runs it every second). Never holds qlock across I/O."""
        with self.drain_lock:
            if self.verify:
                self._resolve_unknown()
            if self.queue:
                self._drain()

    def status(self):
        with self.qlock:
            return {"pending": len(self.queue), "unverified": len(self.verify),
                    "applied_since_start": self.applied, "last_error": self.last_error,
                    "pending_labels": [i["label"] for i in self.queue[:20]],
                    "log": list(self.log)}


def key_exists(cfg, svc, table, key):
    conn = connect(cfg, svc, app="ridb-entry-verify")
    try:
        return conn.execute("SELECT 1 FROM %s WHERE %s = %%s" % (table, KEYCOL[table]), (key,)).fetchone() is not None
    finally:
        conn.close()


# ------------------------------------------------------------------------- validation
def _get(data, name, required=True):
    v = data.get(name)
    if isinstance(v, str):
        v = v.strip()
    if v is None or v == "" or v == []:
        if required:
            raise EntryError("missing field '%s'" % name)
        return None
    return v


def v_int(data, name, lo, hi, required=True):
    v = _get(data, name, required)
    if v is None:
        return None
    try:
        if isinstance(v, bool) or (isinstance(v, float) and not v.is_integer()):
            raise ValueError
        n = int(v)
    except (TypeError, ValueError):
        raise EntryError("'%s' must be an integer, got %r" % (name, v))
    if not lo <= n <= hi:
        raise EntryError("'%s' must be between %d and %d, got %d" % (name, lo, hi, n))
    return n


def v_num(data, name, required=True, maxint=10 ** 13):
    """Non-negative number with at most 2 decimals. Returns (canonical text, json number)."""
    v = _get(data, name, required)
    if v is None:
        return None
    text = str(v).strip()
    if not re.match(r"^\d{1,14}(\.\d{1,2})?$", text):
        raise EntryError("'%s' must be a non-negative number with at most 2 decimals, got %r" % (name, v))
    d = Decimal(text)
    if d >= maxint:
        raise EntryError("'%s' is too large: %s" % (name, text))
    if d == d.to_integral_value():
        return str(int(d)), int(d)
    canon = format(d.normalize(), "f")
    return canon, float(canon)


def v_text(data, name, required=True, maxlen=200):
    v = _get(data, name, required)
    if v is None:
        return None
    if not isinstance(v, str):
        raise EntryError("'%s' must be text" % name)
    if len(v) > maxlen:
        raise EntryError("'%s' is longer than %d characters" % (name, maxlen))
    return v


def v_choice(data, name, choices, required=True):
    v = v_text(data, name, required)
    if v is not None and v not in choices:
        raise EntryError("'%s' must be one of %s, got %r" % (name, ", ".join(choices), v))
    return v


def v_date(data, name, required=True, default=None):
    v = _get(data, name, required and default is None)
    if v is None:
        return default
    try:
        return dt.date.fromisoformat(str(v)).isoformat()
    except ValueError:
        raise EntryError("'%s' must be a date YYYY-MM-DD, got %r" % (name, v))


def v_list(data, name):
    v = data.get(name)
    if v is None or v == "":
        return []
    if isinstance(v, str):
        v = [x for x in re.split(r"[,\n]", v)]
    if not isinstance(v, list):
        raise EntryError("'%s' must be a list" % name)
    return v


def claim_detail(data, ctype):
    """Validated detail -> (detail dict, list of (table, sql, params builder)).
    Mirrors the claim_detail_ck CHECK plus the detail tables' primary keys."""
    if ctype == "motor":
        plate = v_text(data, "plate", maxlen=20)
        level = v_choice(data, "damage_level", DAMAGE)
        garage = v_text(data, "garage")
        parts = [str(p).strip() for p in v_list(data, "parts") if str(p).strip()]
        if len(set(parts)) != len(parts):
            raise EntryError("parts must not repeat (claim_motor_part key is claim_id, part)")
        detail = {"plate": plate, "damage_level": level, "parts": parts, "garage": garage}
        return detail, (plate, level, garage, parts)
    if ctype == "health":
        hospital = v_text(data, "hospital")
        days = v_int(data, "days_inpatient", 0, 32767)
        items = []
        for raw in v_list(data, "items"):
            if isinstance(raw, str):        # "CODE:COST" from the form
                if not raw.strip():
                    continue
                if ":" not in raw:
                    raise EntryError("item %r must be CODE:COST" % raw.strip())
                code, cost = raw.split(":", 1)
                raw = {"code": code, "cost": cost}
            if not isinstance(raw, dict):
                raise EntryError("each item must be {code, cost}")
            code = v_text(raw, "code", maxlen=20)
            cost = v_num(raw, "cost")
            items.append((code, cost))
        # A repeated item code is NOT refused here. It reaches the station, where the primary key
        # of claim_health_item (claim_id, code) refuses the second row AFTER the claim header (with
        # its jsonb), the claim_health row and the earlier items were inserted: the whole
        # transaction is rolled back. That is the atomicity proof with real input. (Repeated
        # motor parts are still refused up front, as before.)
        detail = {"hospital": hospital, "days_inpatient": days,
                  "items": [{"code": c, "cost": n[1]} for c, n in items]}
        return detail, (hospital, days, items)
    area = v_num(data, "damaged_area_m2")
    cause = v_text(data, "cause")
    photos = v_int(data, "photos_count", 0, 32767)
    detail = {"damaged_area_m2": area[1], "cause": cause, "photos_count": photos}
    return detail, (area, cause, photos)


# ------------------------------------------------------------------------- routing and writes
def find_owner(sess, sql, key):
    """Ask every station directly. Returns (station, row) or raises EntryError."""
    def probe(svc):
        try:
            conn = sess.get(svc)
            row = conn.execute(sql, (key,)).fetchone()
            conn.rollback()
            return svc, row, None
        except StationDown as e:
            return svc, None, e.cause
        except psycopg.Error as e:
            sess.mark_down(svc, e)
            return svc, None, short_error(e)

    with ThreadPoolExecutor(len(STATIONS)) as ex:
        results = list(ex.map(probe, STATIONS))
    found = [(s, r) for s, r, _ in results if r is not None]
    down = [(s, err) for s, _, err in results if err is not None]
    if len(found) > 1:
        raise EntryError("key %s found on %s: fragments are not disjoint" % (key, [s for s, _ in found]), 500)
    if found:
        return found[0]
    if down:
        raise EntryError("parent %s was not found on the reachable stations, and %s %s unreachable, "
                         "so it may be there. Write refused; nothing was written anywhere."
                         % (key, " and ".join(where_text(sess.cfg, s) for s, _ in down),
                            "is" if len(down) == 1 else "are"), 503,
                         unreachable={s: e for s, e in down})
    return None, None


def execute_write(sess, mirror, svc, table, build, label_fn, more=(), pre=None):
    """nextval on the owner station, INSERTs from build(key), COMMIT, then mirror.
    build(key) -> list of (sql, params). Returns the result dict.
    `more` names further tables whose keys the same transaction needs (a contract: the holder
    and its policy); build and label_fn then get build(key, *more_keys).
    `pre(conn)` runs first, inside the same transaction (the duplicate guard): it returns the
    steps it ran for the trace, or raises EntryError to refuse the write."""
    cfg = sess.cfg
    w = where(cfg, svc)
    try:
        conn = sess.get(svc)
    except StationDown as e:
        raise EntryError("%s is unreachable (%s). Nothing was written; the write is not redirected "
                         "to another station." % (where_text(cfg, svc), e.cause), 503, **w)
    key = None
    extra = []
    ops = []
    done = 0
    lid = None
    before = []
    try:
        lid = load_id(conn)
        if pre is not None:
            before = pre(conn)
        key = conn.execute("SELECT nextval(%s)", (SEQ[table],)).fetchone()[0]
        extra = [conn.execute("SELECT nextval(%s)", (SEQ[t],)).fetchone()[0] for t in more]
        ops = build(key, *extra)
        for sql, params in ops:
            conn.execute(sql, params)
            done += 1
    except EntryError:
        try:
            conn.rollback()
        except psycopg.Error as e2:
            sess.mark_down(svc, e2)
        raise
    except psycopg.Error as e:
        msg = short_error(e)
        if conn.broken:
            sess.mark_down(svc, e)
            raise EntryError("lost the connection to %s before COMMIT (%s). The transaction was not "
                             "committed; nothing was written." % (where_text(cfg, svc), msg), 503, key=key, **w)
        try:
            conn.rollback()
        except psycopg.Error:
            sess.mark_down(svc, e)
        if extra:
            w = dict(w, keys=dict([(table, key)] + list(zip(more, extra))))
        raise EntryError("%s rejected the write and the whole transaction was rolled back: %s"
                         % (where_text(cfg, svc), msg), 422, key=key, failed_statement=_stmt(ops, done),
                         steps=_steps(table, key, more, extra, ops, done, msg, "ROLLBACK", before), **w)
    label = label_fn(key, *extra)
    try:
        conn.commit()
    except psycopg.Error as e:
        sess.mark_down(svc, e)
        outcome = verify_commit(cfg, svc, table, key)
        if outcome == "not committed":
            raise EntryError("COMMIT on %s failed (%s). Checked after reconnecting: %s %s is not there, "
                             "nothing was written." % (where_text(cfg, svc), short_error(e), table, key),
                             503, key=key, outcome=outcome, **w)
        if outcome == "unknown":
            mirror.submit_unknown(label, ops, svc, table, key, lid)
            raise EntryError("connection to %s lost during COMMIT (%s) and the station cannot be reached "
                             "again: outcome UNKNOWN for %s %s. Not retried; the key will be checked "
                             "when the station is back." % (where_text(cfg, svc), short_error(e), table, key),
                             503, key=key, outcome=outcome, **w)
        # committed after all
    m = mirror.submit(label, ops, lid)
    res = dict(w)
    res.update({"ok": True, "table": table, "key": key, "label": label, "mirror": m,
                "statements": len(ops)})
    if more:
        res["keys"] = dict([(table, key)] + list(zip(more, extra)))
    res["steps"] = _steps(table, key, more, extra, ops, len(ops), pre=before)
    return res


def _literal(v):
    if v is None:
        return "NULL"
    if isinstance(v, (int, float, Decimal)) and not isinstance(v, bool):
        return str(v)
    t = str(v)
    if len(t) > 70:
        t = t[:67] + "..."
    return "'" + t.replace("'", "''") + "'"


def _show(sql, params):
    """The statement with its values written in, for the trace (display only)."""
    parts = sql.split("%s")
    if len(parts) != len(params) + 1:
        return sql
    out = parts[0]
    for p, rest in zip(params, parts[1:]):
        out += _literal(p) + rest
    return out


def _steps(table, key, more, extra, ops, done, error=None, end="COMMIT", pre=()):
    """The transaction as it ran on the station, statement by statement, for the trace:
    done = number of INSERTs that succeeded; error = the database's text for the next one."""
    steps = [{"sql": "BEGIN", "outcome": "ok"}] + list(pre)
    for t, k in [(table, key)] + list(zip(more, extra)):
        if k is not None:
            steps.append({"sql": "SELECT nextval('%s')" % SEQ[t], "outcome": "ok", "result": k,
                          "note": "%s = %d, from this station's sequence (%d mod 3 = %d)" % (KEYCOL[t], k, k, k % 3)})
    for i, (sql, params) in enumerate(ops):
        m = re.search(r"INSERT INTO (\w+)", sql)
        st = {"sql": _show(sql, params), "table": m.group(1) if m else None,
              "outcome": "ok" if i < done else ("failed" if i == done and error else "not run")}
        if st["outcome"] == "failed":
            st["error"] = error
        steps.append(st)
    if end == "ROLLBACK":
        steps.append({"sql": "ROLLBACK", "outcome": "ok",
                      "note": "every INSERT above is undone; nothing of this record is left on the station"
                              + (" (the key %d is not reused: a sequence does not roll back)" % key if key else "")})
    elif end:
        steps.append({"sql": end, "outcome": "ok"})
    return steps


def _stmt(ops, done):
    """'INSERT INTO <table>, statement i of n' for the statement that failed."""
    if done >= len(ops):
        return None
    m = re.search(r"INSERT INTO (\w+)", ops[done][0])
    return "INSERT INTO %s (statement %d of %d; the %d before it were rolled back too)" % (
        m.group(1) if m else "?", done + 1, len(ops), done)


def verify_commit(cfg, svc, table, key, tries=3):
    for i in range(tries):
        try:
            return "committed" if key_exists(cfg, svc, table, key) else "not committed"
        except psycopg.Error:
            time.sleep(1)
    return "unknown"


INS_HOLDER = ("INSERT INTO policyholder (holder_id, full_name, birth_year, home_region) "
              "VALUES (%s, %s, %s::smallint, %s)")
INS_POLICY = ("INSERT INTO policy (policy_id, holder_id, plan_code, start_date, end_date, premium) "
              "VALUES (%s, %s, %s, %s::date, %s::date, %s::numeric)")
INS_CLAIM = ("INSERT INTO claim (claim_id, policy_id, office_id, claim_date, claim_type, amount, status, detail) "
             "VALUES (%s, %s, %s, %s::date, %s, %s::numeric, %s, %s::jsonb)")
INS_MOTOR = "INSERT INTO claim_motor (claim_id, plate, damage_level, garage) VALUES (%s, %s, %s, %s)"
INS_PART = "INSERT INTO claim_motor_part (claim_id, part) VALUES (%s, %s)"
INS_HEALTH = "INSERT INTO claim_health (claim_id, hospital, days_inpatient) VALUES (%s, %s, %s::smallint)"
INS_ITEM = "INSERT INTO claim_health_item (claim_id, code, cost) VALUES (%s, %s, %s::numeric)"
INS_PROPERTY = ("INSERT INTO claim_property (claim_id, damaged_area_m2, cause, photos_count) "
                "VALUES (%s, %s::numeric, %s, %s::smallint)")


def add_holder(sess, mirror, data):
    name = v_text(data, "full_name")
    year = v_int(data, "birth_year", 1900, clock.today().year)
    region = v_choice(data, "home_region", STATIONS)
    res = execute_write(sess, mirror, region, "policyholder",
                        lambda k: [(INS_HOLDER, [k, name, year, region])],
                        lambda k: "holder %d" % k)
    res["message"] = "Holder %d (%s, %s) written to %s." % (res["key"], name, region, where_text(sess.cfg, region))
    return res


def policy_fields(data):
    """plan, start, end, premium of a policy, validated (shared by add_policy and add_contract)."""
    plan = v_text(data, "plan_code", maxlen=20)
    start = v_date(data, "start_date", default=clock.today().isoformat())
    d0 = dt.date.fromisoformat(start)
    try:
        default_end = d0.replace(year=d0.year + 1)
    except ValueError:                      # 29 Feb, as the generator does
        default_end = d0.replace(year=d0.year + 1, day=28)
    end = v_date(data, "end_date", default=default_end.isoformat())
    if end < start:
        raise EntryError("end_date is before start_date")
    premium = v_num(data, "premium")[0]
    return plan, start, end, premium


def add_policy(sess, mirror, data, guarded=False, allowed=False):
    """guarded: refuse a second policy of the same holder with the same plan and start date
    (used by add_contract; POST /api/policy itself is not guarded, as before)."""
    holder = v_int(data, "holder_id", 1, 2 ** 31 - 1)
    plan, start, end, premium = policy_fields(data)
    svc, row = find_owner(sess, "SELECT home_region FROM policyholder WHERE holder_id = %s", holder)
    if svc is None:
        raise EntryError("holder %d does not exist on any station" % holder, 404)
    pre = None
    if guarded or allowed:
        pre = guard(sess.cfg, svc, (LOCK_CONTRACT, "%s::int", [holder]), (DUP_POLICY_SQL, [holder, plan, start]),
                    lambda r: ("The same contract already exists: policy %d of customer %d (plan %s from %s) on %s."
                               % (r[0], holder, plan, start, where_text(sess.cfg, svc)),
                               {"table": "policy", "key": r[0], "holder_id": holder}),
                    allowed)
    res = execute_write(sess, mirror, svc, "policy",
                        lambda k: [(INS_POLICY, [k, holder, plan, start, end, premium])],
                        lambda k: "policy %d" % k, pre=pre)
    res["holder_id"] = holder
    res["message"] = ("Policy %d for holder %d (%s) written to %s, the station that holds the holder."
                      % (res["key"], holder, row[0], where_text(sess.cfg, svc)))
    return res


# ---- the same record submitted again (no schema change: a check inside the station's transaction)
# An advisory lock makes two simultaneous identical submits wait for each other, so the second
# one sees the first one's row. The lock is released by COMMIT or ROLLBACK.
LOCK_CLAIM, LOCK_CONTRACT = 7005, 7013
# The claim check reads the claims with the same policy, date, type and amount and compares their
# detail in canon(): equal as documents, whatever the order of the parts or of the items.
DUP_CLAIM_SQL = ("SELECT claim_id, detail FROM claim WHERE policy_id = %s AND claim_date = %s::date "
                 "AND claim_type = %s AND amount = %s::numeric ORDER BY claim_id")


def canon(v):
    """A detail document in a form that is equal for equal content: keys sorted, numbers as
    decimals (18000000 = 18000000.0), and lists as sorted lists (parts and items are sets: the
    detail tables' keys are (claim_id, part) and (claim_id, code))."""
    if isinstance(v, dict):
        return "{" + ",".join("%s:%s" % (json.dumps(k), canon(v[k])) for k in sorted(v)) + "}"
    if isinstance(v, list):
        return "[" + ",".join(sorted(canon(x) for x in v)) + "]"
    if isinstance(v, bool) or v is None:
        return json.dumps(v)
    if isinstance(v, (int, float, Decimal)):
        d = Decimal(str(v))
        return format(d.quantize(Decimal(1)) if d == d.to_integral_value() else d.normalize(), "f")
    return json.dumps(v, ensure_ascii=False)
DUP_CONTRACT_SQL = ("SELECT p.policy_id, h.holder_id FROM policyholder h JOIN policy p USING (holder_id) "
                    "WHERE h.full_name = %s AND h.birth_year = %s::smallint AND h.home_region = %s "
                    "AND p.plan_code = %s AND p.start_date = %s::date ORDER BY p.policy_id LIMIT 1")
DUP_POLICY_SQL = ("SELECT policy_id, holder_id FROM policy WHERE holder_id = %s AND plan_code = %s "
                  "AND start_date = %s::date ORDER BY policy_id LIMIT 1")


def allow_duplicate(data):
    return str(data.get("allow_duplicate", "")).lower() in ("1", "true", "on", "yes")


def guard(cfg, svc, lock, check, describe, allow, match=None, how=""):
    """pre(conn) for execute_write: take the lock, run the check; a row found -> HTTP 409.
    lock = (class, key expression sql, params); check = (sql, params);
    describe(row) -> (message, duplicate_of dict). match(row), if given, decides which of the
    rows the check returns is the same record (how: a few words about it for the trace)."""
    def pre(conn):
        if allow:
            return [{"sql": "-- duplicate check skipped: allow_duplicate = 1 (a deliberate repeat)", "outcome": "ok"}]
        lock_sql = "SELECT pg_advisory_xact_lock(%d, %s)" % (lock[0], lock[1])
        conn.execute(lock_sql, lock[2])
        rows = conn.execute(check[0], check[1]).fetchall()
        same = [r for r in rows if match is None or match(r)]
        steps = [{"sql": _show(lock_sql, lock[2]), "outcome": "ok",
                  "note": "one submit of this record at a time"},
                 {"sql": _show(check[0], check[1]), "outcome": "ok",
                  "result": "%d row%s%s: no identical record" % (len(rows), "" if len(rows) == 1 else "s", how)}]
        if not same:
            return steps
        row = same[0]
        message, dup = describe(row)
        steps[1].update(outcome="failed", result="%d row%s%s: identical" % (len(rows), "" if len(rows) == 1 else "s", how),
                        error=message, by="entry service")
        raise EntryError(message + " Nothing was written. If the repeat is intended, send it again with "
                         "allow_duplicate = 1.", 409, duplicate_of=dup,
                         steps=[{"sql": "BEGIN", "outcome": "ok"}] + steps +
                               [{"sql": "ROLLBACK", "outcome": "ok", "note": "no INSERT was run"}],
                         **where(cfg, svc))
    return pre


def key_row(table, key):
    """One written row for the trace: its table, key, and whose sequence made the key
    (key mod 3: north 0, central 1, south 2; generator keys below the sequence start aside)."""
    return {"table": table, "key_column": KEYCOL[table], "key": key, "mod3": key % 3,
            "sequence_of": STATIONS[key % 3]}


def add_contract(sess, mirror, data):
    """One business record: the customer and the contract.

    New customer (no holder_id): the station is decided by home_region, and the policyholder
    row and the policy row are written in ONE local transaction on that station. Both rows
    live there (policy follows its holder: derived fragmentation), so no distributed
    transaction is needed. Both keys come from that station's sequences. A failing policy
    (for example an unknown plan) rolls the holder back too.
    Existing customer (holder_id given): the contract is one policy row on the holder's station.
    """
    allow = allow_duplicate(data)
    if data.get("holder_id") not in (None, ""):
        both = [k for k in ("full_name", "birth_year", "home_region") if data.get(k) not in (None, "")]
        if both:
            raise EntryError("Give either holder_id (a contract for an existing customer) or the customer "
                             "fields full_name, birth_year, home_region (a new customer), not both: got "
                             "holder_id and %s. Nothing was written." % ", ".join(both))
        try:
            res = add_policy(sess, mirror, data, guarded=not allow, allowed=allow)
        except EntryError as e:
            # the trace needs the routing decision for a refused or rolled-back write too
            e.info["customer"] = "existing"
            if e.info.get("station"):
                e.info["routing"] = {"by": "holder_id", "value": data.get("holder_id"),
                                     "rule": "holder %s is stored on %s (asked each station) -> station %s"
                                             % (data.get("holder_id"), e.info["station"], e.info["station"])}
            raise
        res.update({"customer": "existing", "policy_id": res["key"],
                    "routing": {"by": "holder_id", "value": res["holder_id"],
                                "rule": "holder %d is stored on %s (asked each station) -> station %s"
                                        % (res["holder_id"], res["station"], res["station"])},
                    "rows": [key_row("policy", res["key"])],
                    "transaction": "one local transaction on %s: 1 row" % res["station"]})
        return res
    name = v_text(data, "full_name")
    year = v_int(data, "birth_year", 1900, clock.today().year)
    region = v_choice(data, "home_region", STATIONS)
    plan, start, end, premium = policy_fields(data)
    routing = {"by": "home_region", "value": region,
               "rule": "home_region = %s -> station %s" % (region, region)}
    pre = guard(sess.cfg, region,
                (LOCK_CONTRACT, "hashtext(%s)", ["%s|%d|%s" % (name, year, region)]),
                (DUP_CONTRACT_SQL, [name, year, region, plan, start]),
                lambda row: ("The same contract already exists: policy %d of customer %d (%s, born %d, %s; "
                             "plan %s from %s) on %s."
                             % (row[0], row[1], name, year, region, plan, start, where_text(sess.cfg, region)),
                             {"table": "policy", "key": row[0], "holder_id": row[1]}),
                allow)
    try:
        res = execute_write(sess, mirror, region, "policyholder",
                            lambda h, p: [(INS_HOLDER, [h, name, year, region]),
                                          (INS_POLICY, [p, h, plan, start, end, premium])],
                            lambda h, p: "contract: holder %d + policy %d" % (h, p),
                            more=("policy",), pre=pre)
    except EntryError as e:
        e.info["routing"] = routing
        if e.http == 422 and e.info.get("key") is not None:
            # proof of all-or-nothing: look the holder key up on the station after the rollback
            e.info["holder_left"] = header_left(sess, region, e.info["key"], table="policyholder")
        raise
    h, p = res["keys"]["policyholder"], res["keys"]["policy"]
    res.update({"customer": "new", "holder_id": h, "policy_id": p, "routing": routing,
                "rows": [key_row("policyholder", h), key_row("policy", p)],
                "transaction": "one local transaction on %s: 2 rows, no distributed transaction" % region})
    res["message"] = ("Contract written to %s: customer %d (%s, born %d, %s) and policy %d (%s, %s to %s, "
                      "premium %s) in one local transaction."
                      % (where_text(sess.cfg, region), h, name, year, region, p, plan, start, end, premium))
    return res


CLAIM_PARENT = ("SELECT h.home_region, pl.line FROM policy p JOIN policyholder h USING (holder_id) "
                "JOIN plan pl USING (plan_code) WHERE p.policy_id = %s")


def claim_ops(key, f, force_fail=False):
    """All INSERTs of one claim; detail jsonb and relational rows from the same values."""
    ops = [(INS_CLAIM, [key, f["policy_id"], f["office_id"], f["claim_date"], f["claim_type"],
                        f["amount"], f["status"], json.dumps(f["detail"], ensure_ascii=False)])]
    rel = f["rel"]
    if f["claim_type"] == "motor":
        plate, level, garage, parts = rel
        ops.append((INS_MOTOR, [key, plate, level, garage]))
        ops += [(INS_PART, [key, p]) for p in parts]
    elif f["claim_type"] == "health":
        hospital, days, items = rel
        ops.append((INS_HEALTH, [key, hospital, days]))
        ops += [(INS_ITEM, [key, c, n[0]]) for c, n in items]
    else:
        area, cause, photos = rel
        ops.append((INS_PROPERTY, [key, area[0], cause, photos]))
    if force_fail:
        # test hook (gate: rollback): repeat the last detail-row INSERT -> duplicate key error
        # AFTER the claim header and subtype row were inserted in the same transaction
        ops.append(ops[-1])
    return ops


def parse_claim(data, ctype):
    f = {"policy_id": v_int(data, "policy_id", 1, 2 ** 31 - 1),
         "office_id": v_int(data, "office_id", 1, 2 ** 31 - 1),
         "claim_date": v_date(data, "claim_date", default=clock.today().isoformat()),
         "claim_type": ctype,
         "status": v_choice(data, "status", STATUSES, required=False) or "pending"}
    f["detail"], f["rel"] = claim_detail(data, f["claim_type"])
    amount = v_num(data, "amount", required=False)
    if amount is None:
        if f["claim_type"] != "health":
            raise EntryError("missing field 'amount'")
        # the generator's health amount is the sum of the item costs
        total = sum(Decimal(n[0]) for _, n in f["rel"][2])
        amount = v_num({"amount": str(total)}, "amount")
    f["amount"] = amount[0]
    return f


def add_claim(sess, mirror, data, owner=None, guarded=True):
    """claim_type is optional: it defaults to the policy's plan line, and a different one is
    refused, because a claim's type is its policy's line (the generator's rule).
    guarded: an identical claim (same policy, claim date, type, amount and detail) that is
    already on the station is refused with HTTP 409, unless allow_duplicate is sent. The check
    runs inside the claim's own transaction on the owning station. Random rows are not guarded."""
    given = v_choice(data, "claim_type", TYPES, required=False)
    f = parse_claim(data, given) if given else None       # validate everything before any lookup
    pid = f["policy_id"] if f else v_int(data, "policy_id", 1, 2 ** 31 - 1)
    force = str(data.get("force_fail", "")).lower() in ("1", "true", "on", "yes", "detail")
    if owner is None:
        svc, row = find_owner(sess, CLAIM_PARENT, pid)
        if svc is None:
            raise EntryError("policy %d does not exist on any station" % pid, 404)
    else:
        svc, row = owner
    if given and given != row[1]:
        raise EntryError("policy %d is a %s policy (its plan's line), so its claims are %s claims, "
                         "not %s. Nothing was written." % (pid, row[1], row[1], given), 400,
                         plan_line=row[1], station=svc)
    if f is None:
        f = parse_claim(data, row[1])
    info = {}

    def build(key):
        conn = sess.get(svc)
        office = conn.execute("SELECT region, name FROM office WHERE office_id = %s", (f["office_id"],)).fetchone()
        if office is None:
            raise EntryError("office %d does not exist" % f["office_id"])
        info["office_region"], info["office_name"] = office
        return claim_ops(key, f, force)

    pre = None
    if guarded:
        pre = guard(sess.cfg, svc, (LOCK_CLAIM, "%s::int", [f["policy_id"]]),
                    (DUP_CLAIM_SQL, [f["policy_id"], f["claim_date"], f["claim_type"], f["amount"]]),
                    lambda r: ("An identical claim already exists: claim %d on %s (same policy %d, claim date %s, "
                               "type %s, amount %s and detail)."
                               % (r[0], where_text(sess.cfg, svc), f["policy_id"], f["claim_date"],
                                  f["claim_type"], f["amount"]),
                               {"table": "claim", "key": r[0]}),
                    allow_duplicate(data),
                    match=lambda r, want=canon(f["detail"]): canon(r[1]) == want,
                    how=", detail compared whatever the order of its parts or items")
    try:
        res = execute_write(sess, mirror, svc, "claim", build, lambda k: "claim %d" % k, pre=pre)
    except EntryError as e:
        if force and e.http == 422:
            e.info["forced_failure"] = True
            e.info["header_left"] = header_left(sess, svc, e.info.get("key"))
        raise
    cross = info["office_region"] != row[0]
    res.update({"policy_id": f["policy_id"], "office_id": f["office_id"], "office_region": info["office_region"],
                "holder_region": row[0], "claim_type": f["claim_type"], "cross_region": cross,
                "plan_line": row[1], "detail": f["detail"]})
    rows = {"claim": 1, "claim_%s" % f["claim_type"]: 1}
    if f["claim_type"] == "motor":
        rows["claim_motor_part"] = len(f["rel"][3])
    elif f["claim_type"] == "health":
        rows["claim_health_item"] = len(f["rel"][2])
    res["rows"] = rows
    res["message"] = ("Claim %d (%s) written to %s, the station of policy %d; %s in one transaction.%s"
                      % (res["key"], f["claim_type"], where_text(sess.cfg, svc), f["policy_id"],
                         " + ".join("%d %s" % (n, t) for t, n in rows.items()),
                         " CROSS-REGION: filed at office %d (%s, region %s), holder region %s."
                         % (f["office_id"], info["office_name"], info["office_region"], row[0]) if cross else ""))
    return res


POLICY_INFO = ("SELECT h.home_region, pl.line, p.start_date, p.end_date FROM policy p "
               "JOIN policyholder h USING (holder_id) JOIN plan pl USING (plan_code) WHERE p.policy_id = %s")


def policy_info(sess, policy_id):
    """Owner station, plan line and period of a policy (the form uses it to pick the claim type
    and a claim date inside the policy's period)."""
    pid = v_int({"policy_id": policy_id}, "policy_id", 1, 2 ** 31 - 1)
    svc, row = find_owner(sess, POLICY_INFO, pid)
    if svc is None:
        raise EntryError("policy %d does not exist on any station" % pid, 404)
    res = where(sess.cfg, svc)
    res.update({"policy_id": pid, "holder_region": row[0], "plan_line": row[1],
                "start_date": row[2].isoformat() if row[2] else None,
                "end_date": row[3].isoformat() if row[3] else None, "today": clock.today().isoformat()})
    return res


def header_left(sess, svc, key, table="claim"):
    """After a failed transaction: is a row with that key on the station? (expect False)"""
    if key is None:
        return None
    try:
        return key_exists(sess.cfg, svc, table, key)
    except psycopg.Error:
        return None


# ------------------------------------------------------------------------- random rows
def random_detail(r, ctype):
    if ctype == "motor":
        return {"plate": "%s-%d.%d" % (r.choice(["29A", "43A", "51F", "70A", "60A"]), r.randint(100, 999), r.randint(10, 99)),
                "damage_level": r.choice(DAMAGE), "garage": "Gara " + r.choice(GARAGES),
                "parts": r.sample(PARTS, r.randint(1, 4))}, r.randint(2, 150) * 1000000
    if ctype == "health":
        items = [{"code": c, "cost": r.randint(lo // 100000, hi // 100000) * 100000}
                 for c, lo, hi in r.sample(ITEMS, r.randint(1, 4))]
        return {"hospital": r.choice(HOSP),
                "days_inpatient": r.choices([0, 1, 2, 3, 5, 7, 10, 14], [20, 15, 15, 15, 12, 10, 8, 5])[0],
                "items": items}, sum(i["cost"] for i in items)
    return {"damaged_area_m2": round(r.uniform(2, 120), 1), "cause": r.choice(CAUSES),
            "photos_count": r.randint(1, 30)}, r.randint(5, 500) * 1000000


def add_random(sess, mirror, n, seed=None):
    """N random claims on random existing policies; station by the generator's region weights,
    about 7% filed at an office of another region. Rows for an unreachable station fail."""
    r = random.Random(seed)
    t0 = time.time()
    out = {"requested": n, "written": 0, "failed": 0, "by_station": {}, "cross_region": 0,
           "errors": [], "keys": {}}
    first_err = {}         # station -> first error message (one line per station in the result)
    offices = None
    policies = {}
    for s in STATIONS:
        out["by_station"][s] = {"ok": 0, "failed": 0}
    for i in range(n):
        svc = r.choices(STATIONS, REGION_WEIGHTS)[0]
        st = out["by_station"][svc]
        try:
            conn = sess.get(svc)
            if offices is None:
                offices = conn.execute("SELECT office_id, region FROM office ORDER BY office_id").fetchall()
            if svc not in policies:
                policies[svc] = conn.execute(
                    "SELECT p.policy_id, pl.line FROM policy p JOIN plan pl USING (plan_code) "
                    "ORDER BY 1").fetchall()
                conn.rollback()
                if not policies[svc]:
                    raise EntryError("%s has no policies" % svc)
            pid, line = r.choice(policies[svc])
            region = svc
            if r.random() < CROSS:
                region = r.choice([x for x in STATIONS if x != svc])
            office = r.choice([o for o, reg in offices if reg == region])
            detail, amount = random_detail(r, line)
            day = dt.date(2025, 1, 1) + dt.timedelta(days=r.randrange(546))   # 2025-01-01 .. 2026-06-30
            data = dict(detail)
            data.update({"policy_id": pid, "office_id": office, "claim_date": day.isoformat(),
                         "claim_type": line, "amount": amount,
                         "status": r.choices(STATUSES, [15, 70, 15])[0]})
            res = add_claim(sess, mirror, data, owner=(svc, (svc, line)), guarded=False)
            st["ok"] += 1
            out["written"] += 1
            out["cross_region"] += 1 if res["cross_region"] else 0
            out["keys"].setdefault(svc, []).append(res["key"])
        except (StationDown, EntryError, psycopg.Error) as e:
            if isinstance(e, psycopg.Error):
                sess.mark_down(svc, e)
            msg = e.message if isinstance(e, EntryError) else (
                "%s is unreachable (%s)" % (where_text(sess.cfg, svc), e.cause) if isinstance(e, StationDown)
                else short_error(e))
            st["failed"] += 1
            out["failed"] += 1
            first_err.setdefault(svc, msg)
    out["errors"] = ["%s: %d row(s) failed, first error: %s" % (svc, out["by_station"][svc]["failed"], m)
                     for svc, m in first_err.items()]
    out["seconds"] = round(time.time() - t0, 2)
    out["mirror"] = mirror.status()
    for s in STATIONS:
        out["by_station"][s].update(where(sess.cfg, s))
    fails = ["%s %d" % (s, v["failed"]) for s, v in out["by_station"].items() if v["failed"]]
    out["message"] = ("%d of %d random claims written (%s), %d cross-region.%s"
                      % (out["written"], n, ", ".join("%s %d" % (s, v["ok"]) for s, v in out["by_station"].items()),
                         out["cross_region"], " FAILED: " + ", ".join(fails) if fails else ""))
    return out


def catalogs(sess):
    """plan and office lists for the forms, from the first reachable station (replicated)."""
    for svc in ["central"] + [s for s in STATIONS if s != "central"]:
        try:
            conn = sess.get(svc)
            plans = conn.execute("SELECT plan_code, name, line FROM plan ORDER BY 1").fetchall()
            offices = conn.execute("SELECT office_id, name, region FROM office ORDER BY 1").fetchall()
            conn.rollback()
            return {"from": svc, "plans": [list(p) for p in plans], "offices": [list(o) for o in offices]}
        except (StationDown, psycopg.Error):
            continue
    raise EntryError("no station reachable for the plan and office lists", 503)


def sample(sess, svc, table, line=None):
    """A random existing key on one station (for the demo: e.g. a north policy)."""
    if svc not in STATIONS or table not in ("policyholder", "policy", "claim"):
        raise EntryError("station must be one of %s and table policyholder|policy|claim" % ", ".join(STATIONS))
    try:
        conn = sess.get(svc)
    except StationDown as e:
        raise EntryError("%s is unreachable (%s)" % (where_text(sess.cfg, svc), e.cause), 503)
    k = KEYCOL[table]
    extra = ", (SELECT line FROM plan WHERE plan_code = t.plan_code)" if table == "policy" else ", NULL"
    cond = ""
    if line:
        if table != "policy" or line not in TYPES:
            raise EntryError("line filter needs table=policy and one of %s" % ", ".join(TYPES))
        cond = " WHERE t.plan_code IN (SELECT plan_code FROM plan WHERE line = '%s')" % line
    q = "SELECT %s%s FROM %s t %%s%s ORDER BY random() LIMIT 1" % (k, extra, table, cond)
    row = conn.execute(q % "TABLESAMPLE SYSTEM (5)").fetchone() or conn.execute(q % "").fetchone()
    conn.rollback()
    if row is None:
        raise EntryError("%s has no %s rows" % (svc, table), 404)
    res = where(sess.cfg, svc)
    res.update({"table": table, "key": row[0]})
    if table == "policy":
        res["plan_line"] = row[1]
    return res
