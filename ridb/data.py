"""make data: run the instructor's generator unchanged into data/<size>/ (tools container).

    python -m ridb.data [--size mini|lab]

The generator file is verified against its published SHA-256 before it runs, and the
summary it writes must carry the fixed seed. Output: data/<size>/<table>.csv, summary.json.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

from ridb import config, db

GENERATOR = os.path.join(config.ROOT, "datagen", "de05_insurance", "generate.py")
GENERATOR_SHA256 = "88e5aa32fba2d9a0a09d0b8f059d59ff9d8962fc56ef04e222c9675363c1fd77"
SEED = 846051
TABLES = config.LOAD_ORDER


class DataError(Exception):
    pass


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_generator():
    got = sha256(GENERATOR)
    if got != GENERATOR_SHA256:
        raise DataError("generate.py has been modified: sha256 %s, expected %s" % (got, GENERATOR_SHA256))
    return got


def load_summary(size):
    p = os.path.join(db.data_dir(size), "summary.json")
    if not os.path.exists(p):
        raise DataError("%s is missing: run `make data SIZE=%s`" % (p, size))
    with open(p, encoding="utf-8") as f:
        s = json.load(f)
    if s.get("seed") != SEED or s.get("size") != size or s.get("de") != 5:
        raise DataError("%s: expected de 5, seed %d, size %s; got de %s, seed %s, size %s"
                        % (p, SEED, size, s.get("de"), s.get("seed"), s.get("size")))
    return s


def have_data(size):
    d = db.data_dir(size)
    return all(os.path.exists(os.path.join(d, f)) for f in ["summary.json"] + ["%s.csv" % t for t in TABLES])


def generate(size):
    digest = verify_generator()
    out = db.data_dir(size)
    if os.path.isdir(out):
        shutil.rmtree(out)                  # also drops old fragments/
    os.makedirs(out)
    print("generator %s sha256 %s OK (seed %d)" % (os.path.relpath(GENERATOR, config.ROOT), digest, SEED))
    r = subprocess.run([sys.executable, GENERATOR, "--size", size, "--out", out])
    if r.returncode != 0:
        raise DataError("generate.py exited %d" % r.returncode)
    if not have_data(size):
        raise DataError("generate.py did not write every table and summary.json into %s" % out)
    s = load_summary(size)
    print("data/%s: %s" % (size, ", ".join("%s=%d" % (t, s["rows"][t]) for t in TABLES)))
    return s


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--size", choices=db.SIZES)
    a = ap.parse_args(argv)
    try:
        cfg = config.load()
        size = db.resolve_size(cfg, a.size)
        generate(size)
    except (config.ConfigError, DataError) as e:
        print("make data: error: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
