"""Nothing painted on a page is dropped without a decision (the silent-loss sweep of
2026-10-12, docs/layout.md "The safety net"): every drawing, picture or hand mark ends up
in an element (a figure, a table, an equation, a handwriting region) or its page keeps
its image with a decision. Each case is rebuilt here from the sweep's generator, small.
Controls check that born-digital structure (boxes round text, rules, a running footer, a
plain background) still adds nothing."""

from __future__ import annotations

import math
import random

import pymupdf
import pytest

from fixtures.handwriting.make_fixtures import (
    STAMP,
    scan_png,
)
from readablestem.core.types import Kind
from readablestem.pipeline import layout, page_reader, page_type
from readablestem.pipeline.layout import access
from readablestem.web import pdf_probe

LETTER = (612.0, 792.0)
A4 = (595.28, 841.89)
SLIDE = (720.0, 405.0)
PARAS = [
    "Displacement is the change in position of an object. It has a direction as well as a "
    "size, so it is a vector. Distance is how far the object travels along its path.",
    "Average velocity is displacement divided by the time it takes. Speed is the size of "
    "the velocity. A car that drives 30 m east in 3 s has an average velocity of 10 m/s.",
    "Acceleration is the rate of change of velocity. When the velocity of an object does "
    "not change, its acceleration is zero, even if it moves very fast.",
    "Momentum is mass times velocity. In a closed system the total momentum stays the same "
    "before and after a collision, whatever happens to the kinetic energy.",
]


# --------------------------------------------------------------------------- builders


def _page(doc: pymupdf.Document, size=LETTER) -> pymupdf.Page:
    return doc.new_page(width=size[0], height=size[1])


def _title(page: pymupdf.Page, text: str, at=(72, 72), size=18.0, colour=(0, 0, 0)) -> None:
    page.insert_text(at, text, fontsize=size, fontname="hebo", color=colour)


def _paragraphs(page: pymupdf.Page, top=100.0, n=3, x1=540.0) -> float:
    y = top
    for i in range(n):
        rect = pymupdf.Rect(72, y, x1, y + 200)
        left = page.insert_textbox(rect, PARAS[i % len(PARAS)], fontsize=11)
        y += 200 - left + 12
    return y


def _line(shape, p, q, colour=(0, 0, 0), width=1.0) -> None:
    shape.draw_line(p, q)
    shape.finish(color=colour, width=width)


def _photo(w: int, h: int, seed: int = 5) -> pymupdf.Pixmap:
    rng = random.Random(seed)
    data = bytearray(w * h * 3)
    blobs = [(rng.uniform(0, w), rng.uniform(0, h), rng.uniform(w / 8, w / 3),
              [rng.randint(30, 220) for _ in range(3)]) for _ in range(6)]  # fmt: skip
    for y in range(h):
        for x in range(w):
            r, g, b = 120 + 80 * y // h, 150, 200 - 100 * x // w
            for bx, by, br, col in blobs:
                if (x - bx) ** 2 + (y - by) ** 2 < br * br:
                    r, g, b = col
            i = 3 * (y * w + x)
            data[i : i + 3] = bytes((r, g, b))
    return pymupdf.Pixmap(pymupdf.csRGB, w, h, bytes(data), False)


def _step_plot(page, r: pymupdf.Rect) -> None:
    """Axes and a staircase, every piece its own horizontal or vertical line."""
    shape = page.new_shape()
    lines = [((r.x0, r.y1), (r.x1, r.y1)), ((r.x0, r.y1), (r.x0, r.y0))]
    y = r.y1 - 5
    for i in range(6):
        x0, x1 = r.x0 + i * r.width / 6, r.x0 + (i + 1) * r.width / 6
        y_next = r.y1 - (i + 1) * (r.height - 10) / 6
        lines += [((x0, y), (x1, y)), ((x1, y), (x1, y_next))]
        y = y_next
    for p, q in lines:
        _line(shape, p, q, colour=(0, 0, 0.6))
    shape.commit()


# --------------------------------------------------------------------------- helpers


