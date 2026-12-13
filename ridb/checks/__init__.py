"""Check groups for `make check` (plan section 4).

Adding a group (e.g. T3's "Queries"): create a module ridb/checks/<name>.py with

    from ridb.checks import group

    @group("Queries", order=200)
    def queries(ctx):
        ref = ctx.conn("reference")          # psycopg connections, autocommit, LAN address
        cen = ctx.conn("central")
        ctx.check("Q1 on north = reference", got == want, "3 rows")   # PASS/FAIL line
        ctx.fail("something", "why")                                   # or explicit
        ctx.ok("something else", "detail")

Every module in this package is imported by ridb/check.py; groups run in `order`.
Context fields: cfg (resolved deploy.toml), size, summary (summary.json dict), stamp (load
stamp of the reference), gen_max {holder_id, policy_id, claim_id}, stations, data_dir.
An exception inside a group is reported as a FAIL of that group and the run continues.
`make check GROUP="Queries"` runs one group (after the Reachability group, which always runs).
"""
REGISTRY = []


def group(name, order):
    def deco(fn):
        REGISTRY.append((order, name, fn))
        return fn
    return deco


class Context(object):
    def __init__(self, cfg):
        self.cfg = cfg
        self.conns = {}
        self.results = []          # (group, ok, name, detail)
        self.current = None
        self.size = None
        self.summary = None
        self.stamp = None
        self.gen_max = None
        self.stations = None
        self.data_dir = None

    def conn(self, svc):
        return self.conns[svc]

    def check(self, name, ok, detail=""):
        ok = bool(ok)
        self.results.append((self.current, ok, name, detail))
        print("  %s  %s%s" % ("PASS" if ok else "FAIL", name, ("  [%s]" % detail) if detail else ""),
              flush=True)
        return ok

    def ok(self, name, detail=""):
        return self.check(name, True, detail)

    def fail(self, name, detail=""):
        return self.check(name, False, detail)

    def scalar(self, svc, query, params=None):
        return self.conns[svc].execute(query, params).fetchone()[0]
