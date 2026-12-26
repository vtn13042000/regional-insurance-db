#!/usr/bin/env python3
"""Pictures for docs/DECENTRALIZATION.md: the database before (one central server) and after
(three stations and the links between them). Row counts are the lab fragment counts
(results/metrics.json, N1). Standard library only.
Usage: python3 make_figures.py   -> before_centralized.svg, after_three_stations.svg"""
import os, html
HERE = os.path.dirname(os.path.abspath(__file__))
FONT = "DejaVu Sans, Verdana, Arial, sans-serif"
COL = {"north": "#2563eb", "central": "#c2410c", "south": "#047857"}
TINT = {"north": "#e8effd", "central": "#fbece4", "south": "#e2f3ec"}
GREY, INK, MUTED = "#8a8f98", "#16181d", "#5b616b"
T = [("policyholder", 7934, 3389, 8677), ("policy", 15944, 6783, 17273), ("claim", 23796, 10311, 25893),
     ("claim_motor", 10784, 4639, 11532), ("claim_motor_part", 26962, 11574, 28757),
     ("claim_health", 8124, 3591, 9148), ("claim_health_item", 20402, 8937, 22969),
     ("claim_property", 4888, 2081, 5213)]
IDX = {"north": 1, "central": 2, "south": 3}
def n(x): return f"{x:,}"
def esc(s): return html.escape(str(s), quote=False)