def _held(out: layout.Layout, page: int, box, kinds=(Kind.FIGURE,)) -> bool:
    """The middle of `box` is inside an element of one of `kinds` on `page`, or the page
    keeps its image."""
    if page in out.kept_pages:
        return True
    cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
    return any(
        e.page == page and e.kind in kinds and e.bbox[0] - 2 <= cx <= e.bbox[2] + 2
        and e.bbox[1] - 2 <= cy <= e.bbox[3] + 2
        for e in out.elements
    )  # fmt: skip


def _figures(out: layout.Layout, page: int = 0) -> list:
    return [
        e
        for e in out.elements
        if e.page == page
        and e.kind is Kind.FIGURE
        and page_type.HANDWRITING_REGION not in e.reasons
    ]


def _text(out: layout.Layout) -> str:
    return " ".join(e.text or "" for e in out.elements)


# --------------------------------------------------------------------------- diagrams


@pytest.mark.parametrize("little_text", [False, True])
def test_a_step_plot_drawn_in_separate_lines_is_a_figure(little_text):
    doc = pymupdf.open()
    page = _page(doc)
    if little_text:
        _title(page, "Energy levels")
    else:
        _title(page, "Quantised energy levels")
        _paragraphs(page, n=2)
    _step_plot(page, pymupdf.Rect(150, 211, 400, 371))
    out = layout.analyze(doc.tobytes())
    assert _held(out, 0, (150, 211, 400, 371))
    assert _figures(out) or out.kept_pages == {0: "unread_page"}


# --------------------------------------------------------------------------- band, dark


def test_a_logo_repeated_in_the_footer_of_title_slides_keeps_no_page():
    # Control: a small vector logo in the footer band of every slide, slides with a short
    # title only. It repeats, so it is the template's, not a note.
    doc = pymupdf.open()
    for n in range(4):
        page = _page(doc, SLIDE)
        _title(page, f"Part {n + 1}", at=(40, 200), size=28)
        shape = page.new_shape()
        shape.draw_circle((690, 390), 6)
        shape.finish(color=(0.2, 0.3, 0.6), fill=(0.2, 0.3, 0.6))
        shape.draw_polyline([(672, 384), (678, 396), (684, 384)])
        shape.finish(color=(0.2, 0.3, 0.6), width=1.2, closePath=False)
        shape.commit()
    out = layout.analyze(doc.tobytes())
    assert out.kept_pages == {}


def test_white_drawings_on_a_dark_slide_are_seen():
    doc = pymupdf.open()
    page = _page(doc, SLIDE)
    shape = page.new_shape()
    shape.draw_rect(page.rect)
    shape.finish(fill=(0.05, 0.08, 0.2), color=None)
    shape.commit()
    _title(page, "Forces on a block on a slope", at=(40, 50), size=26, colour=(1, 1, 1))
    page.insert_textbox(pymupdf.Rect(40, 80, 330, 200), PARAS[0], fontsize=12, color=(1, 1, 1))
    shape = page.new_shape()
    shape.draw_polyline([(380, 330), (680, 330), (680, 150), (380, 330)])
    shape.finish(color=(1, 1, 1), width=2, closePath=True)
    shape.draw_rect(pymupdf.Rect(520, 205, 570, 245))
    shape.finish(color=(1, 1, 1), width=2)
    shape.commit()
    out = layout.analyze(doc.tobytes())
    assert _held(out, 0, (380, 150, 680, 330))
    assert _figures(out) and out.kept_pages == {}
    # White paint on the white page is still nothing.
    doc = pymupdf.open()
    page = _page(doc)
    _title(page, "Notes")
    _paragraphs(page, n=2)
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(100, 400, 400, 600))
    shape.finish(color=(1, 1, 1), fill=(1, 1, 1))
    shape.commit()
    assert _figures(layout.analyze(doc.tobytes())) == []


def _curl(shape, x: float, y: float, size: float) -> None:
    """A printed curl that the page type's tests take for a pen stroke."""
    turns = [0.4 * k for k in range(16)]
    turn = [(x + size * t * math.cos(t), y + size * t * math.sin(t)) for t in turns]
    shape.draw_polyline(turn)
    shape.finish(color=(0.1, 0.4, 0.6), width=1, closePath=False)


