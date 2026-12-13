"""SELECT 1 to every station on its LAN address, from wherever this runs (tools container)."""
import sys
import time

import psycopg

from ridb import config


def main():
    try:
        cfg = config.load()
        pw = config.password()
    except config.ConfigError as e:
        print("config error: %s" % e)
        return 2
    rc = 0
    for svc in config.DB_SERVICES:
        s = cfg["services"][svc]
        t0 = time.time()
        try:
            with psycopg.connect(host=s["host"], port=s["port"], dbname="insurance", user="postgres",
                                 password=pw, connect_timeout=3) as conn:
                val = conn.execute("SELECT 1").fetchone()[0]
            res = "OK(%d) %.0fms" % (val, (time.time() - t0) * 1000)
        except Exception as e:      # report every station, do not stop at the first failure
            res = "FAIL: %s" % str(e).strip().splitlines()[0]
            rc = 1
        print("%s %s" % (svc, res))
    return rc


if __name__ == "__main__":
    sys.exit(main())
