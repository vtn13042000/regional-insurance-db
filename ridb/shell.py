"""The web app's shell: navigation, themes, icon and clock shared by every page.

The dashboard app (port `dash`) is the web app. It serves four pages, and each of them is
wrapped by `wrap()` so they share the same vertical navigation and the same colours:

  /          Monitoring   overall status, station tiles, fragments vs reference, event log
  /entry     New contract the entry forms (their API calls are passed on to the entry service)
  /records   Records      search customers, browse tables, find a row on each station
  /query     Queries      Q1-Q5, retrieval graph, plan
  /figures   Figures      N1-N5

The entry service (port `entry`) serves its own page at / in the same shell; there the links
point at the dashboard app (`base`).

What `wrap()` adds to a page (a complete HTML document):
  <head>   the favicon, a small script that runs BEFORE the first paint (theme, sidebar width
           and collapsed state from localStorage, the UTC+7 clock helpers), and one <style>:
           the theme variables and the shell's layout
  <body>   a skip link, the sidebar (logo, navigation, live database list, theme picker), the
           resize separator, and one script at the end
No external resources, so it works on a LAN without internet.

THEMES
Every colour of the four pages and of the shell is a CSS variable defined here, once per theme.
To add a theme, add ONE entry to THEMES below (key, label, light|dark, the variables) and run
`python3 scripts/theme_check.py`, which measures the WCAG contrast of every text/background
pair the pages use. The picker in the sidebar lists whatever is in THEMES.
"""
import html
import json
import urllib.parse

from ridb import clock

DEFAULT_THEME = "one-light"
SIDE_MIN, SIDE_MAX, SIDE_DEFAULT, SIDE_MINI = 184, 420, 232, 56
NARROW = 900               # px: at or below this width the sidebar becomes a bar on top

