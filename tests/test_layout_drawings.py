"""Drawings that must end in an element or a kept page, and born-digital structure that
must add nothing (the drawings sweep of 2026-10-13, docs/layout.md "Figures" and "Small
drawings on a typed page"). Each case is rebuilt here small from the sweep's generator:
full-page plots with text inside their axes, plots and diagrams of straight lines with
labels inside, Fischer projections, bond lines, flat circuits, electron dots, hand marks
round an answer or over an equation, comb fields on an exam cover, a title slide's
decoration and icons that hold a glyph."""

from __future__ import annotations

import itertools
import math

import pymupdf
import pytest

from readablestem.core.types import Kind
from readablestem.pipeline import equation_images, layout, page_type

LETTER = (612.0, 792.0)
BLACK = (0.0, 0.0, 0.0)
BLUE = (0.1, 0.3, 0.8)
RED = (0.85, 0.05, 0.05)
GREY = (0.6, 0.6, 0.6)
PARAS = [
    "Displacement is the change in position of an object. It has a direction as well as a "
    "size, so it is a vector. Distance is how far the object travels along its path.",
    "Average velocity is displacement divided by the time it takes. Speed is the size of "
    "the velocity. A car that drives 30 m east in 3 s has an average velocity of 10 m/s.",
    "Acceleration is the rate of change of velocity. When the velocity of an object does "
    "not change, its acceleration is zero, even if it moves very fast.",
    "Current is the rate at which charge flows past a point. In a series circuit the same "
    "current flows through every component, and the voltages across them add up.",
]


# --------------------------------------------------------------------------- builders


def _page(doc: pymupdf.Document, size=LETTER) -> pymupdf.Page:
    return doc.new_page(width=size[0], height=size[1])


def _path(page, subpaths, *, colour=BLACK, width=1.0, fill=None, close=False, dashes=None):
    """One PDF path of `subpaths` (each a list of points joined by lines)."""
    shape = page.new_shape()
    for points in subpaths:
        for a, b in itertools.pairwise(points):
            shape.draw_line(a, b)
    shape.finish(color=colour, width=width, fill=fill, closePath=close, dashes=dashes)
    shape.commit()


def _lines(page, segments, **kw) -> None:
    for segment in segments:
        _path(page, [segment], **kw)


def _rect(page, r, *, colour=BLACK, width=1.0, fill=None) -> None:
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(r))
    shape.finish(color=colour, width=width, fill=fill)
    shape.commit()


def _label(page, at, text: str, size=9.0, font="helv") -> None:
    page.insert_text(at, text, fontsize=size, fontname=font)


def _running_text(page, top: float, n=2, start=0) -> float:
    """`n` paragraphs of body text from `top`; the y under them."""
    y = top
    for i in range(n):
        rect = pymupdf.Rect(72, y, 540, y + 120)
        left = page.insert_textbox(rect, PARAS[(start + i) % len(PARAS)], fontsize=11)
        y += 120 - left + 8
    return y


def _curve(f, x0: float, x1: float, n=80) -> list[tuple[float, float]]:
    return [(x0 + (x1 - x0) * i / n, f(x0 + (x1 - x0) * i / n)) for i in range(n + 1)]


# --------------------------------------------------------------------------- helpers


def _figures(out: layout.Layout, page: int = 0) -> list:
    return [
        e
        for e in out.elements
        if e.page == page
        and e.kind is Kind.FIGURE
        and page_type.HANDWRITING_REGION not in e.reasons
    ]


def _regions(out: layout.Layout, page: int = 0) -> list:
    return [e for e in out.elements if e.page == page and page_type.HANDWRITING_REGION in e.reasons]


def _holds(element, box, slack=2.0) -> bool:
    """`element`'s box holds all of `box`."""
    x0, y0, x1, y1 = element.bbox
    return (
        x0 - slack <= box[0] and y0 - slack <= box[1] and box[2] <= x1 + slack
        and box[3] <= y1 + slack
    )  # fmt: skip


def _text_of(out: layout.Layout, kinds=(Kind.HEADING, Kind.PARAGRAPH, Kind.LIST_ITEM)) -> str:
    return " ".join(e.text or "" for e in out.elements if e.kind in kinds)


# --------------------------------------------------------------------------- lines and boxes


def _arrow_head(tip, direction: float, size=6.0, spread=0.45):
    a1, a2 = direction + math.pi - spread, direction + math.pi + spread
    return (
        (tip[0] + size * math.cos(a1), tip[1] + size * math.sin(a1)),
        (tip[0] + size * math.cos(a2), tip[1] + size * math.sin(a2)),
    )


