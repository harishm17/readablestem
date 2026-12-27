"""Draw every icon of the site from one SVG (no model, no network, nothing downloaded).

Run: uv run python scripts/brand_icons.py          (writes the files below)
     uv run python scripts/brand_icons.py --check  (exits 1 when a committed file differs)

The mark is the header's: an outlined page with a fraction. It is drawn once, in the
accent color, in `web/static/icon.svg` (the SVG icon; the file also carries the dark-mode accent).
The script renders that file with PyMuPDF and writes, into `web/static/`:

- `favicon.ico`: 16, 32 and 48 px, the mark on white for tabs without theme support;
- `icon-192.png`, `icon-512.png` (the web manifest) and `apple-touch-icon.png` (180 px): the mark
  on the page background, opaque (iOS fills a transparent ground with black);
- `social-card.png`: 1200 by 630, the mark, the name and the equation block, set in the site's own
  fonts (Source Sans 3, Source Serif 4 and Latin Modern Math).

Colors come from `static/tokens.css` (the light values), so a token change and a rerun keep the
files in step; the script refuses to run when the SVG's color is not the `--accent` token.
After a change to the mark or the card, run it and commit its output. The
header's inline glyph (`base.html`, `500.html`, `503.html`) is the same
shapes as `icon.svg`, in the text color.
"""

from __future__ import annotations

import argparse
import io
import re
import struct
import sys
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "src" / "readablestem" / "web" / "static"
FONTS = STATIC / "vendor" / "fonts"
SANS = FONTS / "source-sans-3-5.3.1-latin-{weight}.woff2"
SERIF = FONTS / "source-serif-4-5.3.1-latin-600.woff2"
MATH = ROOT / "scripts" / "assets" / "latinmodern-math.otf"

ICO_SIZES = (16, 32, 48)
TOUCH = {"apple-touch-icon.png": 180, "icon-192.png": 192, "icon-512.png": 512}
MARK_SHARE = 0.62  # the mark's width as a share of an opaque icon (room for a round mask)
CARD = (1200, 630)


def tokens() -> dict[str, str]:
    """The light-mode custom properties of `tokens.css` (the first `:root` block)."""
    css = (STATIC / "tokens.css").read_text(encoding="utf-8")
    root = css[css.index(":root {") :]
    root = root[: root.index("\n}")]
    return dict(re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", root))


def rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def render_mark(side: int, paper: str | None = None) -> Image.Image:
    """Keep the corners transparent. Only the ICO needs its own paper on a dark tab."""
    svg = (STATIC / "icon.svg").read_text(encoding="utf-8")
    if paper:
        svg = svg.replace("<rect ", f'<rect fill="{paper}" ')
    page = pymupdf.open(stream=svg.encode(), filetype="svg")[0]
    scale = pymupdf.Matrix(side / page.rect.width, side / page.rect.height)
    pixmap = page.get_pixmap(matrix=scale, alpha=True)
    return Image.open(io.BytesIO(pixmap.tobytes("png"))).convert("RGBA")


def png(image: Image.Image) -> bytes:
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    return out.getvalue()


def ico(paper: str) -> bytes:
    """An ICO holding one PNG frame per size, each drawn from the SVG at that size (Pillow's own
    writer scales one image down, which blurs the 16 px frame)."""
    frames = [png(render_mark(size, paper)) for size in ICO_SIZES]
    header = struct.pack("<HHH", 0, 1, len(frames))
    offset = len(header) + 16 * len(frames)
    entries = b""
    for size, data in zip(ICO_SIZES, frames, strict=True):
        entries += struct.pack("<BBBBHHII", size, size, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    return header + entries + b"".join(frames)


def touch_icon(side: int, ground: str) -> Image.Image:
    image = Image.new("RGBA", (side, side), (*rgb(ground), 255))
    mark = render_mark(round(side * MARK_SHARE))
    offset = (side - mark.width) // 2
    image.alpha_composite(mark, (offset, offset))
    return image.convert("RGB")


def font(weight: int, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(Path(str(SANS).format(weight=weight))), size)


def social_card(color: dict[str, str]) -> Image.Image:
    """Line up the bar of the landing page fraction with the word students hear."""
    ink, muted = rgb(color["--ink"]), rgb(color["--ink-muted"])
    accent, rule = rgb(color["--accent"]), rgb(color["--border-subtle"])
    image = Image.new("RGB", CARD, rgb(color["--bg"]))
    draw = ImageDraw.Draw(image)

    left = 72
    mark = render_mark(68)
    image.paste(mark, (left, 58), mark)
    draw.text((160, 91), "ReadableSTEM", font=font(700, 68), fill=ink, anchor="lm")
    draw.text(
        (left, 191),
        "Turn PDFs into web pages with spoken equations.",
        font=ImageFont.truetype(str(SERIF), 44),
        fill=ink,
        anchor="lm",
    )

    pdf, speech = 310, CARD[0] - 310
    for x, label in ((pdf, "In the PDF"), (speech, "What students hear")):
        half = pdf - left
        draw.line((x - half, 256, x + half, 256), fill=rule, width=3)
        draw.text((x, 300), label, font=font(700, 34), fill=muted, anchor="mm")

    # Equation 2.4 in the demo. Bold upright d and italic t match the original.
    math = ImageFont.truetype(str(MATH), 108)
    bar, reach = 453, 86
    draw.text((pdf, bar - 19), "Δ\U0001d41d", font=math, fill=ink, anchor="ms")
    draw.line((pdf - reach, bar, pdf + reach, bar), fill=accent, width=7)
    draw.text((pdf, bar + 97), "Δ\U0001d461", font=math, fill=ink, anchor="ms")

    voice = ImageFont.truetype(str(SERIF), 54)
    draw.rectangle((speech - reach, bar - 28, speech + reach, bar + 29), fill=accent)
    draw.text((speech, bar - 75), "cap delta bold d", font=voice, fill=ink, anchor="mm")
    draw.text((speech, bar - 3), "over", font=voice, fill=rgb(color["--on-accent"]), anchor="mm")
    draw.text((speech, bar + 69), "cap delta t", font=voice, fill=ink, anchor="mm")
    return image


def build() -> dict[str, bytes]:
    """File name (under `web/static/`) → the bytes the script writes."""
    color = tokens()
    svg = (STATIC / "icon.svg").read_text(encoding="utf-8")
    if color["--accent"] not in svg:
        sys.exit(f"icon.svg does not use the --accent token {color['--accent']}")
    files = {"favicon.ico": ico(color["--bg"]), "social-card.png": png(social_card(color))}
    for name, side in TOUCH.items():
        files[name] = png(touch_icon(side, color["--bg"]))
    return files


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--check", action="store_true", help="compare, write nothing")
    args = parser.parse_args()
    differing = []
    for name, data in build().items():
        path = STATIC / name
        if args.check:
            if not path.exists() or path.read_bytes() != data:
                differing.append(name)
        else:
            path.write_bytes(data)
            print(f"wrote {path.relative_to(ROOT)} ({len(data)} bytes)")
    if differing:
        sys.exit("differs from the script's output: " + ", ".join(differing))


if __name__ == "__main__":
    main()