# ------------------------------------------------------------------------------------ themes
# What each variable is for:
#   bg page · card surface · inset table heads, code · soft faint panels · line borders ·
#   line2 row separators · ctl borders of inputs and buttons (>= 3:1) · hl changed-cell flash
#   ink text · ink2 secondary text · mute small/secondary text (AA) · faint decoration only
#   link · btn/btn-ink primary button · btn2/btn2-ink secondary button · dis/dis-ink disabled ·
#   focus focus ring · accbg selected item
#   ok/bad/warn/info/purple: text colour, with -bg and -line for the tinted box around it;
#   ok-solid/bad-solid filled badge with on-solid text
#   north/central/south/reference: station colour (text, borders, chips with on-station text),
#   with -bg for the tinted box
#   side-*: the sidebar
THEMES = [
    ("one-light", "Atom One Light", "light", """
        bg:#fafafa; card:#ffffff; inset:#f0f0f1; soft:#f7f7f8; line:#dbdbdc; line2:#ececed; ctl:#888a92; hl:#f9e9a6;
        ink:#383a42; ink2:#4c4f5a; mute:#696c77; faint:#a0a1a7;
        link:#2f63d8; btn:#2f63d8; btn-ink:#ffffff; btn2:#585b66; btn2-ink:#ffffff; dis:#b9bbc2; dis-ink:#ffffff;
        focus:#4078f2; accbg:#ecf1fe;
        ok:#2f7d2e; okbg:#eaf5ea; okline:#a9d3a8; ok-solid:#2f7d2e;
        bad:#ca1243; badbg:#fdecef; badline:#f0b1bf; bad-solid:#ca1243;
        warn:#8a5e00; warnbg:#fbf3dc; warnline:#dcbd6a;
        info:#2f63d8; infobg:#ecf1fe; infoline:#a8c0f9;
        purple:#a626a4; purplebg:#f8eaf8; purpleline:#dfa9de; on-solid:#ffffff;
        north:#2f63d8; central:#8a5e00; south:#2f7d2e; reference:#a626a4;
        north-bg:#ecf1fe; central-bg:#fbf3dc; south-bg:#eaf5ea; reference-bg:#f8eaf8; on-station:#ffffff;
        side-bg:#eaeaeb; side-ink:#383a42; side-mute:#5c5f6a; side-line:#d4d4d6; side-hover:#dedee0;
        side-cur:#d3d7e2; side-cur-ink:#232429; side-mark:#2f63d8; side-focus:#2f63d8; side-up:#286f27; side-down:#ca1243
    """),
    ("one-dark", "Atom One Dark", "dark", """
        bg:#21252b; card:#282c34; inset:#30353f; soft:#2c313a; line:#3e4451; line2:#343943; ctl:#7f8899; hl:#5c4b1c;
        ink:#d7dae0; ink2:#b9c0cc; mute:#9da5b4; faint:#5c6370;
        link:#61afef; btn:#61afef; btn-ink:#1b1e23; btn2:#4b5263; btn2-ink:#eceef2; dis:#3e4451; dis-ink:#9da5b4;
        focus:#61afef; accbg:#2c3a52;
        ok:#98c379; okbg:#2b3a2c; okline:#4d6b47; ok-solid:#98c379;
        bad:#ef8d95; badbg:#3f282c; badline:#7d3f47; bad-solid:#e06c75;
        warn:#e5c07b; warnbg:#3d3524; warnline:#7a6634;
        info:#61afef; infobg:#24354d; infoline:#3f5d88;
        purple:#d491e8; purplebg:#3a2b44; purpleline:#6d4a7c; on-solid:#1b1e23;
        north:#61afef; central:#d19a66; south:#98c379; reference:#d491e8;
        north-bg:#24354d; central-bg:#3f3327; south-bg:#2b3a2c; reference-bg:#3a2b44; on-station:#1b1e23;
        side-bg:#1c1f25; side-ink:#d7dae0; side-mute:#9da5b4; side-line:#181a1f; side-hover:#2c313a;
        side-cur:#333a47; side-cur-ink:#ffffff; side-mark:#61afef; side-focus:#61afef; side-up:#98c379; side-down:#ef8d95
    """),
    ("classic", "Classic", "light", """
        bg:#f6f7f9; card:#ffffff; inset:#f1f3f6; soft:#fafbfc; line:#d9dde3; line2:#eef0f3; ctl:#808b9c; hl:#fff3c4;
        ink:#1d2330; ink2:#344054; mute:#5d6a7f; faint:#98a2b3;
        link:#1d4ed8; btn:#1d4ed8; btn-ink:#ffffff; btn2:#334155; btn2-ink:#ffffff; dis:#94a3b8; dis-ink:#ffffff;
        focus:#1d4ed8; accbg:#e8f0fe;
        ok:#127a3e; okbg:#e7f6ec; okline:#b7e1c5; ok-solid:#127a3e;
        bad:#b42318; badbg:#fdecea; badline:#f3b8b0; bad-solid:#b42318;
        warn:#8a5200; warnbg:#fff6e5; warnline:#e3b35b;
        info:#1d4ed8; infobg:#e8f1ff; infoline:#93b4f5;
        purple:#5b21b6; purplebg:#f3eefe; purpleline:#c4b0f3; on-solid:#ffffff;
        north:#1f5ae0; central:#c2410c; south:#047857; reference:#7c3aed;
        north-bg:#eaf1fe; central-bg:#fdf0e8; south-bg:#e6f5ef; reference-bg:#f2ecfe; on-station:#ffffff;
        side-bg:#161b26; side-ink:#d5d9e2; side-mute:#9aa3b4; side-line:#2a3142; side-hover:#222a3a;
        side-cur:#26344f; side-cur-ink:#ffffff; side-mark:#5b9bff; side-focus:#7fb0ff; side-up:#4ad07d; side-down:#ff9d95
    """),
]


def theme_vars(block):
    """'a:#111; b:#222' -> {'a': '#111', 'b': '#222'} (scripts/theme_check.py reads this too)."""
    out = {}
    for part in block.replace("\n", " ").split(";"):
        if part.strip():
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def themes_css():
    out = []
    for i, (key, _label, scheme, block) in enumerate(THEMES):
        decl = ";".join("--%s:%s" % kv for kv in theme_vars(block).items())
        sel = 'html[data-theme="%s"]' % key
        if key == DEFAULT_THEME:
            sel = ":root," + sel          # also when the script could not run
        out.append("%s{color-scheme:%s;%s}" % (sel, scheme, decl))
    return "\n".join(out)


# -------------------------------------------------------------------------------------- icon
# A shield (insurance) holding three linked nodes (the three stations); the larger, ringed
# node in the middle is central, the coordinator. Fixed colours: it is also the favicon,
# which cannot follow the page's theme.
ICON = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
        '<path d="M16 1.5 28.5 6v9.6c0 7.2-5 12.4-12.5 14.9C8.5 28 3.5 22.8 3.5 15.6V6z" fill="#2f63d8"/>'
        '<path d="M20.5 9 12 16l8.5 7" fill="none" stroke="#fff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>'
        '<circle cx="20.5" cy="9" r="3" fill="#fff"/><circle cx="20.5" cy="23" r="3" fill="#fff"/>'
        '<circle cx="12" cy="16" r="4.6" fill="#fff"/><circle cx="12" cy="16" r="2.3" fill="#e0902c"/></svg>')
FAVICON = "data:image/svg+xml," + urllib.parse.quote(ICON, safe="/:=' ")
FAVICON_LINK = '<link rel="icon" type="image/svg+xml" href="%s">' % FAVICON.replace('"', "%22")