def test_an_icon_on_a_page_whose_figure_has_pen_like_curves_does_not_keep_the_page():
    doc = pymupdf.open()
    page = _page(doc)
    _title(page, "Why connect")
    _paragraphs(page, n=2)
    shape = page.new_shape()
    for n in range(30):  # a printed pattern: half of it repeats, so it is no handwriting
        _curl(shape, 170 + 15 * (n % 6), 440 + 15 * (n // 6), 1 + 0.05 * max(0, n - 14))
    shape.draw_circle((90, 700), 9)
    shape.finish(fill=(0.9, 0.5, 0.1), color=None)
    shape.commit()
    out = layout.analyze(doc.tobytes())
    assert "ink_rejected" in out.page_types[0].reasons
    assert _held(out, 0, (170, 440, 245, 500)) and _held(out, 0, (81, 691, 99, 709))
    assert out.kept_pages == {}


# --------------------------------------------------------------------------- pictures


def test_a_full_page_picture_under_a_line_of_text_keeps_its_page():
    # A scan with a long visible stamp and no OCR layer (the open "d1" case), a slide on
    # a full-bleed photo with a title and a paragraph, and a typed page under a
    # transparent picture of hand-drawn circles: the visible text is read and the page
    # keeps its image with a decision.
    doc = pymupdf.open()
    jpeg, _ = scan_png(*A4)
    scan = _page(doc, A4)
    scan.insert_image(scan.rect, stream=jpeg)
    scan.insert_text((36, 820), STAMP, fontsize=7)
    slide = _page(doc, SLIDE)
    slide.insert_image(slide.rect, pixmap=_photo(160, 90))
    _title(slide, "Field trip: the hydro dam", at=(40, 60), size=28)
    slide.insert_textbox(pymupdf.Rect(40, 90, 500, 200), PARAS[2], fontsize=14)
    typed = _page(doc, A4)
    _title(typed, "Marked essay")
    _paragraphs(typed, n=4)
    w, h = 298, 421
    over = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), True)
    alpha = bytearray(w * h)
    for cx, cy, r in ((100, 80, 20), (200, 160, 15)):
        for t in range(0, 360, 2):
            x = int(cx + r * math.cos(math.radians(t)))
            y = int(cy + 0.6 * r * math.sin(math.radians(t)))
            over.set_rect(pymupdf.IRect(x, y, x + 2, y + 2), (220, 30, 30, 255))
            for dy in range(2):
                alpha[(y + dy) * w + x : (y + dy) * w + x + 2] = b"\xff\xff"
    over.set_alpha(bytes(alpha))
    typed.insert_image(typed.rect, pixmap=over, overlay=True)
    out = layout.analyze(doc.tobytes())
    assert out.kept_pages == {0: "unread_page", 1: "unread_page", 2: "unread_page"}
    assert "Downloaded from library" in _text(out)
    assert "Field trip" in _text(out) and "It has a direction" in _text(out)


def test_a_picture_over_the_pixel_budget_is_kept_and_never_decoded():
    # A flat grey page background is decoration. One whose object states 9,000 x 9,000
    # pixels (81 million, over `core.images.MAX_IMAGE_PIXELS`) is not looked at: decoding a
    # small file's huge canvas holds the worker for seconds a page (F-503), so the page
    # keeps its picture, as for any picture that is not known to be plain.
    def page_over_a_background(stated: int | None) -> bytes:
        doc = pymupdf.open()
        page = _page(doc)
        wash = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 100, 140), False)
        wash.set_rect(wash.irect, (238,))
        xref = page.insert_image(page.rect, pixmap=wash)
        page.insert_text((72, 90), "Notes", fontsize=24)
        _paragraphs(page, n=3)
        if stated:
            doc.xref_set_key(xref, "Width", str(stated))
            doc.xref_set_key(xref, "Height", str(stated))
        return doc.tobytes()

    assert layout.analyze(page_over_a_background(None)).kept_pages == {}
    assert layout.analyze(page_over_a_background(9000)).kept_pages == {0: "unread_page"}


# --------------------------------------------------------------------------- end to end


