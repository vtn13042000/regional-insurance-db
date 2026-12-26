#!/usr/bin/env python3
"""Measure the WCAG 2 contrast of every theme in ridb/shell.py (THEMES).

    python3 scripts/theme_check.py          exit 0 if every pair passes, 1 otherwise

Text pairs must reach 4.5:1 (AA, normal text); borders of controls, focus rings and marks 3:1.
The four station colours must also stay apart from each other (CIE76 distance in Lab).
Run it after adding or changing a theme. Python 3.8+, standard library only.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from ridb import shell  # noqa: E402

STATIONS = ["north", "central", "south", "reference"]
SURFACES = ["bg", "card", "inset", "soft"]
TEXT = []                                     # (foreground, background): 4.5
TEXT += [(f, b) for f in ("ink", "ink2", "mute", "link") for b in SURFACES]
for k in ("ok", "bad", "warn", "info", "purple"):
    TEXT += [(k, k + "bg"), (k, "card"), (k, "bg"), (k, "soft"), ("ink", k + "bg")]
TEXT += [("mute", "warnbg"), ("mute", "badbg"), ("mute", "okbg")]
TEXT += [("btn-ink", "btn"), ("btn2-ink", "btn2"), ("on-solid", "ok-solid"), ("on-solid", "bad-solid"), ("ink", "hl"),
         ("link", "accbg"), ("ink", "accbg")]
for s in STATIONS:
    TEXT += [("on-station", s), (s, s + "-bg"), (s, "card"), (s, "inset"), (s, "soft"),
             ("ink", s + "-bg"), ("ink2", s + "-bg"), ("mute", s + "-bg")]
TEXT += [("side-ink", "side-bg"), ("side-mute", "side-bg"), ("side-ink", "side-hover"), ("side-mute", "side-hover"),
         ("side-cur-ink", "side-cur"), ("side-ink", "side-cur"), ("side-up", "side-bg"), ("side-down", "side-bg")]
UI = [("ctl", "card"), ("ctl", "bg"), ("ctl", "soft"), ("focus", "card"), ("focus", "bg"), ("side-focus", "side-bg"),
      ("side-mark", "side-bg"), ("side-mark", "side-cur"), ("ok-solid", "card"), ("bad-solid", "card"),
      ("btn", "card"), ("btn", "bg")]     # 3.0
MIN_STATION_DISTANCE = 30


def rgb(h):
    h = h.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return [int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4)]


def lin(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def lum(h):
    r, g, b = (lin(c) for c in rgb(h))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def lab(h):
    r, g, b = (lin(c) for c in rgb(h))
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883
    f = lambda t: t ** (1 / 3.0) if t > 0.008856 else 7.787 * t + 16 / 116.0  # noqa: E731
    return 116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z))


def main():
    bad = 0
    keys = None
    for key, label, scheme, block in shell.THEMES:
        v = shell.theme_vars(block)
        if keys is None:
            keys = set(v)
        missing, extra = keys - set(v), set(v) - keys
        print("== %s (%s, %s): %d variables" % (label, key, scheme, len(v)))
        if missing or extra:
            bad += 1
            print("   FAIL variables differ from the first theme: missing %s, extra %s" % (sorted(missing), sorted(extra)))
            continue
        worst = {}
        for need, pairs, name in ((4.5, TEXT, "text"), (3.0, UI, "non-text")):
            low = None
            for f, b in pairs:
                c = contrast(v[f], v[b])
                if low is None or c < low[0]:
                    low = (c, f, b)
                if c < need:
                    bad += 1
                    print("   FAIL %-8s %-12s on %-13s %s on %s = %.2f (needs %.1f)" % (name, f, b, v[f], v[b], c, need))
            worst[name] = low
            print("   %-8s %3d pairs >= %.1f:1, lowest %.2f (%s on %s)" % (name, len(pairs), need, low[0], low[1], low[2]))
        for name, pairs in (("body text", [("ink", "bg"), ("ink", "card")]), ("muted text", [("mute", "bg"), ("mute", "card")]),
                            ("links", [("link", "bg"), ("link", "card")]),
                            ("badges", [("ok", "okbg"), ("bad", "badbg"), ("warn", "warnbg"), ("info", "infobg"),
                                        ("purple", "purplebg"), ("on-solid", "ok-solid"), ("on-solid", "bad-solid")]),
                            ("station chips", [("on-station", s) for s in STATIONS]),
                            ("station text", [(s, s + "-bg") for s in STATIONS])):
            print("   %-13s %s" % (name, "  ".join("%s/%s %.2f" % (f, b, contrast(v[f], v[b])) for f, b in pairs)))
        dist = []
        for i, a in enumerate(STATIONS):
            for b in STATIONS[i + 1:]:
                la, lb = lab(v[a]), lab(v[b])
                dist.append((sum((p - q) ** 2 for p, q in zip(la, lb)) ** 0.5, a, b))
        low = min(dist)
        ok = low[0] >= MIN_STATION_DISTANCE
        bad += 0 if ok else 1
        print("   %s station colours apart: lowest distance %.0f (%s / %s), needs >= %d"
              % ("ok  " if ok else "FAIL", low[0], low[1], low[2], MIN_STATION_DISTANCE))
    print("theme check %s" % ("OK" if not bad else "FAILED: %d problem(s)" % bad))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