# -------------------------------------------------------------------------------- navigation
# (key, path, label, hint, svg path data for a 20x20 icon)
NAV = [
    ("Operate", [
        ("monitor", "/", "Monitoring", "stations, row counts, events",
         "M3 4h14v9H3zM7 17h6M10 13v4M6 10l2-3 2 2 3-4"),
        ("entry", "/entry", "New contract", "add records: contract, claim",
         "M4 3h9l3 3v11H4zM10 8v6M7 11h6"),
        ("records", "/records", "Records", "search, browse, find a row",
         "M9 3a6 6 0 1 0 0 12A6 6 0 0 0 9 3zM13.5 13.5 17 17"),
    ]),
    ("Analyse", [
        ("query", "/query", "Queries", "Q1–Q5, plan, raw rows",
         "M4 5c0-1.1 2.7-2 6-2s6 .9 6 2-2.7 2-6 2-6-.9-6-2zM4 5v5c0 1.1 2.7 2 6 2s6-.9 6-2V5M4 10v5c0 1.1 2.7 2 6 2s6-.9 6-2v-5"),
        ("figures", "/figures", "Figures", "N1–N5 to explain",
         "M4 17V9M9 17V4M14 17v-6M2 17h16"),
    ]),
]

# Fonts with full Vietnamese coverage first, so no accented letter falls back to another font.
FONT = '"Segoe UI","Helvetica Neue",Roboto,Arial,"Liberation Sans","Noto Sans","DejaVu Sans",system-ui,sans-serif'