@pytest.mark.parametrize("stated_box", ["2 -31 18 10", "0 0 1000 1000"])
def test_a_page_set_in_bitmap_tex_fonts_is_read_and_not_blank(stated_box: str):
    # dvips writes each bitmap font as a Type 3 font measured in pixels and sets it at 72
    # over the printer's resolution: 10 pt text states a size of 0.24 pt. Two such pages of
    # the public parsing benchmark were typed blank and came out empty with no flag.
    doc = pymupdf.open()
    page = _page(doc, LETTER)
    glyph = doc.get_new_xref()
    doc.update_object(glyph, "<<>>")
    doc.update_stream(glyph, b"20 0 2 -31 18 10 d1 2 -31 16 41 re f")
    font = doc.get_new_xref()
    doc.update_object(
        font,
        f"<< /Type /Font /Subtype /Type3 /Name /T1 /FontBBox [{stated_box}]"
        " /FontMatrix [1 0 0 -1 0 0] /FirstChar 97 /LastChar 99 /Widths [20 20 20]"
        " /Encoding << /Type /Encoding /Differences [97 /a /b /c] >>"
        f" /CharProcs << /a {glyph} 0 R /b {glyph} 0 R /c {glyph} 0 R >> >>",
    )
    doc.xref_set_key(page.xref, "Resources", f"<< /Font << /T1 {font} 0 R >> >>")
    words = [
        f"1 0 0 1 {72 + 40 * column} {700 - 14 * row} Tm (abcab) Tj"
        for row in range(10)
        for column in range(8)
    ]
    text = doc.get_new_xref()
    doc.update_object(text, "<<>>")
    doc.update_stream(text, ("BT /T1 0.24 Tf " + " ".join(words) + " ET").encode())
    doc.xref_set_key(page.xref, "Contents", f"{text} 0 R")
    out = layout.analyze(doc.tobytes())
    assert out.page_types[0].kind == "born_digital"
    read = "".join(element.text or "" for element in out.elements)
    assert read.count("abcab") == 80
    lines = page_reader.layer_lines(access.page_blocks(doc.tobytes(), 0))
    assert sum(line.stored.count("abcab") for line in lines) == 80  # the page reader has it too