class Svg:
    def __init__(s, w, h): s.w, s.h, s.o = w, h, []
    def a(s, x): s.o.append(x)
    def rect(s, x, y, w, h, fill="white", stroke="none", sw=1.5, rx=0, extra=""):
        s.a(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" {extra}/>')
    def t(s, x, y, txt, size=15, w="normal", fill=INK, anchor="start", extra=""):
        s.a(f'<text x="{x}" y="{y}" font-family="{FONT}" font-size="{size}" font-weight="{w}" fill="{fill}" text-anchor="{anchor}" {extra}>{esc(txt)}</text>')
    def line(s, x1, y1, x2, y2, stroke=MUTED, sw=2, extra=""):
        s.a(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{sw}" {extra}/>')
    def path(s, d, stroke=MUTED, sw=2, extra=""):
        s.a(f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{sw}" {extra}/>')
    def save(s, name):
        defs = ('<defs>' + "".join(
            f'<marker id="m{k}" markerWidth="11" markerHeight="9" refX="10" refY="4.5" orient="auto"><path d="M0,0 L11,4.5 L0,9 z" fill="{c}"/></marker>'
            for k, c in (("g", MUTED), ("c", COL["central"]))) + '</defs>')
        open(os.path.join(HERE, name), "w", encoding="utf-8").write(
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{s.w}" height="{s.h}" viewBox="0 0 {s.w} {s.h}">'
            f'<rect width="100%" height="100%" fill="white"/>{defs}\n' + "\n".join(s.o) + "\n</svg>\n")

def legend(s, x, y):
    s.t(x, y + 13, "Colour = region of the policyholder the row belongs to:", 14, fill=MUTED)
    cx = x + 420
    for r in ("north", "central", "south"):
        s.rect(cx, y, 18, 18, COL[r], rx=3); s.t(cx + 26, y + 14, r, 14, "bold", COL[r]); cx += 110
    s.rect(cx + 10, y, 18, 18, GREY, rx=3); s.t(cx + 36, y + 14, "lookup table (no region)", 14, fill=MUTED)

# ---------------------------------------------------------------- BEFORE
def before():
    s = Svg(1500, 800)
    s.t(40, 48, "Before — one centralized database", 28, "bold")
    s.t(40, 78, "Every office in every region reads and writes the same server. Rows of the three regions are mixed in the same tables.", 15, fill=MUTED)
    # offices
    oy = 190
    for r, cnt in (("north", 12), ("central", 6), ("south", 12)):
        s.rect(40, oy, 250, 92, TINT[r], COL[r], 2, 10)
        s.t(60, oy + 36, f"{r} offices", 19, "bold", COL[r]); s.t(60, oy + 64, f"{cnt} offices", 14, fill=MUTED)
        s.path(f"M290,{oy+46} C360,{oy+46} 360,430 428,430", MUTED, 2.5, 'marker-end="url(#mg)"')
        oy += 150
    s.t(165, 660, "all requests travel", 13, fill=MUTED, anchor="middle"); s.t(165, 678, "to one server", 13, fill=MUTED, anchor="middle")
    # database
    X, Y, W, H = 430, 110, 1030, 600
    s.rect(X, Y, W, H, "#fafafa", INK, 2.5, 16)
    s.rect(X, Y, W, 54, INK, rx=16); s.rect(X, Y + 30, W, 24, INK)
    s.t(X + 24, Y + 36, "insurance  —  one PostgreSQL server", 20, "bold", "white")
    s.t(X + W - 24, Y + 36, "10 tables · 299,656 rows", 15, fill="#d6d9de", anchor="end")
    bx, bw, ry = X + 250, 640, Y + 84
    s.t(X + 24, ry - 6, "table", 12, fill=MUTED); s.t(bx, ry - 6, "its rows, by region", 12, fill=MUTED); s.t(X + W - 24, ry - 6, "rows", 12, fill=MUTED, anchor="end")
    ry += 6
    for name, a, b, c in T:
        tot = a + b + c
        s.t(X + 24, ry + 26, name, 17, "bold")
        x = bx
        for r, v in (("north", a), ("central", b), ("south", c)):
            w = bw * v / tot
            s.rect(x, ry + 4, w, 32, COL[r]); s.t(x + w / 2, ry + 26, n(v), 13.5, "bold", "white", "middle"); x += w
        s.t(X + W - 24, ry + 26, n(tot), 16, "bold", anchor="end"); ry += 50
    s.line(X + 24, ry + 2, X + W - 24, ry + 2, "#d5d8dd", 1.5); ry += 12
    for name, tot, note in (("plan", 25, "25 insurance products — used by every region"), ("office", 30, "30 offices — used by every region")):
        s.t(X + 24, ry + 26, name, 17, "bold")
        s.rect(bx, ry + 4, bw, 32, GREY); s.t(bx + bw / 2, ry + 26, note, 13.5, "bold", "white", "middle")
        s.t(X + W - 24, ry + 26, n(tot), 16, "bold", anchor="end"); ry += 46
    legend(s, 430, 740)
    s.save("before_centralized.svg")

# ---------------------------------------------------------------- AFTER
TOTAL = {r: sum(row[IDX[r]] for row in T) for r in IDX}
PORT = {"central": 5433, "north": 5434, "south": 5435}
ALL = sum(TOTAL.values())

def node(s, r, x, y, w, h, role):
    s.rect(x, y, w, h, "white", COL[r], 2.5, 14)
    s.rect(x, y, w, 58, COL[r], rx=14); s.rect(x, y + 34, w, 24, COL[r])
    s.t(x + 18, y + 29, f"station  {r}", 21, "bold", "white")
    s.t(x + 18, y + 49, role, 13, fill="white")
    yy = y + 82
    for label, val in (("server", "PostgreSQL 18 · database insurance"),
                       ("address", f"<{r} host>:{PORT[r]}  (TCP, on the LAN)"),
                       ("keeps", f"rows where home_region = '{r}'"),
                       ("holds", f"8 split tables · {n(TOTAL[r])} rows ({TOTAL[r]*100/ALL:.1f}%)"),
                       ("", "plan, office: full copy (25 · 30 rows)")):
        s.t(x + 18, yy, label, 12.5, fill=MUTED); s.t(x + 86, yy, val, 13.5, "bold" if label in ("address",) else "normal")
        yy += 25
    return yy

def after():
    s = Svg(1600, 1040)
    s.t(40, 48, "After — three stations, and how they reach each other", 28, "bold")
    s.t(40, 78, "Each station is a separate PostgreSQL server with its own address. Data is never copied between stations: "
        "it is read over a link, at the moment of the query.", 15, fill=MUTED)

    # ---- applications band
    s.rect(40, 104, 1520, 74, "#f2f4f7", "#aab0ba", 1.5, 12)
    s.t(60, 134, "Applications", 16, "bold")
    s.t(60, 158, "(on the coordinator's machine)", 12.5, fill=MUTED)
    for ax, title, sub in ((330, "entry UI", "writes a new row to its owner station"),
                           (760, "dashboard", "polls every station, twice a second"),
                           (1170, "make query / query page", "asks the coordinator company-wide questions")):
        s.rect(ax, 116, 370, 50, "white", "#c3c8d0", 1.5, 8)
        s.t(ax + 14, 137, title, 14.5, "bold"); s.t(ax + 14, 156, sub, 12.5, fill=MUTED)

    # ---- stations
    Y, H, W = 300, 250, 400
    NX, CX, SX = 40, 600, 1160
    node(s, "north", NX, Y, W, H, "regional station")
    node(s, "south", SX, Y, W, H, "regional station")
    CH = 430
    yy = node(s, "central", CX, Y, W, CH, "regional station  +  coordinator")
    # coordinator's objects
    py = yy + 2
    s.rect(CX + 14, py, W - 28, 176, TINT["central"], COL["central"], 1.5, 8)
    s.t(CX + 28, py + 24, "What makes it the coordinator", 14, "bold", COL["central"])
    rows = [("foreign server  north", "→ its address, port, database"),
            ("foreign server  south", "→ its address, port, database"),
            ("user mapping", "the login (user + password) for each"),
            ("foreign tables", "north.*, south.*  (8 + 8 tables)"),
            ("views  all_<table>", "= north.t ∪ local t ∪ south.t")]
    ry = py + 50
    for a, b in rows:
        s.t(CX + 28, ry, a, 13, "bold"); s.t(CX + 176, ry, b, 12.5, fill=MUTED); ry += 25

    # ---- direct connections from the applications (grey)
    for cx_, txt in ((NX + W / 2, "direct connection"), (CX + W / 2, "direct connection"), (SX + W / 2, "direct connection")):
        s.line(cx_, 178, cx_, Y - 6, MUTED, 2.2, 'marker-end="url(#mg)"')
    s.rect(NX + W / 2 + 12, 210, 196, 58, "white", "#c3c8d0", 1.2, 8)
    s.t(NX + W / 2 + 24, 232, "entry UI: write here", 12.5, "bold"); s.t(NX + W / 2 + 24, 252, "dashboard: count rows", 12.5, fill=MUTED)
    s.rect(SX + W / 2 + 12, 210, 196, 58, "white", "#c3c8d0", 1.2, 8)
    s.t(SX + W / 2 + 24, 232, "entry UI: write here", 12.5, "bold"); s.t(SX + W / 2 + 24, 252, "dashboard: count rows", 12.5, fill=MUTED)
    s.rect(CX + W / 2 + 12, 200, 204, 78, "white", "#c3c8d0", 1.2, 8)
    s.t(CX + W / 2 + 24, 222, "entry UI: write here", 12.5, "bold"); s.t(CX + W / 2 + 24, 242, "dashboard: count rows", 12.5, fill=MUTED)
    s.t(CX + W / 2 + 24, 262, "company-wide queries", 12.5, "bold", COL["central"])

    # ---- the two postgres_fdw links (orange, two directions)
    ly = Y + 96
    for x1, x2, name in ((CX, NX + W, "north"), (CX + W, SX, "south")):
        s.line(x1, ly, x2 + (8 if x2 < x1 else -8), ly, COL["central"], 3.2, 'marker-end="url(#mc)"')
        s.line(x2, ly + 34, x1 + (-8 if x2 < x1 else 8), ly + 34, COL["central"], 3.2, 'stroke-dasharray="3 5" marker-end="url(#mc)"')
        mx = (x1 + x2) / 2
        s.rect(mx - 68, ly - 62, 136, 26, COL["central"], rx=13); s.t(mx, ly - 44, "postgres_fdw link", 13, "bold", "white", "middle")
        s.t(mx, ly - 12, "SQL + filter  →" if x2 > x1 else "←  SQL + filter", 12.5, "bold", COL["central"], "middle")
        s.t(mx, ly + 56, "←  rows" if x2 > x1 else "rows  →", 12.5, "bold", COL["central"], "middle")
        s.t(mx, ly + 74, "1,000 per fetch", 11.5, fill=MUTED, anchor="middle")

    # ---- no link between north and south
    by = Y + CH + 46
    s.path(f"M{NX+W/2},{Y+H+6} C{NX+W/2},{by+40} {SX+W/2},{by+40} {SX+W/2},{Y+H+6}", "#aab0ba", 2, 'stroke-dasharray="4 8"')
    s.rect(800 - 196, by + 4, 392, 28, "white", "#aab0ba", 1.2, 14)
    s.t(800, by + 23, "no link: north and south never talk to each other", 13, "bold", MUTED, "middle")

    # ---- what travels on a link
    y = 830
    s.rect(40, y, 1520, 150, "white", "#aab0ba", 1.5, 14)
    s.t(60, y + 30, "What happens on a postgres_fdw link when the coordinator is asked about all_claim", 16, "bold")
    steps = [("1  Open", "a normal PostgreSQL connection", "to the station's address:port"),
             ("2  Send SQL", "SELECT … FROM public.claim", "WHERE office_id = 27 AND …"),
             ("3  Station works", "runs the query on its own", "fragment, locally"),
             ("4  Rows return", "in blocks of 1,000;", "each block is one round trip"),
             ("5  Combine", "central joins / sums them", "with its own local rows")]
    x, w = 60, 270
    for i, (a, b, c) in enumerate(steps):
        s.rect(x, y + 46, w, 86, "#f2f4f7", "#c3c8d0", 1.5, 8)
        s.t(x + 14, y + 70, a, 14.5, "bold", COL["central"]); s.t(x + 14, y + 94, b, 13); s.t(x + 14, y + 114, c, 13)
        if i < 4: s.line(x + w + 3, y + 89, x + w + 26, y + 89, MUTED, 2.2, 'marker-end="url(#mg)"')
        x += w + 30
    s.t(40, 1012, "Which physical machine runs which station is configuration (deploy.toml). With 2 machines, central and north share one; "
        "with 3 machines, each station has its own. The links are the same either way: address and port.", 13, fill=MUTED)
    s.save("after_three_stations.svg")

if __name__ == "__main__":
    assert ALL + 55 == 299656
    before(); after(); print("wrote before_centralized.svg, after_three_stations.svg")