CSS = """
/* ---- base, shared by the four pages (ridb/shell.py) ---- */
*{box-sizing:border-box}
:root{--side-w:var(--side-user,%(def)dpx);--hdr:52px}
body{margin:0;font:14px/1.45 %(font)s;background:var(--bg);color:var(--ink)}
a{color:var(--link)}
:focus-visible{outline:2px solid var(--focus);outline-offset:2px}
.sr{position:absolute;width:1px;height:1px;margin:-1px;padding:0;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap;border:0}
.skiplink{position:fixed;left:-999px;top:8px;z-index:100;background:var(--card);color:var(--link);padding:8px 14px;border-radius:6px;
 border:2px solid var(--focus);font-weight:600}
.skiplink:focus{left:8px}
/* page title bar: every page keeps its own <header> */
body.app>header{background:var(--card);color:var(--ink);border-bottom:1px solid var(--line);padding:12px 20px;position:sticky;top:0;z-index:10;
 display:flex;gap:4px 16px;align-items:baseline;flex-wrap:wrap}
body.app>header h1{font-size:18px;line-height:1.5;margin:0;font-weight:600}
body.app>header .note{font-size:12px;color:var(--mute);font-variant-numeric:tabular-nums}
body.app>header code{font:12px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
body.app .wrap{padding:16px 20px 24px}
body.app main:focus{outline:0}
body.app [id]{scroll-margin-top:calc(var(--hdr) + 10px)}
/* ---- shared pieces ---- */
.stchip{display:inline-block;padding:0 8px;border-radius:9px;color:var(--on-station);font-size:12px;font-weight:600;white-space:nowrap}
.find{margin-top:10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink)}
.find-h{display:flex;flex-wrap:wrap;gap:6px 8px;align-items:center;padding:8px 10px;border-bottom:1px solid var(--line2);font-size:13px}
.find-h b{font-size:14px}.find-h .fx{color:var(--mute);flex:1 1 180px;font-size:12px}
.find-h select{width:auto;margin:0;font:inherit;font-size:13px;padding:2px 6px;border:1px solid var(--ctl);border-radius:5px;background:var(--card);color:var(--ink)}
.find-b{display:flex;flex-wrap:wrap;gap:6px;padding:8px 10px 0}
.find-b button{display:inline-flex;align-items:center;gap:6px;margin:0;padding:3px 10px;font:inherit;font-size:13px;font-weight:600;border-radius:6px;border:1px solid var(--ctl);
 background:var(--inset);color:var(--ink);cursor:pointer}
.find-b button i{width:9px;height:9px;border-radius:2px;display:inline-block}
.find-b button.all{background:var(--btn);color:var(--btn-ink);border-color:transparent}
.find-b button:disabled{cursor:wait;opacity:.6}
.find-g{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:8px;padding:8px 10px 10px}
.find-g:empty{padding:0 0 8px}
.find-c{border:1px solid var(--line);border-left:5px solid var(--faint);border-radius:6px;padding:6px 8px;font-size:12px;min-width:0;background:var(--soft)}
.find-c.hit{border-color:var(--okline);border-left-color:var(--ok-solid);background:var(--okbg)}
.find-c.err{border-color:var(--badline);border-left-color:var(--bad-solid);background:var(--badbg)}
.find-c .w{display:flex;flex-wrap:wrap;gap:2px 6px;align-items:center;color:var(--mute)}
.find-c .n{font-size:14px;font-weight:700;margin:3px 0 2px}
.find-c.hit .n{color:var(--ok)}.find-c.err .n{color:var(--bad)}
.find-c code{display:block;font:11px/1.4 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--ink2);word-break:break-word;margin:3px 0}
.find-c dl{display:grid;grid-template-columns:auto minmax(0,1fr);gap:0 8px;margin:3px 0 0}
.find-c dt{color:var(--mute)}.find-c dd{margin:0;word-break:break-word;color:var(--ink)}
.find-c .how{color:var(--mute);margin-top:3px}
/* ---- sidebar ---- */
body.app{margin-left:var(--side-w)}
.side{position:fixed;left:0;top:0;bottom:0;width:var(--side-w);background:var(--side-bg);color:var(--side-ink);display:flex;flex-direction:column;
 overflow-x:hidden;overflow-y:auto;z-index:30;border-right:1px solid var(--side-line);font-size:14px;line-height:1.4}
.side :focus-visible{outline-color:var(--side-focus);outline-offset:1px}
.side .brand{display:flex;gap:10px;align-items:center;padding:12px 12px 12px 14px;border-bottom:1px solid var(--side-line);flex:0 0 auto}
.side .logo{flex:0 0 28px;width:28px;height:28px;display:block}
.side .bt{flex:1 1 auto;min-width:0}
.side .bt b{display:block;font-size:15px;font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.side .bt span{display:block;font-size:12px;color:var(--side-mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.side .tgl{flex:0 0 28px;width:28px;height:28px;padding:0;margin:0;border:0;border-radius:6px;background:transparent;color:var(--side-mute);cursor:pointer;
 display:flex;align-items:center;justify-content:center}
.side .tgl:hover{background:var(--side-hover);color:var(--side-ink)}
.side .tgl svg{width:18px;height:18px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.side nav{padding:6px 8px 8px;flex:0 0 auto}
.side ul{list-style:none;margin:0;padding:0}
.side .grp{margin:0;font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.8px;color:var(--side-mute);padding:10px 8px 4px;white-space:nowrap;overflow:hidden}
.side nav a{display:flex;gap:10px;align-items:center;padding:8px 10px 8px 7px;margin:1px 0;border-radius:6px;color:var(--side-ink);text-decoration:none;
 border-left:3px solid transparent;min-width:0}
.side nav a:hover{background:var(--side-hover)}
.side nav a[aria-current=page]{background:var(--side-cur);color:var(--side-cur-ink);border-left-color:var(--side-mark);font-weight:600}
.side nav a svg{flex:0 0 20px;width:20px;height:20px;fill:none;stroke:currentColor;stroke-width:1.5;stroke-linecap:round;stroke-linejoin:round}
.side nav a .lbl{min-width:0;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.side nav a small{display:block;font-size:11px;font-weight:400;color:var(--side-mute);overflow:hidden;text-overflow:ellipsis}
.side nav a[aria-current=page] small{color:var(--side-ink)}
.side .sys{margin-top:auto;padding:6px 8px 8px;border-top:1px solid var(--side-line);font-size:12px;flex:0 0 auto}
.side .sys li{display:grid;grid-template-columns:12px minmax(0,1fr) auto;gap:0 8px;align-items:center;padding:3px 8px}
.side .sys .g{width:10px;height:10px;border:2px solid var(--side-mute);border-radius:50%%}
.side .sys .up .g{border:0;background:var(--side-up)}
.side .sys .down .g{border:0;border-radius:0;background:
 linear-gradient(45deg,transparent 38%%,var(--side-down) 38%%,var(--side-down) 62%%,transparent 62%%),
 linear-gradient(-45deg,transparent 38%%,var(--side-down) 38%%,var(--side-down) 62%%,transparent 62%%)}
.side .sys .n{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.side .sys .i{display:none;font-weight:600}
.side .sys .s{color:var(--side-mute);font-size:11px;text-transform:uppercase;letter-spacing:.5px}
.side .sys .up .s{color:var(--side-up)}
.side .sys .down .n,.side .sys .down .s{color:var(--side-down)}.side .sys .down .s{font-weight:700}
.side .sys .a{grid-column:2/4;color:var(--side-mute);font-size:11px;font-variant-numeric:tabular-nums;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.side .sys .foot{margin:4px 0 0;padding:0 8px;color:var(--side-mute);font-size:11px;font-variant-numeric:tabular-nums;min-height:2.8em}
.side .theme{padding:8px 10px 10px 16px;border-top:1px solid var(--side-line);display:flex;gap:8px;align-items:center;font-size:12px;flex:0 0 auto}
.side .theme label{color:var(--side-mute);font-weight:600;font-size:11px;text-transform:uppercase;letter-spacing:.8px}
.side .theme select{flex:1 1 auto;min-width:0;width:auto;margin:0;font:inherit;padding:3px 6px;border:1px solid var(--side-mute);border-radius:5px;
 background:var(--side-bg);color:var(--side-ink)}
.side-sep{position:fixed;top:0;bottom:0;left:calc(var(--side-w) - 4px);width:8px;z-index:31;cursor:col-resize;touch-action:none}
.side-sep::after{content:'';position:absolute;top:0;bottom:0;left:3px;width:2px;background:transparent}
.side-sep:hover::after,.side-sep:focus-visible::after,html.side-drag .side-sep::after{background:var(--side-mark)}
.side-sep:focus-visible{outline:0}
html.side-drag,html.side-drag *{cursor:col-resize!important;user-select:none!important}
@media (min-width:%(narrow1)dpx){
 html.side-min{--side-w:%(mini)dpx}
 html.side-min .side .brand{justify-content:center;padding:12px 0}
 html.side-min .side .bt,html.side-min .side .grp,html.side-min .side .sys .n,html.side-min .side .sys .s,html.side-min .side .sys .a,
 html.side-min .side .sys .foot,html.side-min .side .theme label,html.side-min .side .theme select{display:none}
 html.side-min .side .theme{padding:8px 0;justify-content:center}
 html.side-min .side .tgl svg{transform:scaleX(-1)}
 html.side-min .side nav{padding:8px 6px}
 html.side-min .side nav a{justify-content:center;padding:10px 0;border-left:0;box-shadow:none}
 html.side-min .side nav a[aria-current=page]{box-shadow:inset 3px 0 0 var(--side-mark)}
 html.side-min .side nav a .lbl{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;clip:rect(0 0 0 0)}
 html.side-min .side .sys{padding:8px 0}
 html.side-min .side .sys li{grid-template-columns:10px auto;justify-content:center;gap:0 5px;padding:4px 0}
 html.side-min .side .sys .i{display:block}
 html.side-min .side .sys .down .i{color:var(--side-down)}
}
@media (max-width:%(narrow)dpx){
 body.app{margin-left:0}
 .side{position:static;width:auto;flex-direction:row;flex-wrap:wrap;align-items:center;overflow:visible;border-right:0;border-bottom:1px solid var(--side-line);gap:2px 6px;padding:4px 8px}
 .side .brand{border:0;padding:4px 6px}.side .bt span,.side .grp,.side nav a small,.side .sys .a,.side .sys .foot,.side .tgl,.side-sep{display:none}
 .side nav{display:flex;flex-wrap:wrap;gap:2px;padding:0}.side nav ul{display:flex;flex-wrap:wrap;gap:2px}
 .side nav a{border-left:0;padding:6px 9px;box-shadow:none}
 .side nav a[aria-current=page]{box-shadow:inset 0 -3px 0 var(--side-mark)}
 .side .sys{margin:0 0 0 auto;border:0;padding:0}.side .sys ul{display:flex;flex-wrap:wrap;gap:0 4px}
 .side .sys li{grid-template-columns:10px auto auto;gap:0 5px;padding:3px 5px}
 .side .theme{border:0;padding:4px 6px}.side .theme label{position:absolute;width:1px;height:1px;margin:-1px;overflow:hidden;clip:rect(0 0 0 0)}
 body.app>header{position:static}
 body.app [id]{scroll-margin-top:8px}
 body.app .wrap{padding:12px 12px 20px}
}
@media print{.side,.side-sep,.skiplink{display:none}body.app{margin-left:0}body.app>header{position:static}}
""" % {"def": SIDE_DEFAULT, "mini": SIDE_MINI, "narrow": NARROW, "narrow1": NARROW + 1, "font": FONT}

