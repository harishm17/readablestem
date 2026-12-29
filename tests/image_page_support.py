"""Shared builders for the image page tests: a page as the page reader writes it, and scans."""

from __future__ import annotations

import io

import pymupdf
from PIL import Image, ImageDraw

# A page of notes as the page reader writes it: a heading, maths in a line and set apart, a word it
# is not sure of, a table and a figure.
NOTES_PAGE = (
    "<h1>Motion in one dimension</h1>"
    "<p>Speed is \\(v\\) over time.</p>"
    "<p>\\[v = \\frac{d}{t} \\tag{1}\\]</p>"
    '<p>Mass is <mark class="unsure" data-alt="3|8">5</mark> kg.</p>'
    '<table class="data"><caption>Table 1 Speeds</caption>'
    "<thead><tr><th>Time (s)</th><th>Distance (m)</th></tr></thead>"
    "<tbody><tr><td>1</td><td>5</td></tr></tbody></table>"
    '<figure data-role="diagram" data-src="box:169,1201,1519,1529">'
    '<p class="summary">A cart on a ramp.</p></figure>'
)


def png_of(boxes: list[tuple[int, int, int, int]] | None = None) -> bytes:
    """A white 600 x 800 page with a dark bar at each box (pixels)."""
    image = Image.new("RGB", (600, 800), "white")
    draw = ImageDraw.Draw(image)
    for box in boxes or []:
        draw.rectangle(box, fill=(20, 20, 20))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def scan_pdf(pages: int = 1, typed_first: bool = False) -> bytes:
    """Pages that are a picture of a page and nothing else; optionally a typed page first."""
    out = pymupdf.open()
    if typed_first:
        page = out.new_page(width=612, height=792)
        for line in range(8):
            page.insert_text((72, 100 + 30 * line), f"A typed line number {line}.", fontsize=12)
    for number in range(pages):
        drawn = pymupdf.open()
        sheet = drawn.new_page(width=612, height=792)
        for line in range(10):
            sheet.insert_text((72, 100 + 30 * line), f"Scanned {line} on {number}", fontsize=14)
        picture = sheet.get_pixmap(dpi=120).tobytes("jpg")
        page = out.new_page(width=612, height=792)
        page.insert_image(page.rect, stream=picture)
    return out.tobytes()