def _overbar_page(top: int = 540, hidden: bool = False) -> bytes:
    """A page of six lines (the first at height `top` above the foot of the page) whose last has
    an overbar after "mean speed", set the way Chromium prints a macron: a one-glyph Type 3 font
    whose matrix flips y and whose /FontBBox lists top below bottom, so MuPDF reports the glyph's
    box 20 em above its line. With `hidden` the last line is drawn inside a clip path that
    leaves it out of the picture."""
    doc = pymupdf.open()
    page = _page(doc, LETTER)
    bar = doc.get_new_xref()
    doc.update_object(bar, "<<>>")
    doc.update_stream(
        bar, b"500 0 70 -620 431 -589 d1 431 -589 m 431 -620 l 70 -620 l 70 -589 l h f"
    )
    bar_font = doc.get_new_xref()
    doc.update_object(
        bar_font,
        "<< /Type /Font /Subtype /Type3 /FontMatrix [.001 0 0 -.001 0 0]"
        " /FontBBox [70 -589 431 -620] /FirstChar 126 /LastChar 126 /Widths [500]"
        " /Encoding << /Type /Encoding /Differences [126 /macron] >>"
        f" /CharProcs << /macron {bar} 0 R >> >>",
    )
    plain = doc.get_new_xref()
    doc.update_object(plain, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    doc.xref_set_key(
        page.xref, "Resources", f"<< /Font << /F1 {plain} 0 R /F2 {bar_font} 0 R >> >>"
    )
    lines = [
        "A wheel turns through an angle while a point on its rim moves along the path.",
        "The two are tied together by the radius of the circle on which the point moves.",
        "A larger radius gives a larger linear speed for the same turning rate of the wheel.",
        "The same holds for the distance travelled and for the change of speed along the path.",
        "These links let a student move between the turning of a wheel and the motion of a car.",
        "In these steps the mean speed over the interval is the mean of the first and last.",
    ]
    ops = [
        f"BT /F1 11 Tf 1 0 0 1 72 {top - 15 * n} Tm ({text}) Tj ET"
        for n, text in enumerate(lines[:-1])
    ]
    head, tail = lines[-1].split("mean speed")
    last = top - 15 * (len(lines) - 1)
    line = (
        f"BT /F1 11 Tf 1 0 0 1 72 {last} Tm ({head}mean speed) Tj"
        f" /F2 11 Tf (~) Tj /F1 11 Tf ({tail}) Tj ET"
    )
    ops.append(f"q 1 1 20 20 re W n {line} Q" if hidden else line)
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(content, "\n".join(ops).encode())
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    return doc.tobytes()


@pytest.mark.parametrize("top", [540, 740], ids=["mid-page", "top-of-page"])
def test_an_overbar_glyph_whose_font_box_is_upside_down_stays_on_its_line(top):
    # MuPDF's box for the overbar swelled the line to the top of the page and split the
    # paragraph in two. On a line in the top part of the page that box lies off the page, and
    # MuPDF left the overbar out before it could be put back: "mean speed" without its bar.
    out = layout.analyze(_overbar_page(top))
    (paragraph,) = [e for e in out.elements if e.kind == Kind.PARAGRAPH]
    assert paragraph.bbox[1] > 792 - top - 12  # the first line's top: not the glyph's box
    assert (paragraph.text or "").count("In these steps the mean speed\u00af") == 1


def test_an_overbar_glyph_inside_a_clip_path_that_hides_it_stays_out():
    # The second read that gives a flipped glyph back keeps the caller's flags, so a glyph a
    # clip path hides is out of it as it is out of the first read: no stray bar is spoken.
    out = layout.analyze(_overbar_page(540, hidden=True))
    read = "".join(element.text or "" for element in out.elements)
    assert "\u00af" not in read
    assert "mean speed" not in read


def test_a_compare_crop_covers_a_cut_word_with_an_overbar_on_its_line_only():
    # A crop whose right edge cuts "speed" and its overbar has the word painted over; the
    # overbar's own box, 20 em tall, made that cover a band of the page's lines.
    page = pymupdf.open(stream=_overbar_page())[0]
    (word,) = [w for w in page.get_text("words") if w[4] == "speed\u00af"]
    edge = (word[0] + word[2]) / 2
    covers = pdf_probe.cut_words(page, pymupdf.Rect(0, 0, edge, page.rect.height))
    assert covers
    assert max(cover.height for cover in covers) < 3 * 11


@pytest.mark.parametrize("ink", ["0 g", "1 g"], ids=["black", "white"])
def test_text_on_a_white_panel_is_left_out_only_when_it_is_white(ink):
    # A large integral hangs below the box its font states. On a page painted white first, that
    # box is all white and the sign was taken for text in the colour of what is behind it.
    doc = pymupdf.open()
    page = _page(doc, LETTER)
    sign, font, plain = (doc.get_new_xref() for _ in range(3))
    doc.update_object(sign, "<<>>")
    doc.update_stream(sign, b"500 0 0 -2200 480 -1100 d1 0 -2200 480 1100 re f")
    doc.update_object(
        font,
        "<< /Type /Font /Subtype /Type3 /FontMatrix [.001 0 0 .001 0 0] /FontBBox [0 0 500 800]"
        " /FirstChar 126 /LastChar 126 /Widths [500]"
        " /Encoding << /Type /Encoding /Differences [126 /integral] >>"
        f" /CharProcs << /integral {sign} 0 R >> >>",
    )
    doc.update_object(plain, "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    doc.xref_set_key(page.xref, "Resources", f"<< /Font << /F1 {plain} 0 R /F2 {font} 0 R >> >>")
    content = doc.get_new_xref()
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"1 g 0 0 612 792 re f 0 g BT /F1 11 Tf 72 500 Td (The area under the curve is) Tj ET "
        + ink.encode()
        + b" BT /F2 11 Tf 240 500 Td (~) Tj ET",
    )
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    blocks = access.page_blocks(doc.tobytes(), 0)
    read = "".join(s["text"] for b in blocks for ln in b.get("lines", ()) for s in ln["spans"])
    assert "under the curve" in read and ("\u222b" in read) == (ink == "0 g")
