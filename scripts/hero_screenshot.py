"""The landing page's whole-product picture: the public demo page as a visitor sees it.

Run: PYTHONPATH=tests uv run python scripts/hero_screenshot.py

It starts the app on a free port, opens `/demo` in Chromium (the browser the browser tests use) in
a window 720 wide in the light theme, scrolled to Figure 2.11 and just tall enough to end after the
paragraph that follows equation 2.4 (the equation at the top of the landing page), so no line is
cut, and writes the window to `web/static/hero/product.png` at two pixels per CSS pixel, in 256
colors (half the bytes). Nothing is cropped or edited afterwards: the file is the window. The demo
is OpenStax Physics 2.3 (CC BY 4.0), converted by this tool, so the picture holds no private file.
The app never runs this; the committed file is what the landing page serves. Take it again when the
demo page or the student page's look changes.
"""

from __future__ import annotations

import tempfile
import threading
from pathlib import Path

import uvicorn
from PIL import Image
from playwright.sync_api import sync_playwright

from fixtures.web.support import WebEnv
from test_web_browser import free_port

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src" / "readablestem" / "web" / "static" / "hero" / "product.png"
WIDTH = 720
EDGE = 24  # the space left above the figure and below the last paragraph
SCALE = 2  # `routes.pages._hero` shows the picture at half its pixels


def main() -> None:
    env = WebEnv(Path(tempfile.mkdtemp()))
    port = free_port()
    server = uvicorn.Server(
        uvicorn.Config(env.app, host="127.0.0.1", port=port, log_level="error", lifespan="on")
    )
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        pass
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(
            viewport={"width": WIDTH, "height": 900},
            device_scale_factor=SCALE,
            color_scheme="light",
            reduced_motion="reduce",
        )
        page.goto(f"http://127.0.0.1:{port}/demo")
        page.wait_for_load_state("networkidle")
        top, bottom = page.evaluate(
            "() => { const e = [...document.querySelectorAll('.equation-labelled')]"
            ".find(e => e.querySelector('.equation-label').textContent.trim().endsWith('2.4'));"
            "let f = e; while (f.tagName !== 'FIGURE') f = f.previousElementSibling;"
            "return [f.getBoundingClientRect().top + scrollY,"
            " e.nextElementSibling.getBoundingClientRect().bottom + scrollY]; }"
        )
        page.set_viewport_size({"width": WIDTH, "height": round(bottom - top) + 2 * EDGE})
        page.evaluate("y => window.scrollTo(0, y)", top - EDGE)
        page.screenshot(path=str(OUT), full_page=False)
        browser.close()
    with Image.open(OUT) as shot:
        shot.convert("RGB").quantize(256, dither=Image.Dither.NONE).save(OUT, optimize=True)
    server.should_exit = True
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
