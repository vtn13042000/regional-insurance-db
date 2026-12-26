# Render the SVGs in this folder to PNG with headless Chromium (needs Playwright; not part of the build).
# e.g. docker run --rm -v "$PWD":/w mcr.microsoft.com/playwright/python:v1.49.1-noble sh -c "pip install -q playwright==1.49.1 && python /w/render_png.py"
import re, sys
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    b = p.chromium.launch()
    for name in sys.argv[1:] or ("before_centralized", "after_three_stations"):
        svg = open(f"/w/{name}.svg", encoding="utf-8").read()
        w, h = map(int, re.search(r'width="(\d+)" height="(\d+)"', svg).groups())
        pg = b.new_page(viewport={"width": w, "height": h}, device_scale_factor=2)
        pg.set_content(f'<html><body style="margin:0">{svg}</body></html>')
        pg.screenshot(path=f"/w/{name}.png", clip={"x": 0, "y": 0, "width": w, "height": h})
        print("rendered", name, w, h)
    b.close()