# Runs in <head>, before the first paint: no flash of the wrong theme, no jump of the sidebar.
HEAD_JS = """
(function(){var d=document.documentElement,TH=%(themes)s,DEF=%(default)s,MIN=%(min)d,MAX=%(max)d,OFF=%(tz)d*3600000;
 function get(k){try{return window.localStorage.getItem(k);}catch(e){return null;}}
 function set(k,v){try{window.localStorage.setItem(k,String(v));}catch(e){}}
 var t=get('ridb.theme');if(TH.indexOf(t)<0)t=DEF;d.setAttribute('data-theme',t);
 var w=parseInt(get('ridb.side.w'),10);if(!(w>=MIN&&w<=MAX))w=0;if(w)d.style.setProperty('--side-user',w+'px');
 var m=get('ridb.side.min')==='1';if(m)d.classList.add('side-min');
 /* the app's clock: always UTC+7, whatever zone the browser is in */
 function stamp(ms){return new Date((ms==null?Date.now():ms)+OFF).toISOString().slice(0,19).replace('T',' ');}
 window.RIDB={get:get,set:set,theme:t,sideW:w,sideMin:m,tz:%(tzname)s,stamp:stamp,time:function(ms){return stamp(ms).slice(11);}};})();
"""

BODY_JS = """
(function(){var base=%(base)s,d=document.documentElement,R=window.RIDB,MIN=%(min)d,MAX=%(max)d,DEF=%(def)d,MINI=%(mini)d,NARROW=%(narrow)d;
 function $(i){return document.getElementById(i);}
 function esc(s){return String(s==null?'':s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c];});}
 var sep=$('side-sep'),tg=$('side-toggle'),sel=$('theme-sel'),w=R.sideW||DEF,min=R.sideMin;
 /* the sticky page header's height, for anchors and sticky panels (CSS variable --hdr) */
 var hd=document.querySelector('body>header');
 function setHdr(){var h=hd&&getComputedStyle(hd).position==='sticky'?hd.offsetHeight:0;d.style.setProperty('--hdr',h+'px');}
 function changed(){setHdr();try{window.dispatchEvent(new Event('resize'));}catch(e){}}
 setHdr();window.addEventListener('resize',setHdr);window.addEventListener('load',setHdr);
 if(window.ResizeObserver&&hd)new ResizeObserver(setHdr).observe(hd);
 /* ---- width and collapse ---- */
 function aria(){sep.setAttribute('aria-valuenow',min?MINI:w);sep.setAttribute('aria-valuetext',min?'collapsed to icons':w+' pixels');
  tg.setAttribute('aria-expanded',min?'false':'true');var l=min?'Expand navigation':'Collapse navigation to icons';tg.setAttribute('aria-label',l);tg.title=l;}
 function setW(n){w=Math.max(MIN,Math.min(MAX,Math.round(n)));d.style.setProperty('--side-user',w+'px');}
 function setMin(on){min=!!on;d.classList.toggle('side-min',min);}
 function save(){R.set('ridb.side.w',w);R.set('ridb.side.min',min?'1':'0');aria();changed();}
 aria();
 tg.addEventListener('click',function(){setMin(!min);save();});
 var drag=false;
 sep.addEventListener('pointerdown',function(e){if(e.button)return;drag=true;d.classList.add('side-drag');try{sep.setPointerCapture(e.pointerId);}catch(x){}e.preventDefault();});
 sep.addEventListener('pointermove',function(e){if(!drag)return;if(e.clientX<MIN-64){setMin(true);}else{setMin(false);setW(e.clientX);}aria();});
 function end(){if(!drag)return;drag=false;d.classList.remove('side-drag');save();}
 sep.addEventListener('pointerup',end);sep.addEventListener('pointercancel',end);
 sep.addEventListener('dblclick',function(){setMin(false);setW(DEF);save();});
 sep.addEventListener('keydown',function(e){var k=e.key,st=e.shiftKey?48:16;
  if(k==='ArrowLeft'){if(!min){if(w<=MIN)setMin(true);else setW(w-st);}}
  else if(k==='ArrowRight'){if(min)setMin(false);else setW(w+st);}
  else if(k==='Home'){setMin(false);setW(MIN);}else if(k==='End'){setMin(false);setW(MAX);}
  else if(k==='Enter'){setMin(!min);}else return;
  e.preventDefault();save();});
 /* ---- theme ---- */
 sel.value=R.theme;
 sel.addEventListener('change',function(){R.theme=sel.value;d.setAttribute('data-theme',sel.value);R.set('ridb.theme',sel.value);
  try{document.dispatchEvent(new CustomEvent('ridb:theme',{detail:sel.value}));}catch(e){}});
 /* ---- "Find it": one key looked up on each database (GET /api/records/find of the dashboard app) ----
    RIDB.find(element, [{table,key,label}], {owner:'south', note:'...'}) */
 var TARGETS=[['north','north'],['central','central'],['south','south'],['central-view','through central'],['reference','reference']];
 function chip(s){var k=['north','central','south','reference'].indexOf(s)>=0?s:'ink2';return '<span class="stchip" style="background:var(--'+k+')">'+esc(s)+'</span>';}
 R.chip=chip;R.esc=esc;R.base=base;
 R.find=function(el,items,o){o=o||{};var id='f'+Math.random().toString(36).slice(2,8);
  var h='<div class="find-h"><b>Find it</b>'+(items.length>1?'<label class="sr" for="'+id+'">Row to look up</label><select id="'+id+'">'+items.map(function(it,i){return '<option value="'+i+'">'+esc(it.label)+'</option>';}).join('')+'</select>':'<span>'+esc(items[0].label)+'</span>')+
    '<span class="fx">'+esc(o.note||'looked up directly on each database, each over its own connection')+'</span></div>'+
    '<div class="find-b" role="group" aria-label="Where to look">'+TARGETS.map(function(t){return '<button type="button" data-on="'+t[0]+'">'+(t[0]==='central-view'?'':'<i style="background:var(--'+t[0]+')" aria-hidden="true"></i>')+esc(t[1])+'</button>';}).join('')+
    '<button type="button" class="all" data-on="*">Check all</button></div><div class="find-g" aria-live="polite"></div>';
  el.className='find';el.innerHTML=h;var grid=el.querySelector('.find-g'),sel=el.querySelector('select'),cards={},cur=null;
  function item(){return items[sel?+sel.value:0];}
  if(sel)sel.addEventListener('change',function(){grid.innerHTML='';cards={};});
  function card(on){var k=item().table+':'+item().key+':'+on;if(cur!==item()){cur=item();}
   if(!cards[k]){cards[k]=document.createElement('div');cards[k].className='find-c';grid.appendChild(cards[k]);}return cards[k];}
  function run(on){var it=item(),c=card(on);c.className='find-c';c.innerHTML='<div class="w">'+esc(on)+'</div><div class="n">looking…</div>';
   return fetch(base+'/api/records/find?table='+encodeURIComponent(it.table)+'&key='+encodeURIComponent(it.key)+'&on='+encodeURIComponent(on),{cache:'no-store'})
    .then(function(r){return r.json();}).then(function(j){
     var w='<div class="w">'+(on==='central-view'?'<b>through central</b>':'')+(j.station?chip(j.station)+' machine '+esc(j.machine)+' · '+esc(j.address):esc(on))+(o.owner&&o.owner===on?' <b>· the owning station</b>':'')+'</div>';
     if(!j.ok){c.className='find-c err';c.innerHTML=w+'<div class="n">✕ '+esc(j.failed?j.failed+' failed':'no answer')+'</div><div>'+esc(j.error)+'</div>';return;}
     var n=j.row_count,hit=n>0;c.className='find-c'+(hit?' hit':'');
     var b=w+'<div class="n">'+(hit?'✓ '+n+' row'+(n>1?'s':'')+(on==='central-view'?' · stored_on = '+esc((j.stored_on||[]).join(', ')):on==='reference'?' in the reference copy':' · it is stored here'):'0 rows · not on '+esc(on==='central-view'?'any station':on))+'</div><code>'+esc(j.sql)+'</code>';
     if(hit){b+='<dl>'+j.columns.map(function(col,i){return '<dt>'+esc(col)+'</dt><dd>'+esc(j.rows[0][i])+'</dd>';}).join('')+'</dl>';}
     if(j.detail_tables){b+='<div class="how">detail tables, rows with this claim_id: '+j.detail_tables.map(function(t){return esc(t.table)+' <b>'+t.row_count+'</b>';}).join(' · ')+'</div>';}
     b+='<div class="how">'+esc(j.how)+' · '+j.ms+' ms</div>';c.innerHTML=b;
    }).catch(function(e){c.className='find-c err';c.innerHTML='<div class="w">'+esc(on)+'</div><div class="n">✕ no answer</div><div>the dashboard app did not answer ('+esc(e)+')</div>';});}
  el.querySelectorAll('.find-b button').forEach(function(b){b.addEventListener('click',function(){var on=b.getAttribute('data-on');
   if(on==='*'){b.disabled=true;Promise.all(TARGETS.map(function(t){return run(t[0]);})).then(function(){b.disabled=false;});}else run(on);});});
  return {all:function(){el.querySelector('button.all').click();},run:run};};
 /* ---- live database list (GET /api/state of the dashboard app, every 2 s) ---- */
 var box=$('side-sys'),foot=$('side-foot'),lastH='',lastF='';
 function put(h,f){if(h!==lastH){box.innerHTML=h;lastH=h;}if(f!==lastF){foot.textContent=f;lastF=f;}}
 function tick(){fetch(base+'/api/state',{cache:'no-store'}).then(function(r){return r.json();}).then(function(j){
   var h='',down=[];j.order.forEach(function(s){var v=j.tiles[s];if(!v)return;var st=v.state==='up'?'up':v.state==='down'?'down':'unknown';
    if(st!=='up')down.push(s);
    h+='<li class="'+st+'" title="'+esc(s+': '+st+' · machine '+v.machine+' · '+v.address+(v.error?' · '+v.error:''))+'"><i class="g" aria-hidden="true"></i>'+
       '<span class="n">'+esc(s)+'</span><span class="i" aria-hidden="true">'+esc(s.charAt(0).toUpperCase())+'</span><span class="s">'+(st==='unknown'?'…':st)+'</span>'+
       '<span class="a">'+esc(v.machine)+' · '+esc(v.address)+'</span></li>';});
   put(h,(down.length?down.length+' of '+j.order.length+' not reachable':'all '+j.order.length+' reachable')+' · '+(j.at||R.stamp())+' '+R.tz);
   try{document.dispatchEvent(new CustomEvent('ridb:state',{detail:j}));}catch(e){}
  }).catch(function(){put('<li class="down" title="the dashboard app does not answer"><i class="g" aria-hidden="true"></i><span class="n">dashboard app</span>'+
   '<span class="i" aria-hidden="true">!</span><span class="s">no answer</span><span class="a">'+esc(base||location.host)+'</span></li>',
   'state unknown · '+R.stamp()+' '+R.tz);});}
 tick();setInterval(tick,2000);})();
"""


