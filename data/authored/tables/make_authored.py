"""Rebuild the PDFs of the authored HTML table documents.

Usage (from the project root; needs the `browser` group and Chromium):

    uv run python data/authored/tables/make_authored.py [maths-and-headers] [slides]

- `maths-and-headers/`: a lab handout with maths in header cells, a two-level header,
  row headers, a table split across two pages with its header repeated, and a layout
  table (a form to fill in).
- `slides/`: two 16:9 slides with tables in PowerPoint's default table style (a filled
  header row, banded rows, white lines, no rules), one with row headers.

Each HTML file is printed by headless Chromium at the page size its CSS asks for, like
the layout fixtures. The other folders (`tablebench-*`, `handout-*`) were built during the PDF
research of 2026-10-08/09 (README.md) and are not rebuilt here.

Fonts come from the machine that prints, so re-printing elsewhere can move text a little.
Commit a regenerated PDF only after the tests that read it pass.
"""

from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXED_DATE = "D:20261009000000Z"  # so a re-print only differs where the content does
DOCUMENTS = {"maths-and-headers": "maths_and_headers", "slides": "slides"}


def print_html(source: str) -> bytes:
    """Chromium's PDF of `source`, at the page size of its CSS @page rule."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        try:
            context = browser.new_context(java_script_enabled=False, offline=True)
            page = context.new_page()
            page.set_content(source, wait_until="load")
            page.emulate_media(media="print")
            return page.pdf(prefer_css_page_size=True, print_background=True, tagged=False)
        finally:
            browser.close()


def _fix_date(pdf: bytes) -> bytes:
    import pymupdf

    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        meta = dict(doc.metadata or {})
        meta.update(creationDate=FIXED_DATE, modDate=FIXED_DATE)
        doc.set_metadata(meta)
        return doc.tobytes(garbage=3, deflate=True)


def build(name: str) -> None:
    folder = HERE / name
    stem = DOCUMENTS[name]
    source = (folder / f"{stem}.html").read_text(encoding="utf-8")
    pdf = _fix_date(print_html(source))
    (folder / f"{stem}.pdf").write_bytes(pdf)
    print(f"wrote {name}/{stem}.pdf")


def main(argv: list[str]) -> int:
    for name in argv or list(DOCUMENTS):
        build(name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