def _scatter(page, top: float) -> tuple[float, float, float, float]:
    """L axes as two lines, 24 filled 3 pt squares, a legend box with two entries."""
    x0, y0, x1, y1 = 120, top, 470, top + 200
    _path(page, [[(x0, y1), (x1, y1)]])
    _path(page, [[(x0, y1), (x0, y0)]])
    for i in range(24):
        x = x0 + 12 + i * (x1 - x0 - 24) / 23
        y = y1 - 15 - (i * 6.5) - 12 * math.sin(i * 1.7)
        _rect(page, (x - 1.5, y - 1.5, x + 1.5, y + 1.5), colour=BLUE, width=0, fill=BLUE)
    lx, ly = x0 + 30, y0 + 10
    _rect(page, (lx, ly, lx + 120, ly + 34), colour=GREY, width=0.5)
    _rect(page, (lx + 6, ly + 8, lx + 9, ly + 11), colour=BLUE, width=0, fill=BLUE)
    _rect(page, (lx + 6, ly + 22, lx + 9, ly + 25), colour=RED, width=0, fill=RED)
    _label(page, (lx + 16, ly + 13), "measured speed", 8)
    _label(page, (lx + 16, ly + 27), "predicted speed", 8)
    return x0, y0, x1, y1


def _outline_bars(page, top: float) -> tuple[float, float, float, float]:
    """Five unfilled bars on a baseline, a value over each."""
    x0, base = 150, top + 190
    for i, h in enumerate([90, 150, 60, 170, 120]):
        x = x0 + i * 60
        _rect(page, (x, base - h, x + 36, base), width=1.2)
        _label(page, (x + 12, base - h - 4), str(h // 10))
    _path(page, [[(x0 - 10, base), (x0 + 300, base)]])
    return x0 - 10, base - 170, x0 + 300, base


def _circuit(page, top: float) -> tuple[float, float, float, float]:
    """A series circuit: the wires one path with gaps, a zigzag resistor, a battery of two
    plates, labels inside the loop."""
    x0, y0, x1, y1 = 180, top, 430, top + 160
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    wires = [[(x0, ym - 8), (x0, y0), (xm - 30, y0)],
             [(xm + 30, y0), (x1, y0), (x1, y1), (x0, y1), (x0, ym + 8)]]  # fmt: skip
    _path(page, wires, width=1.2)
    zigzag = [
        (xm - 30 + 5 * i, y0 + (0 if i in (0, 12) else (6 if i % 2 else -6))) for i in range(13)
    ]
    _path(page, [zigzag], width=1.2)
    _path(page, [[(x0 - 14, ym - 8), (x0 + 14, ym - 8)]], width=1.2)
    _path(page, [[(x0 - 7, ym + 8), (x0 + 7, ym + 8)]], width=3)
    _label(page, (xm - 30, y0 + 30), "R = 10 ohm", 10)
    _label(page, (x0 + 12, ym + 4), "12 V", 10)
    _label(page, (xm - 20, y1 - 12), "I = 1.2 A", 10)
    return x0 - 14, y0 - 6, x1, y1


def _flowchart(page, top: float, *, line_by_line: bool) -> tuple[float, float, float, float]:
    """Three boxes stacked with a step in each: filled boxes joined by arrows with open
    heads, or boxes drawn as four separate lines joined by plain lines."""
    x = 196
    steps = ["Measure the length", "Time ten swings", "Work out the period"]
    for k, step in enumerate(steps):
        y = top + k * 80
        if line_by_line:
            corners = [(x, y), (x + 220, y), (x + 220, y + 40), (x, y + 40), (x, y)]
            _lines(page, list(itertools.pairwise(corners)))
            if k < 2:
                _path(page, [[(x + 110, y + 40), (x + 110, y + 80)]])
        else:
            _rect(page, (x, y, x + 220, y + 40), colour=BLUE, fill=(0.85, 0.92, 1.0))
            if k < 2:
                tip = (x + 110, y + 79)
                h1, h2 = _arrow_head(tip, math.pi / 2)
                _path(page, [[(x + 110, y + 41), tip], [h1, tip, h2]], width=1.2)
        _label(page, (x + 20, y + 25), step, 11)
    return x, top, x + 220, top + 200


def _timing(page, top: float) -> tuple[float, float, float, float]:
    """Three digital signals, each one path, two dashed markers, labels inside."""
    x0 = 150
    for k, name in enumerate(["CLK", "DATA", "EN"]):
        lo = top + 60 + k * 50
        hi, level, points = lo - 20, lo, [(x0, lo)]
        for i in range(1, 10):
            x = x0 + i * 35 * (k + 1) // (2 if k == 2 else 1) + (k * 7 if k else 0)
            if x > x0 + 340:
                break
            points.append((x, level))
            level = hi if level == lo else lo
            points.append((x, level))
        points.append((x0 + 350, level))
        _path(page, [points], width=1.2)
        _label(page, (x0 - 40, lo - 6), name)
    for x in (x0 + 70, x0 + 140):
        _path(page, [[(x, top + 30), (x, top + 170)]], colour=GREY, dashes="[2 2] 0")
    _label(page, (x0 + 80, top + 85), "t setup", 8)
    _label(page, (x0 + 150, top + 135), "t hold", 8)
    return x0, top + 30, x0 + 350, top + 170


def _box_plot(page, top: float) -> tuple[float, float, float, float]:
    """One box plot: a box, a median, whiskers with caps, labels inside the box."""
    ym = top + 40
    _rect(page, (220, ym - 22, 400, ym + 22), width=1.2)
    _path(page, [[(300, ym - 22), (300, ym + 22)]], width=2)
    _path(page, [[(140, ym), (220, ym)]])
    _path(page, [[(400, ym), (500, ym)]])
    _path(page, [[(140, ym - 10), (140, ym + 10)]])
    _path(page, [[(500, ym - 10), (500, ym + 10)]])
    _label(page, (226, ym - 8), "Q1 = 31", 8)
    _label(page, (340, ym + 14), "Q3 = 55", 8)
    return 140, ym - 22, 500, ym + 22


def _labelled_bars(page, top: float) -> tuple[float, float, float, float]:
    """Filled bars on axes with their labels where a plotting library sets them: tick
    marks 3.5 pt long and the labels 3.5 pt beyond them, the category names one row of
    words far apart, a rotated axis title and a centred one a line beyond the labels.
    The box returned reaches the middle of every label: the picture cut for the figure
    step must show them."""
    x0, y0, x1, y1 = 170, top + 10, 470, top + 170
    _path(page, [[(x0, y0), (x0, y1), (x1, y1)]])
    names = ["Forest", "Grassland", "Cropland", "Wetland", "Urban"]
    for i, (name, h) in enumerate(zip(names, [120, 90, 150, 60, 40], strict=True)):
        x = x0 + 14 + i * 58
        _rect(page, (x, y1 - h, x + 34, y1), colour=None, width=0, fill=BLUE)
        _path(page, [[(x + 17, y1), (x + 17, y1 + 3.5)]], width=0.8)
        _label(page, (x + 17 - pymupdf.get_text_length(name, fontsize=9) / 2, y1 + 14), name)
    for k in range(4):
        value = str(50 * k)
        width = pymupdf.get_text_length(value, fontsize=9)
        _path(page, [[(x0 - 3.5, y1 - 50 * k), (x0, y1 - 50 * k)]], width=0.8)
        _label(page, (x0 - 7 - width, y1 - 50 * k + 3), value)
    page.insert_text((x0 - 29, (y0 + y1) / 2 + 22), "Area (km2)", fontsize=9, rotate=90)
    _label(page, (x0 + 128, y1 + 30), "Land cover")
    box = pymupdf.Rect(x0, y0, x1, y1)
    for word in page.get_text("words", clip=(x0 - 60, y0 - 5, x1 + 5, y1 + 45)):
        box.include_point(((word[0] + word[2]) / 2, (word[1] + word[3]) / 2))
    return box.x0, box.y0, box.x1, box.y1


def _with_labels(page, drawn, pad=40.0) -> tuple[float, float, float, float]:
    """The box of a drawing and the middle of every label of it within `pad` of it: what
    the picture cut for the figure step must show."""
    box = pymupdf.Rect(drawn)
    near = (box.x0 - pad, box.y0 - pad, box.x1 + pad, box.y1 + pad)
    for word in page.get_text("words", clip=near):
        box.include_point(((word[0] + word[2]) / 2, (word[1] + word[3]) / 2))
    return box.x0, box.y0, box.x1, box.y1


def _triangle(page, top: float) -> tuple[float, float, float, float]:
    """A right triangle with its side lengths, one a bare "1", an angle and a vertex name
    set 3 pt to 8 pt outside its strokes, a rotated one along the long side: labels
    outside the drawing, none of them inside its box (SW40)."""
    ax, ay, bx, by, cx, cy = 200, top + 150, 400, top + 150, 200, top + 30
    _path(page, [[(ax, ay), (bx, by), (cx, cy)]], width=1.2, close=True)
    _label(page, (292, by + 12), "4 cm", 10)
    _label(page, (ax - 14, (ay + cy) / 2 + 3), "1", 10)
    _label(page, (ax + 14, ay - 4), "\u03b8", 10)
    _label(page, (cx - 6, cy - 6), "A", 10)
    _label(page, (316, top + 84), "5 cm", 10)
    return _with_labels(page, (ax, cy, bx, ay))


def _timeline(page, top: float) -> tuple[float, float, float, float]:
    """A timeline: a long thin ruler with ticks, the years under it and an event over each
    stretch of it, words far apart on one line (WS6.15)."""
    x0, x1, y = 170, 470, top + 60
    _path(page, [[(x0, y), (x1, y)]], width=1.2)
    for i in range(5):
        _path(page, [[(x0 + i * 75, y - 3), (x0 + i * 75, y + 3)]], width=1.2)
        _label(page, (x0 + i * 75 - 11, y + 16), str(1905 + 10 * i), 10)
    _label(page, (x0, y - 8), "Special relativity", 10)
    _label(page, (x0 + 150, y - 8), "Quantum mechanics", 10)
    _label(page, (x0 + 290 - 40, y - 8), "First reactor", 10)
    return _with_labels(page, (x0, y - 3, x1, y + 3))


def _free_body(page, top: float) -> tuple[float, float, float, float]:
    """A free-body diagram: a box and four force arrows that start 20 pt off its sides,
    each arrow a separate drawing too thin to be a figure alone (WS6.15)."""
    x0, y0, x1, y1 = 240, top + 70, 330, top + 100
    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
    _rect(page, (x0, y0, x1, y1), width=1.2)
    _label(page, (xm - 3, ym + 4), "m", 10)
    # (start, end, label at): the head is two short strokes back from the end
    arrows = [
        ((xm, y0 - 20), (xm, y0 - 58), (xm + 6, y0 - 56), "N"),
        ((xm, y1 + 20), (xm, y1 + 58), (xm + 6, y1 + 62), "mg"),
        ((x1 + 20, ym), (x1 + 58, ym), (x1 + 62, ym + 4), "F = 12 N"),
        ((x0 - 20, ym), (x0 - 58, ym), (x0 - 70, ym + 4), "f"),
    ]
    for a, b, at, name in arrows:
        _path(page, [[a, b]], width=1.6)
        back = (b[0] - a[0]) / 38 * 6, (b[1] - a[1]) / 38 * 6
        for side in (-3, 3):
            _path(
                page,
                [[b, (b[0] - back[0] + side * back[1] / 6, b[1] - back[1] + side * back[0] / 6)]],
                width=1.6,
            )
        _label(page, at, name, 10)
    return _with_labels(page, (x0 - 58, y0 - 58, x1 + 58, y1 + 58), pad=14.0)


DIAGRAMS = {
    "scatter plot with a legend": _scatter,
    "bar chart with its tick and category labels outside its axes": _labelled_bars,
    "outlined bars on a baseline": _outline_bars,
    "circuit with labels inside its loop": _circuit,
    "flowchart of filled boxes and open arrows": lambda page, top: _flowchart(
        page, top, line_by_line=False
    ),
    "flowchart of boxes drawn line by line": lambda page, top: _flowchart(
        page, top, line_by_line=True
    ),
    "timing diagram": _timing,
    "box plot": _box_plot,
    "triangle with its sides and angle named outside its strokes": _triangle,
    "timeline with its years and events along a thin ruler": _timeline,
    "free-body diagram with force arrows apart from its box": _free_body,
}


@pytest.mark.parametrize("case", list(DIAGRAMS))
def test_a_diagram_of_lines_and_boxes_with_labels_inside_is_a_figure(case):
    # Straight lines, boxes and marks with two or more text rows inside their box were
    # dropped as "a box round text" and the job page said "Everything was converted".
    doc = pymupdf.open()
    page = _page(doc)
    y = _running_text(page, 72, 2)
    area = DIAGRAMS[case](page, y + 30)
    _running_text(page, area[3] + 40, 1, start=2)
    out = layout.analyze(doc.tobytes())
    assert out.kept_pages == {}
    (figure,) = _figures(out)
    assert _holds(figure, area)
    assert "It has a direction" in _text_of(out) and "Acceleration is" in _text_of(out)


def test_a_labelled_tab_over_a_sentence_is_not_swallowed_by_the_figure_below_it():
    # A dark tab with its label inside ("EXAMPLE 5.2") is a small drawing a few points from
    # the grid under the sentence it heads: grouped with the grid (the leftover reach), the
    # figure's crop took the label and the sentence into the picture.
    dark, grey = (0.04, 0.24, 0.3), (0.46, 0.45, 0.45)
    doc = pymupdf.open()
    page = _page(doc)
    _rect(page, (72, 373.1, 540, 373.8), colour=None, width=0, fill=dark)
    _rect(page, (72, 373.8, 137.7, 393.6), colour=None, width=0, fill=dark)
    page.insert_text((78, 387), "EXAMPLE 5.2", fontsize=8.25, color=(1, 1, 1))
    _label(page, (72, 409), "The data in Table 5.1 are 55 smiling times, in seconds.", 8.25)
    for row, col in itertools.product(range(4), range(11)):
        x, y = 144.3 + 29.4 * col, 416.7 + 24.6 * row
        _rect(page, (x, y, x + 29.4, y + 24.6), colour=None, width=0, fill=grey)
        _label(page, (x + 8, y + 16), "10.4", 8.25)
    out = layout.analyze(doc.tobytes())
    assert [e.bbox[1] > 410 for e in out.elements if e.kind is Kind.FIGURE] == [True]
    assert "55 smiling times" in _text_of(out) and "EXAMPLE 5.2" in _text_of(out)

    # What is kept out of the picture is still a drawing: a formula drawn as outlines in a
    # line of the paragraph under a plot went into the plot's crop with the sentence over
    # it. Out of the crop, it is a figure of its own, not a drawing in no element.
    doc = pymupdf.open()
    page = _page(doc)
    _scatter(page, 100)
    _label(page, (72, 312), "The cosecant function is the reciprocal of the sine function, so", 11)
    _label(page, (72, 328), "we have", 11)
    for i in range(6):
        shape = page.new_shape()
        shape.draw_oval(pymupdf.Rect(128 + 11 * i, 319, 135 + 11 * i, 329))
        shape.finish(color=BLACK, width=0.8)
        shape.commit()
    _label(page, (204, 328), "and the function is therefore odd.", 11)
    out = layout.analyze(doc.tobytes())
    plot, formula = sorted(_figures(out), key=lambda e: e.bbox[1])
    assert plot.bbox[3] < 304 < 318 < formula.bbox[1]
    assert "reciprocal of the sine function" in _text_of(out)


def test_a_worked_example_box_with_a_grid_of_cell_borders_is_still_not_a_figure():
    # Controls: a worked example's frames round paragraphs, with a grid of cells drawn as
    # separate border pieces inside (an open chain of rules); and a box of four lines whose
    # corners do not quite meet round a shaded panel (its bottom-left corner looks like an
    # L of axes). Structure round text: no figure, no decision.
    doc = pymupdf.open()
    page = _page(doc)
    _rect(page, (51, 51, 561, 420), colour=GREY)
    _rect(page, (60, 96, 552, 410), colour=GREY)
    _label(page, (60, 80), "Example 4.7", 14, font="hebo")
    _running_text(page, 104, 1)
    for col in range(7):
        x = 77 + 37 * col
        for row in range(6):
            _path(page, [[(x, 165 + 20 * row), (x, 185 + 20 * row)]], width=0.7)
        if col < 6:
            _path(page, [[(x, 165), (x + 37, 165)]], width=0.7)
            _path(page, [[(x, 285), (x + 37, 285)]], width=0.7)
            for row in range(6):
                _label(page, (x + 6, 179 + 20 * row), f"({col + 1}, {row + 1})", 9)
    _running_text(page, 300, 2, start=1)
    page = _page(doc)
    _rect(page, (56.7, 64.5, 555.4, 335.3), colour=None, width=0, fill=(0.93, 0.95, 1.0))
    _path(page, [[(57, 63), (57, 336)]])
    _path(page, [[(555, 63), (555, 336)]])
    _path(page, [[(56, 65), (557, 65)]])
    _path(page, [[(56, 335), (557, 335)]])
    _running_text(page, 80, 3)
    # A shaded contents box: a frame of four filled strips and one tinted rectangle behind
    # each entry. The strips and the shading are not the bars of a chart, and the entries
    # stay text.
    page = _page(doc)
    top = _running_text(page, 60, 1)
    box = (72, top + 10, 330, top + 190)
    for side in (
        (box[0], box[1], box[0] + 4, box[3]),
        (box[2] - 4, box[1], box[2], box[3]),
        (box[0], box[1], box[2], box[1] + 4),
        (box[0], box[3] - 4, box[2], box[3]),
    ):
        _rect(page, side, colour=None, width=0, fill=BLUE)
    for i, entry in enumerate(["In this issue", "New faculty", "Student awards", "Alumni news"]):
        y = box[1] + 14 + 26 * i
        _rect(page, (box[0] + 10, y, box[0] + 120, y + 18), colour=None, width=0, fill=GREY)
        _label(page, (box[0] + 16, y + 13), entry, 10)
    _running_text(page, box[3] + 20, 1, start=1)
    out = layout.analyze(doc.tobytes())
    assert out.kept_pages == {}
    assert _figures(out, 0) == [] and _figures(out, 1) == [] and _figures(out, 2) == []
    assert "Student awards" in _text_of(out)


def _kept(out: layout.Layout, box) -> bool:
    """Nothing drawn in `box` is lost: a figure holds it, or the page image is kept."""
    return any(_holds(f, box) for f in _figures(out)) or 0 in out.kept_pages


@pytest.mark.parametrize(
    "drawing",
    [
        "circle",
        "arrows",
        "number line",
        "crossed circle",
        "spectrum",
        "bars",
        "circled number",
        "ruled table",
        "typed fraction",
        "bar holding its label",
        "sum line under the second row",
        "overline of the next line",
        "fraction heading the box",
        "bars nearly as wide as the box",
        "minus opening a line",
    ],
)
def test_a_shaded_box_that_holds_a_drawing_besides_its_text_loses_no_drawing(drawing):
    # A worked example whose box also holds a drawing: a circle with a radius labelled r, a
    # number line (a stroked line, separate ticks, labels) or a crossed circle drawn as an
    # outline in a sentence (each after two formulas drawn as outlines), or three force arrows
    # (stroked shafts, filled heads: the heads alone look like outlined glyphs) and no formula.
    # Also a line spectrum (thin bars that all run one way, side by side, on a dark band), and a
    # circled number drawn as a ring and an outlined digit at the start of a line: neither is a
    # blank, a stripe or an icon on the heading row. Bars 2 pt thick (too thick for a rule, too
    # thin for a bar of a chart) are the same drawing, and so are two rules across the box (the
    # rules of a table: one is a heading's hairline, two are a drawing). So are the bar of a
    # fraction typed as text above and below it (a bar as wide as its numerator is no
    # underline) and a bar of a chart with its label inside it (shading behind a row only when
    # a band across the box). Also a sum line under the box's second row (a rule is a heading's
    # only under the first), the bar over the next line's repeating digits (an overline lies above
    # its own row, a line's gap under the row above, so it is no underline of that row), a box that
    # opens with a fraction typed as text (a numerator over a full-width bar: the first row is no
    # heading), bars of a chart almost as wide as the box (shading of one row is no band across
    # the box), and a minus sign drawn as an outline that opens a line, with the outlined letter
    # after it (a bullet is followed by words, not by a glyph of a formula).
    # The box was text with the formulas as figures, or three unlabelled head-sized figures,
    # and the circle, the shafts, the number line (its labels left as stray text) or the
    # crossed circle (its sentence read without it) were dropped with no figure, no kept page
    # and no notice.
    doc = pymupdf.open()
    page = _page(doc)
    top = _running_text(page, 72, 1) + 20
    _rect(page, (72, top, 540, top + 200), colour=None, width=0, fill=(0.91, 0.92, 0.93))
    fraction = drawing == "fraction heading the box"
    if fraction:
        _label(page, (80, top + 16), "mass of solute in grams", 10)
        _label(page, (80, top + 34), "volume of solution in litres", 10)
        _rect(page, (72, top + 24.8, 540, top + 25.5), colour=None, width=0, fill=BLACK)
    else:
        _label(page, (80, top + 16), "EXAMPLE 20.1", 10, font="hebo")
        _label(page, (80, top + 34), "The total mass of the gas is found from its density.", 10)
    drawn: list[tuple[float, float, float, float]] = []
    if drawing != "arrows":
        for y in (top + 52, top + 80):
            for glyph in range(8):
                x = 100 + 13 * glyph + (4 if glyph >= 4 else 0)
                shape = page.new_shape()
                shape.draw_oval(pymupdf.Rect(x, y, x + 7, y + 11))
                shape.finish(color=None, fill=BLACK)
                shape.commit()
    if drawing == "circle":
        shape = page.new_shape()
        shape.draw_circle((430, top + 130), 30)
        shape.finish(color=BLACK, width=1.2)
        shape.commit()
        _path(page, [[(430, top + 130), (460, top + 130)]])
        _label(page, (440, top + 126), "r", 10)
        drawn.append((400, top + 100, 460, top + 160))
    elif drawing == "number line":
        y = top + 140
        _path(page, [[(380, y), (470, y)]])
        for i in range(6):
            _path(page, [[(380 + 18 * i, y - 3), (380 + 18 * i, y + 3)]])
            _label(page, (378 + 18 * i, y + 14), str(i), 9)
        drawn.append((380, y - 3, 470, y + 3))
    elif drawing == "crossed circle":
        y = top + 150
        _label(page, (80, y), "The field points into the page   as the figure shows.", 10)
        shape = page.new_shape()
        shape.draw_circle((228, y - 3), 4.5)
        shape.draw_circle((228, y - 3), 3.8)
        shape.finish(color=None, fill=BLACK, even_odd=True)
        shape.commit()
        cross = [[(226, y - 5), (230, y - 1)], [(230, y - 5), (226, y - 1)]]
        _path(page, cross, colour=None, fill=BLACK, close=True)
        drawn.append((223, y - 8, 233, y + 2))
    elif drawing == "spectrum":
        x0, y = 300, top + 110
        _rect(page, (x0, y, x0 + 160, y + 30), colour=None, width=0, fill=(0.1, 0.1, 0.15))
        for dx in (15, 40, 65, 97):
            _rect(page, (x0 + dx, y, x0 + dx + 1.2, y + 30), colour=None, width=0, fill=BLUE)
        _label(page, (x0, y + 42), "Hydrogen", 8)
        drawn.append((x0, y, x0 + 160, y + 30))
    elif drawing == "bars":
        x0, y0 = 380, top + 100
        for i, (name, length) in enumerate((("Fe", 80), ("Cu", 55), ("Al", 35), ("Zn", 60))):
            _label(page, (x0 - 20, y0 + 9 * i + 3), name, 7)
            _rect(
                page,
                (x0, y0 + 9 * i - 1, x0 + length, y0 + 9 * i + 1),
                colour=None,
                width=0,
                fill=BLUE,
            )
        drawn.append((x0, y0 - 1, x0 + 80, y0 + 28))
    elif drawing == "ruled table":
        for y in (top + 105, top + 125):
            _rect(page, (72, y, 540, y + 0.8), colour=None, width=0, fill=BLACK)
            drawn.append((72, y, 540, y + 0.8))
    elif drawing == "typed fraction":
        _label(page, (172, top + 104), "total distance", 10)
        width = pymupdf.get_text_length("total distance", fontsize=10)
        _rect(page, (172, top + 107, 172 + width, top + 107.6), colour=None, width=0, fill=BLACK)
        _label(page, (172 + (width - 22) / 2, top + 119), "time", 10)
        drawn.append((172, top + 107, 172 + width, top + 107.6))
    elif drawing == "bar holding its label":
        _rect(page, (300, top + 100, 460, top + 112), colour=None, width=0, fill=BLUE)
        _label(page, (303, top + 109), "Fe", 8)
        drawn.append((300, top + 100, 460, top + 112))
    elif fraction:
        _label(
            page,
            (80, top + 130),
            "This is the mass concentration of the solution, in g per litre.",
            10,
        )
        drawn.append((72, top + 24.8, 540, top + 25.5))
    elif drawing == "sum line under the second row":
        _label(page, (80, top + 112), "Add the two masses of the sample.", 10)
        _rect(page, (72, top + 38.2, 540, top + 38.9), colour=None, width=0, fill=BLACK)
        drawn.append((72, top + 38.2, 540, top + 38.9))
    elif drawing == "overline of the next line":
        _label(
            page, (80, top + 130), "The block of digits that repeats in one seventh is long.", 10
        )
        _label(page, (80, top + 142), "So 1/7 = 0.142857 and the digits go on without end.", 10)
        start = 80 + pymupdf.get_text_length("So 1/7 = 0.", fontsize=10)
        width = pymupdf.get_text_length("142857", fontsize=10)
        _rect(
            page, (start, top + 133.4, start + width, top + 134.0), colour=None, width=0, fill=BLACK
        )
        drawn.append((start, top + 133.4, start + width, top + 134.0))
    elif drawing == "bars nearly as wide as the box":
        for i, share in enumerate((0.98, 0.94, 0.91)):
            y = top + 100 + 28 * i
            bar = (76, y, 76 + share * 464, y + 20)
            _rect(page, bar, colour=None, width=0, fill=BLUE)
            _label(page, (80, y + 13), f"Series {i + 1}", 8)
            drawn.append(bar)
    elif drawing == "minus opening a line":
        y = top + 150
        _rect(page, (86, y - 3.7, 90.6, y - 2.9), colour=None, width=0, fill=BLACK)
        shape = page.new_shape()
        shape.draw_oval(pymupdf.Rect(91.6, y - 5, 96, y + 2))
        shape.finish(color=None, fill=BLACK)
        shape.commit()
        _label(page, (101, y), "is the charge of the sample in coulombs.", 10)
        drawn.append((86, y - 3.7, 90.6, y - 2.9))
    elif drawing == "circled number":
        y = top + 150
        shape = page.new_shape()
        shape.draw_circle((86, y - 4), 5)
        shape.draw_circle((86, y - 4), 4.2)
        shape.finish(color=None, fill=BLACK, even_odd=True)
        shape.commit()
        shape = page.new_shape()
        shape.draw_oval(pymupdf.Rect(84.4, y - 7, 87.6, y - 1))
        shape.finish(color=None, fill=BLACK)
        shape.commit()
        _label(page, (96, y), "Find the mass of the sample from its density.", 10)
        drawn.append((81, y - 9, 91, y + 1))
    else:
        for x in (150, 250, 350):
            _path(page, [[(x, top + 70), (x, top + 130)]], width=1.6)
            head = [(x - 4, top + 130), (x + 4, top + 130), (x, top + 140)]
            _path(page, [head], colour=None, fill=BLACK, close=True)
            drawn.append((x - 1, top + 70, x + 1, top + 130))
    _running_text(page, top + 230, 1, start=1)
    out = layout.analyze(doc.tobytes())
    assert all(_kept(out, box) for box in drawn)
    assert not any(f.bbox[2] - f.bbox[0] < 12 for f in _figures(out) if drawing == "arrows")
    assert "0 1 2 3 4 5" not in _text_of(out)  # a number line's labels are not stray text
    assert "Hydrogen" not in _text_of(out)  # nor a spectrum's
    assert "Fe Cu Al Zn" not in _text_of(out)


def _drawn_glyphs(page, x0: float, y: float, n: int, size: float = 5.0) -> None:
    """`n` filled outlines on the baseline `y`, as a formula drawn without text has."""
    for k in range(n):
        x = x0 + 8 * k
        shape = page.new_shape()
        shape.draw_oval(pymupdf.Rect(x, y - size, x + size, y))
        shape.finish(color=None, fill=BLACK)
        shape.commit()


def test_formulas_drawn_as_outlines_in_a_sentence_are_equations_there_and_marks_are_not():
    # "Solve ⟨six glyphs⟩. Then ... where ⟨one small glyph⟩ is ...": a textbook PDF prints
    # inline maths as filled outlines, so the text layer has the words and nothing between
    # them. Each formula is an inline equation with no text layer (never "Solve ."), a lone
    # letter 4.5 pt wide too. An underline, a box round a word and a bullet before the line
    # are drawn beside them and stay as they are: no equation, no figure.
    doc = pymupdf.open()
    page = _page(doc)

    _label(page, (72, 120), "Solve", 11)
    _drawn_glyphs(page, 112, 120, 6)
    _label(page, (162, 120), ". Then check it in the original equation, where", 11)
    _drawn_glyphs(page, 415, 120, 1, 4.5)
    _label(page, (425, 120), "is a number.", 11)
    _label(page, (72, 150), "A word with a line under it and a box round another word.", 11)
    _rect(page, (72, 152, 120, 152.6), colour=None, width=0, fill=BLACK)
    _rect(page, (260, 139, 300, 153), width=0.8)
    shape = page.new_shape()
    shape.draw_circle((66, 177), 2.0)
    shape.finish(color=None, fill=BLACK)
    shape.commit()
    _label(page, (72, 180), "A list item with a bullet drawn before it.", 11)
    _running_text(page, 220, 1)
    out = layout.analyze(doc.tobytes())
    equations = [e for e in out.elements if e.kind is Kind.EQUATION]
    assert len(equations) == 2 and all(equation_images.REASON in e.reasons for e in equations)
    assert all(e.bbox[1] < 125 for e in equations)  # both are the ones in the first line
    assert not _figures(out)


@pytest.mark.parametrize(
    ("beside", "x", "count"),
    [
        ({130: "(1)", 144: "(2)"}, 500, 2),  # each line has an equation number of its own
        ({130: "(1)"}, 500, 1),  # one number for the two lines: one display
        ({130: "(a)", 144: "(b)"}, 170, 2),  # lettered parts, each on its own line
        ({130: "so that", 144: "and then"}, 150, 2),  # words beside each line
    ],
)
def test_two_lines_of_drawn_formulas_are_cut_by_the_text_beside_them(beside, x, count):
    # Two lines of text are about 6 pt apart and drawn marks are grouped within 12 pt: what is
    # typed beside the lines says whether they are one display or two formulas.
    doc = pymupdf.open()
    page = _page(doc)
    _label(page, (72, 80), "The relations are", 11)
    for y in (130, 144):
        _drawn_glyphs(page, 200, y, 3)
        if y in beside:
            _label(page, (x, y), beside[y], 11)
    _label(page, (72, 200), "The paragraph below has words in it.", 11)
    out = layout.analyze(doc.tobytes())
    assert len([e for e in out.elements if e.kind is Kind.EQUATION]) == count


# --------------------------------------------------------------------------- formulas, circuits


def test_blanks_to_fill_in_and_dot_leaders_are_still_not_drawings():
    # Controls: a blank on the baseline between two words, a fraction bar with its
    # numerator and denominator, dots on the baseline between a title and its page
    # number: part of the text, no figure.
    doc = pymupdf.open()
    page = _page(doc)
    _running_text(page, 72, 1)
    _label(page, (72, 160), "The speed of the cart is", 11)
    _path(page, [[(200, 161), (260, 161)]], width=0.6)
    _label(page, (264, 160), "m/s.", 11)
    _label(page, (72, 200), "Kinematics", 11)
    for i in range(30):
        shape = page.new_shape()
        shape.draw_circle((140 + 8 * i, 199), 0.6)
        shape.finish(color=BLACK, fill=BLACK, width=0)
        shape.commit()
    _label(page, (384, 200), "12", 11)
    _label(page, (72, 240), "so the time is", 11)
    _label(page, (152, 234), "12", 9)
    _path(page, [[(150, 237), (164, 237)]], width=0.5)
    _label(page, (153, 245), "4", 9)
    _label(page, (168, 240), "s in all.", 11)
    _running_text(page, 280, 1, start=1)
    out = layout.analyze(doc.tobytes())
    assert out.kept_pages == {}
    assert _figures(out) == [] and _regions(out) == []


# --------------------------------------------------------------------------- answer fields


def test_a_structure_of_atom_labels_and_short_bonds_is_one_figure_to_decide_on():
    # Labels of one to three characters with a short stroke between them (a drawn
    # molecule), too small and plain for a drawing cluster, were written as a dozen loose
    # paragraphs, each a decision. They are one figure with the labels kept, and the
    # running text above and below is still text.
    doc = pymupdf.open()
    page = _page(doc)
    y = _running_text(page, 72, 1)
    top = y + 30
    atoms = ["HO", "C", "H", "O", "C", "NH2", "H", "C", "OH", "H", "C", "O", "H", "CH3"]
    for i, atom in enumerate(atoms):
        x, row = 120 + 34 * (i % 7), top + (22 if i % 2 else 0) + 60 * (i // 7)
        _label(page, (x, row), atom, 10)
        _lines(page, [[(x + 18, row - 4), (x + 30, row + (10 if i % 2 else -10))]], width=0.8)
    area = (120, top - 10, 120 + 34 * 6 + 30, top + 60 + 24)
    _running_text(page, area[3] + 40, 1, start=2)
    out = layout.analyze(doc.tobytes())
    (figure,) = _figures(out)
    assert _holds(figure, area)
    assert layout.REASON_DRAWING_FRAGMENTS in figure.reasons
    assert "NH2" not in _text_of(out) and "Acceleration is" in _text_of(out)


def _panel(page, x0: float, top: float, mark: str, w=140, h=100) -> None:
    """One plot panel: two axes, a curve, ticks, and its letter at the corner."""
    _lines(page, [[(x0, top), (x0, top + h)], [(x0, top + h), (x0 + w, top + h)]], width=1.2)
    _path(page, [_curve(lambda x: top + h - 0.004 * (x - x0) ** 2, x0, x0 + w, 40)], colour=BLUE)
    _lines(page, [[(x0 + 30 * k, top + h), (x0 + 30 * k, top + h + 4)] for k in range(6)])
    for k in range(0, 6, 2):
        _label(page, (x0 + 30 * k - 3, top + h + 14), str(k), 8)
    _label(page, (x0 - 22, top - 2), mark, 12)


def test_panels_under_one_caption_are_one_figure():
    # The caption took the figure nearest to it, and the other panel stood as a picture with
    # no words, a description of its own and its letter a paragraph.
    doc = pymupdf.open()
    page = _page(doc)
    y = _running_text(page, 72, 1)
    top = y + 40
    _panel(page, 100, top, "A")
    _panel(page, 270, top, "B")
    _label(
        page,
        (100, top + 140),
        "Figure 3: Height of the ball in two runs, one thrown softly (A) and one hard (B).",
        10,
    )
    _running_text(page, top + 180, 1, start=2)
    out = layout.analyze(doc.tobytes())
    (figure,) = _figures(out)
    assert _holds(figure, (78, top - 10, 410, top + 114))
    assert figure.caption and figure.caption.startswith("Figure 3")
    assert "A" not in _text_of(out).split() and "B" not in _text_of(out).split()
    assert "Acceleration is" in _text_of(out)