def sidebar(active, base=""):
    b = html.escape(base)
    out = ['<a class="skiplink" href="#main">Skip to content</a>',
           '<aside class="side" id="side" aria-label="Application">',
           '<div class="brand"><span class="logo" role="img" aria-label="Regional Insurance DB logo">%s</span>' % ICON,
           '<div class="bt"><b>Regional Insurance DB</b><span>3 stations · central coordinates</span></div></div>',
           '<nav aria-label="Main">']
    for i, (group, items) in enumerate(NAV):
        out.append('<p class="grp" id="nav-g%d">%s</p><ul aria-labelledby="nav-g%d">' % (i, html.escape(group), i))
        for key, path, label, hint, icon in items:
            cur = ' aria-current="page"' if key == active else ""
            out.append('<li><a href="%s%s"%s title="%s"><svg viewBox="0 0 20 20" aria-hidden="true"><path d="%s"/></svg>'
                       '<span class="lbl">%s<small>%s</small></span></a></li>'
                       % (b, path, cur, html.escape("%s: %s" % (label, hint)), icon, html.escape(label), html.escape(hint)))
        out.append("</ul>")
    out.append('</nav><div class="sys"><p class="grp" id="side-db">Databases</p>'
               '<ul id="side-sys" aria-labelledby="side-db"><li class="unknown"><i class="g" aria-hidden="true"></i><span class="n">…</span></li></ul>'
               '<p class="foot" id="side-foot"></p></div>')
    out.append('<div class="theme"><label for="theme-sel">Theme</label><select id="theme-sel">%s</select>'
               '<button type="button" class="tgl" id="side-toggle" aria-controls="side" aria-expanded="true" aria-label="Collapse navigation to icons">'
               '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 4h14v12H3zM8 4v12M14 8l-2 2 2 2"/></svg></button></div></aside>'
               % "".join('<option value="%s"%s>%s</option>' % (k, " selected" if k == DEFAULT_THEME else "", html.escape(lbl))
                         for k, lbl, _s, _b in THEMES))
    out.append('<div class="side-sep" id="side-sep" role="separator" aria-orientation="vertical" aria-controls="side" tabindex="0" '
               'aria-label="Resize navigation (arrow keys; Enter collapses)" aria-valuemin="%d" aria-valuemax="%d" aria-valuenow="%d" '
               'title="Drag to resize · double-click to reset"></div>' % (SIDE_MINI, SIDE_MAX, SIDE_DEFAULT))
    return "".join(out)


def wrap(page, active, base=""):
    """Return `page` (a complete HTML document) inside the app shell. `base` is "" when the
    page is served by the dashboard app, else the dashboard app's URL without a trailing /."""
    base = base.rstrip("/")
    head_js = HEAD_JS % {"themes": json.dumps([t[0] for t in THEMES]), "default": json.dumps(DEFAULT_THEME),
                         "min": SIDE_MIN, "max": SIDE_MAX, "tz": clock.TZ_HOURS, "tzname": json.dumps(clock.TZ_NAME)}
    body_js = BODY_JS % {"base": json.dumps(base), "min": SIDE_MIN, "max": SIDE_MAX, "def": SIDE_DEFAULT,
                         "mini": SIDE_MINI, "narrow": NARROW}
    page = page.replace("<html lang=\"en\">", '<html lang="en" data-theme="%s">' % DEFAULT_THEME, 1)
    page = page.replace("</head>", "%s<script>%s</script><style>%s\n%s</style></head>"
                        % (FAVICON_LINK, head_js, themes_css(), CSS), 1)
    page = page.replace("<body>", '<body class="app">' + sidebar(active, base), 1)
    page = page.replace("</body>", "<script>%s</script></body>" % body_js, 1)
    return page
