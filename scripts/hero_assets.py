"""Build the landing page's evidence from the stored demo (no model, no network).

Run: uv run python scripts/hero_assets.py            (pictures and readings)
     uv run --with fonttools --with brotli python scripts/hero_assets.py --font
                                                       (also the maths-font subset)

The page shows three pieces of the demo, OpenStax Physics 2.3 (CC BY 4.0), with what a screen
reader says for each from the PDF and from the web page (`web/script_table.py`), and one equation
as the review screen would ask about it. It writes:

- `hero/hero.json`: the rows, the example question's equation, and the font's SHA-256;
- `hero/figure.png`, `hero/heading.png`, `hero/equation.png`: cut from the PDF at two pixels to
  the CSS pixel they are shown at. The boxes are those of the stored result, so no coordinates
  are written here;
- `vendor/fonts/<FONT_NAME>` (with `--font`): Latin Modern Math cut down to the glyphs of the two
  equations and renamed, as the GUST Font License asks for a derived font.

Run it again after a change to the demo, and commit the files it writes. The committed files are
what the site serves; the app never runs this.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from io import BytesIO
from pathlib import Path

import pymupdf
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "src" / "readablestem" / "web"
DEMO = WEB / "demo"
OUT = WEB / "static" / "hero"
FONT_DIR = WEB / "static" / "vendor" / "fonts"
FONT_SOURCE = ROOT / "scripts" / "assets" / "latinmodern-math.otf"
FONT_NAME = "lm-math-hero-2-1.959.woff2"  # the files are immutable: a new glyph set, a new name

# The pieces, by their id in the stored result.
EQUATION, EQUATION_PART = "p8-e16", "2000"  # the fraction of equation 2.8 with this number in it
FIGURE, HEADING = "p3-e1", "p3-e13"
EXAMPLE = "p3-e9"  # equation 2.4

sys.path.insert(0, str(ROOT / "src"))


def picture(page: pymupdf.Page, box: pymupdf.Rect, name: str, width: int, alt: str) -> dict:
    """Write the box of the page as `hero/<name>`, to be shown `width` CSS pixels wide."""
    scale = 2 * width / box.width
    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=box, alpha=False)
    # 128 colors are enough for print and one graph, at half the bytes.
    image = Image.open(BytesIO(pixmap.tobytes("png"))).convert("RGB").quantize(128)
    image.save(OUT / name, optimize=True)
    return {
        "src": f"hero/{name}",
        "width": round(pixmap.width / 2),
        "height": round(pixmap.height / 2),
        "alt": alt,
    }


def fraction_lines(page: pymupdf.Page, box: pymupdf.Rect) -> list[str]:
    """The text the PDF stores for the fraction, its two lines apart."""
    lines = [" ".join(ln.split()) for ln in page.get_text("text", clip=box).splitlines()]
    start = next(i for i, ln in enumerate(lines) if ln.startswith(EQUATION_PART))
    return lines[start : start + 2]


def build() -> dict:
    from readablestem.core.types import DocumentResult
    from readablestem.pipeline.speech import mathml_to_speech
    from readablestem.web.script_table import heading_parts, headings_note, points_note, said_parts
    from readablestem.web.speech_diff import read_text_layer

    stored = json.loads((DEMO / "report.json").read_text(encoding="utf-8"))["result"]
    result = DocumentResult.model_validate({**stored, "html": ""})
    pdf = pymupdf.open(DEMO / "source.pdf")

    def item(element_id: str):
        element = next(e for e in result.elements if e.id == element_id)
        return element, result.fix_for(element_id), pdf[element.page], pymupdf.Rect(element.bbox)

    element, fix, page, box = item(EQUATION)
    part = next(
        found
        for found in re.findall(r"<mfrac>.*?</mfrac>", fix.equation.mathml)
        if EQUATION_PART in found
    )
    fraction = f'<math display="block">{part}</math>'
    equation = {
        "label": f"Part of equation {element.equation_label}, page {element.page + 1}",
        "mathml": fraction,
        "pdf": [read_text_layer(line) for line in fraction_lines(page, box)],
        "web": said_parts(mathml_to_speech(fraction)),
        "note": "",
    }

    element, fix, page, box = item(FIGURE)
    number = re.match(r"Figure [\d.]+", element.caption or "")
    assert number, "the figure has a printed number"
    # The picture itself, without the paper round it.
    drawn = next(pymupdf.Rect(i["bbox"]) for i in page.get_image_info() if box.contains(i["bbox"]))
    figure = {
        "label": f"{number[0]}, page {element.page + 1}",
        "picture": picture(page, drawn, "figure.png", 288, f"{number[0]} as printed: a graph."),
        "pdf": ["Nothing. The picture has no description."],
        "web": [(fix.figure.alt, False)],
        "note": points_note(fix.figure.data_table),
    }

    element, fix, page, box = item(HEADING)
    heading = {
        "label": f"A heading, page {element.page + 1}",
        "picture": picture(page, box, "heading.png", 220, "The heading as printed."),
        "pdf": [element.text],
        "web": heading_parts(fix.heading),
        "note": headings_note(result),
    }

    element, fix, page, box = item(EXAMPLE)
    # The fraction alone: without its number and the lines of text above and below it.
    ink = pymupdf.Rect()
    for word in page.get_text("words", clip=box):
        if word[4].startswith("Δ"):
            ink |= pymupdf.Rect(word[:4])
    ink += (-2, 1, 3, -1)
    example = {
        "mathml": fix.equation.mathml,
        "speech": fix.equation.speech,
        "picture": picture(page, ink, "equation.png", 76, "The equation as printed."),
    }
    printed = html.unescape(re.sub(r"<[^>]+>", "", fraction + example["mathml"]))
    font = FONT_DIR / FONT_NAME
    return {
        "source": f"{result.title}, OpenStax Physics, CC BY 4.0",
        "rows": [equation, figure, heading],
        "example": example,
        "glyphs": sorted({ord(c) for c in printed}),
        "font": FONT_NAME,
        "font_sha256": hashlib.sha256(font.read_bytes()).hexdigest() if font.exists() else "",
    }


def build_font(glyphs: list[int]) -> bytes:
    """Latin Modern Math cut down to `glyphs`, renamed (the GUST Font License asks that a
    derived font not keep the name), as WOFF2. Needs fonttools and brotli."""
    from fontTools import subset
    from fontTools.ttLib import TTFont

    options = subset.Options()
    options.layout_features = ["*"]
    options.flavor = "woff2"
    options.notdef_outline = True
    options.name_IDs = ["*"]
    font = TTFont(FONT_SOURCE, recalcTimestamp=False)
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=glyphs)
    subsetter.subset(font)
    for record in font["name"].names:
        if record.nameID in (1, 4, 16):
            record.string = "LM Math Hero"
        elif record.nameID == 6:
            record.string = "LMMathHero"
    font.flavor = "woff2"
    buffer = BytesIO()
    font.save(buffer)
    return buffer.getvalue()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--font", action="store_true", help="also write the maths-font subset")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    data = build()
    if args.font:
        packed = build_font(data["glyphs"])
        (FONT_DIR / FONT_NAME).write_bytes(packed)
        data["font_sha256"] = hashlib.sha256(packed).hexdigest()
    (OUT / "hero.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    for row in data["rows"]:
        print(row["label"], "|", " ... ".join(row["pdf"]), "|", " ".join(w for w, _ in row["web"]))


if __name__ == "__main__":
    main()
