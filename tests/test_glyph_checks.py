# ruff: noqa: RUF001
"""A reading is checked against the glyphs it covers, and its letter styles against the fonts.

Extent: a reading of the line goes on past the box (`T = 2\\pi` boxed, `\\sqrt{m/k}` after
it), so the text layer of the box alone is the wrong thing to compare it with
(`text_layer_compare.extend_text_layer`, `layout.line_glyphs`, `Element.glyphs`).
Styles: the letters of a reading against the style of each glyph (CMMIB is bold italic, CMBX bold
upright, CMR upright, CMMI italic, MSBM double-struck): `compare_letter_styles`.
"""

from __future__ import annotations

import functools
import gzip
import json
from importlib import resources

import pymupdf
import pytest

from readablestem.core.types import Element, GlyphContext, Kind
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import layout
from readablestem.pipeline import text_layer_compare as tl
from readablestem.pipeline.equation_step import (
    transcribe,
)
from readablestem.pipeline.layout import _Char, glyph_style
from readablestem.pipeline.validate import safe_latex_to_mathml
from test_steps_support import make_settings, use_fallback_router


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def ml(latex: str) -> str:
    return safe_latex_to_mathml(latex, "inline")


def g(text: str, style: str | None = "italic") -> list[tuple[str, str | None]]:
    return [(c, style if c.isalpha() else None) for c in text]


# ------------------------------------------------------------------ the extent


# ------------------------------------------------------------ the letter styles


@pytest.mark.parametrize(
    ("latex", "styles"),
    [
        (r"d x", {("d", "italic"), ("x", "italic")}),
        (r"\mathrm{d}x", {("d", "upright"), ("x", "italic")}),
        (r"\mathbf{v} = \boldsymbol{w}", {("v", "bold"), ("w", "bold-italic")}),
        (r"\bm{F} = m\mathbf a", {("F", "bold-italic"), ("m", "italic"), ("a", "bold")}),
        (r"\mathbb{R}, \mathcal{L}", {("R", "double-struck"), ("L", "script")}),
        (r"\sin x", {("s", "name"), ("i", "name"), ("n", "name"), ("x", "italic")}),
        (
            r"x_{\text{max}}",
            {("x", "italic"), ("m", "upright"), ("a", "upright"), ("x", "upright")},
        ),
        (r"{\rm d} t", {("d", "upright"), ("t", "italic")}),
        (r"\frac{\mathrm{d}y}{\mathrm{d}x}", {("d", "upright"), ("y", "italic"), ("x", "italic")}),
        (r"\begin{cases} a & b \end{cases}", {("a", "italic"), ("b", "italic")}),
        (r"\hat{\mathbf{n}} \cdot \vec{r}", {("n", "bold"), ("r", "italic")}),
        (r"\mathsf{A} B", {("B", "italic")}),
    ],
)
def test_letter_styles_of_a_reading(latex, styles):
    assert set(tl.latex_letter_styles(latex)) == styles


def rows(glyphs, latex):
    return [r.letter for r in tl.compare_letter_styles(glyphs, latex)]


@pytest.mark.parametrize(
    ("page", "latex", "differ"),
    [
        ("upright", r"\operatorname{Cov}(X)", ""),
        ("bold", r"\operatorname{rref}", ""),  # the reading does not say the weight of a name
        ("bold", r"\mathbf{\operatorname{rref}}", ""),
        ("upright", r"\operatorname{\mathbf{Cov}}", ""),  # nor does a font inside it
        ("italic", r"\operatorname{Cov}(X)", "Cov"),  # an italic run read as a name: a product
        ("italic", r"\operatorname{Cov}(X)\operatorname{Cov}", "Cov"),
        ("bold", r"\mathrm{rref}", "ref"),  # a font still says its style
    ],
)
def test_a_name_the_reading_marks_agrees_with_upright_or_bold_glyphs_not_italic(
    page, latex, differ
):
    word = "rref" if "rref" in latex else "Cov"
    glyphs = g(word, page) + g("(X)", "italic")
    assert sorted(set(rows(glyphs, latex))) == sorted(set(differ))


# ------------------------------------------------------- the style of one glyph


def char(c: str, font: str, flags: int = 0) -> _Char:
    return _Char(c, 0, 0, 5, 8, 8, 10, font, flags)


@pytest.mark.parametrize(
    ("c", "font", "flags", "style"),
    [
        ("x", "ABCDEF+CMMI10", 0, "italic"),
        ("d", "ABCDEF+CMR10", 0, "upright"),
        ("v", "ABCDEF+CMBX12", 16, "bold"),
        ("v", "ABCDEF+CMMIB10", 0, "bold-italic"),
        ("L", "ABCDEF+CMSY10", 0, "script"),
        ("R", "ABCDEF+MSBM10", 0, "double-struck"),
        ("a", "Times-Italic", 2, "italic"),
        ("a", "Times-Roman", 0, "upright"),
        ("a", "Times-Bold", 16, "bold"),
        ("a", "Times-BoldItalic", 18, "bold-italic"),
        ("\U0001d465", "CambriaMath", 0, "italic"),
        ("\U0001d41d", "CambriaMath", 0, "bold"),
        ("A", "ABCDEF+LMMathSymbols10-Regular", 6, None),  # calligraphic, flagged italic
        ("a", "ABCDEF+MysteryFont", 0, None),
        ("a", "CourierNew", 8, None),
        ("5", "ABCDEF+CMR10", 0, None),
        ("α", "ABCDEF+CMMI10", 0, None),
    ],
)
def test_the_style_of_a_printed_letter(c, font, flags, style):
    assert glyph_style(char(c, font, flags)) == style


# ------------------------------------------------------------- Element.glyphs


# ----------------------------------------------------- a real page and the step

PAGE_W, PAGE_H = 612, 792


def line_pdf() -> bytes:
    """`where x = 2 m/k is the period`, the formula in Times-Italic and a bold upright v and a
    bold italic w after it."""
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text((72, 400), "where ", fontsize=11, fontname="Times-Roman")
    x = 72 + pymupdf.get_text_length("where ", "Times-Roman", 11)
    page.insert_text((x, 400), "x = 2 m/k", fontsize=11, fontname="Times-Italic")
    x += pymupdf.get_text_length("x = 2 m/k", "Times-Italic", 11)
    page.insert_text((x, 400), " is the period of ", fontsize=11, fontname="Times-Roman")
    page.insert_text((72, 430), "vector ", fontsize=11, fontname="Times-Roman")
    x = 72 + pymupdf.get_text_length("vector ", "Times-Roman", 11)
    page.insert_text((x, 430), "v", fontsize=11, fontname="Times-Bold")
    page.insert_text((x + 20, 430), "w", fontsize=11, fontname="Times-BoldItalic")
    page.insert_text((x + 40, 430), "d", fontsize=11, fontname="Times-Roman")
    return doc.tobytes()


def span_of(pdf: bytes, text: str, *, y: float = 400) -> Element:
    """An inline element over the glyphs of `text` on the line at `y`."""
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    hits = doc[0].search_for(text, quads=False)
    assert hits, text
    rect = min(hits, key=lambda r: abs(r.y1 - y))
    doc.close()
    return Element(
        id="p1-e1",
        kind=Kind.EQUATION,
        page=0,
        bbox=(rect.x0, rect.y0, rect.x1, rect.y1),
        order=0,
        display="inline",
        text=text,
    )


@pytest.fixture
def pdf():
    layout.release()
    yield line_pdf()
    layout.release()


def with_glyphs(pdf: bytes, element: Element, *, facts: bool = False) -> Element:
    glyphs = layout.line_glyphs(pdf, element, (72, 540), facts=facts)
    return element.model_copy(update={"glyphs": glyphs})


def answer(latex: str):
    def respond(req):
        return {"is_equation": True, "latex": latex, "confidence": 0.95}

    return lambda req: respond(req)


def run(element: Element, latex: str, **settings):
    client = FakeVisionClient(responders={"equation": answer(latex)})
    return transcribe(element, b"\x89PNG", client=client, settings=make_settings(**settings))


def failed_codes(fix) -> set[str]:
    return {c.code for c in fix.checks if not c.passed and c.code}


def test_an_extended_reading_is_no_symbol_mismatch_once_the_glyphs_are_known(pdf):
    element = span_of(pdf, "x = 2")
    latex = r"x = 2\frac{m}{k}"
    assert "symbol_mismatch" in failed_codes(run(element, latex))  # the box alone: a difference
    fix = run(with_glyphs(pdf, element), latex)
    assert failed_codes(fix) == set()
    assert fix.review != "required"


def test_an_extended_reading_with_a_wrong_letter_is_still_a_decision(pdf):
    fix = run(with_glyphs(pdf, span_of(pdf, "x = 2")), r"x = 2\frac{m}{j}")
    assert "symbol_mismatch" in failed_codes(fix)
    assert fix.review == "required"


def test_signs_and_numbers_are_checked_against_the_extent_too(pdf):
    # "x = 2 m/k" read as "x = -2 m/k": a sign the extent shows is not there
    fix = run(with_glyphs(pdf, span_of(pdf, "x = 2")), r"x = -2\frac{m}{k}")
    assert "sign_mismatch" in failed_codes(fix)
    # ... and a reading with the wrong letters never gets that far
    assert "symbol_mismatch" not in failed_codes(fix)


def test_a_bold_italic_vector_read_as_bold_upright_is_written_as_the_page_has_it(pdf):
    # `w` is Times-BoldItalic on the page; the reading says \mathbf (bold upright)
    fix = run(with_glyphs(pdf, span_of(pdf, "w", y=430)), r"\mathbf{w}")
    assert fix.equation is not None and fix.equation.latex == r"\boldsymbol{w}"
    assert failed_codes(fix) == set()


@pytest.mark.parametrize("facts", [True, False])
def test_the_request_carries_the_files_characters_only_with_the_setting_on(pdf, facts):
    # `w` is Times-BoldItalic on the page, with `v` before it; the reading says \mathbf{w}
    element = with_glyphs(pdf, span_of(pdf, "w", y=430), facts=facts)
    reply = {"is_equation": True, "latex": r"\mathbf{w}", "confidence": 0.95}
    client = FakeVisionClient(
        responders={
            "equation": lambda req: (
                reply | {"characters_differ": True, "difference": "w is bold italic"}
                if "<file_characters>" in (req.context_text or "")
                else reply
            )
        }
    )
    settings = make_settings(equation_file_facts=facts)
    fix = transcribe(element, b"\x89PNG", client=client, settings=settings)
    request = client.requests[0]
    assert ("<file_characters>" in (request.context_text or "")) is facts
    assert ("The file's characters" in request.instructions) is facts
    assert ("+equation_file-" in request.prompt_version) is facts
    assert fix.equation is not None
    assert fix.equation.file_difference == ("w is bold italic" if facts else None)
    assert fix.equation.restyled == (["bold_italic"] if facts else [])  # counted for the arm
    if facts:
        assert "unmapped characters in the box: 0 of 1" in (request.context_text or "")
        assert "bold italic: \U0001d498" in (request.context_text or "")  # as the file writes it
    else:
        assert element.glyphs is not None and not element.glyphs.how  # nothing new is read


def test_a_bold_upright_vector_read_as_bold_italic_is_a_decision(pdf):
    # `v` is Times-Bold on the page
    fix = run(with_glyphs(pdf, span_of(pdf, "v", y=430)), r"\boldsymbol{v}")
    assert "glyph_style_mismatch" in failed_codes(fix)
    assert fix.review == "required"


def test_an_upright_d_read_as_italic_is_a_decision_and_the_right_reading_is_not(pdf):
    element = with_glyphs(pdf, span_of(pdf, "d", y=430))
    fix = run(element, "d")
    assert "glyph_style_mismatch" in failed_codes(fix)
    assert fix.review == "required"
    right = run(element, r"\mathrm{d}")
    assert failed_codes(right) == set()


# ------------------------------------------------ bold italic from the glyph's font

BOLD_W = "\U0001d430"  # what the text layer says of LMMathItalic10-Bold: bold, not bold italic


def test_a_lone_bold_letter_in_a_bold_italic_face_is_fixed_without_a_model():
    from readablestem.pipeline import notation_memory

    element = Element(
        id="p1-e1",
        kind=Kind.EQUATION,
        page=0,
        bbox=(0, 0, 9, 9),
        order=0,
        text=BOLD_W,
        display="inline",
        reasons=[notation_memory.BOLD_LETTER_REASON],
    )
    plain = notation_memory.bold_letter_fix(element)
    assert plain is not None and plain.equation is not None
    assert plain.equation.latex == r"\mathbf{w}"
    glyphs = GlyphContext(span=GlyphContext.encode([(BOLD_W, "bold-italic")]))
    fix = notation_memory.bold_letter_fix(element.model_copy(update={"glyphs": glyphs}))
    assert fix is not None and fix.equation is not None
    assert fix.equation.latex == r"\boldsymbol{w}"


# ---------------------------------------------------- a box that took in more than the formula


def run_two_models(element: Element, cheap: str, main: str):
    """The cheap model reads first; its reading fails the box check, so the main model reads too."""
    settings = make_settings()
    answers = {settings.cheap_model: cheap, settings.main_model: main}
    client = FakeVisionClient(
        responders={
            "equation": lambda req: {
                "is_equation": True,
                "latex": answers[req.model],
                "confidence": 0.85,
            }
        }
    )
    return transcribe(element, b"\x89PNG", client=client, settings=settings)


FORMULA = r"x = 2\frac{m}{k}"


@pytest.mark.parametrize(
    ("box", "cheap", "main", "kept"),
    [
        ("x = 2 m/k is", FORMULA, FORMULA, True),  # both left out the box's "is"
        ("x = 2 m/k is", r"x = 3\frac{m}{k}", FORMULA, False),  # the models disagree: a mismatch
        ("x = 2 m/k is", "x", "x", False),  # most of the box left out: that is no end of a box
        ("x = 2 m/k is t", FORMULA, FORMULA, True),  # three left out, and fewer than are kept
        ("k is", "k", "k", True),  # more left out than kept, but only two: a short formula
    ],
)
def test_a_run_both_models_leave_out_at_the_boxs_end_is_not_a_symbol_mismatch(
    pdf, box, cheap, main, kept
):
    # the box holds the second word of the line (or the start of the third); the formula does not
    fix = run_two_models(span_of(pdf, box), cheap, main)
    codes = failed_codes(fix)
    if kept:
        assert codes == {"box_ends"}
        assert fix.review == "required"
        assert (
            fix.confidence == 0.85
        )  # the signs and letters were compared with the rest of the box
        assert fix.equation is not None
    else:
        assert codes & {"symbol_mismatch", "text_layer_mismatch"}
        assert "box_ends" not in codes


# ----------------------------------------- a formula the PDF draws as outlines (wave 14)
# The PDF below is drawn from the shipped table's own glyph outlines (the outline decode names
# a mark by an exact match of its points), set among typed words as OpenStax sets its maths.


@functools.cache
def outline_table() -> dict:
    path = resources.files("readablestem.pipeline") / "data" / "outline-glyphs"
    with gzip.open(str(path / "outline-glyphs.json.gz"), "rt", encoding="utf-8") as fh:
        return json.load(fh)


def draw_glyph(
    page, char: str, style: str, x: float, base: float, size: float, stretched: float = 0.0
) -> float:
    """The table's outline of `char` in `style` with its left edge at `x` and its baseline at
    `base`; the width drawn (`stretched`: the shortest class of `char` taller than this many
    font units, the bracket MathJax sets round a fraction). The points are taken as cubic
    segments, so that all of them are points of the drawing (and the path curves, as a letter
    does)."""
    table = outline_table()
    classes = table["classes"]
    ids = {i for i, c in enumerate(classes) if c[0] == char and c[1] == style and not c[4]}
    if stretched:
        tall = [i for i, c in enumerate(classes) if c[0] == char and not c[4] and c[5] > stretched]
        ids = {min(tall, key=lambda i: classes[i][5])}
    _, contours = next(g for g in table["glyphs"] if g[0] in ids)
    left = min(px for c in contours for px, _ in c)
    right = max(px for c in contours for px, _ in c)
    scale = size / 1000
    shape = page.new_shape()
    for contour in contours:
        pts = [(x + (px - left) * scale, base + py * scale) for px, py in contour]
        if len(pts) <= 4:
            shape.draw_polyline(pts)
            continue
        at = 0
        while at + 3 < len(pts):
            shape.draw_bezier(*pts[at : at + 4])
            at += 3
        if at + 1 < len(pts):
            shape.draw_polyline(pts[at:])
    shape.finish(fill=(0, 0, 0), color=None, even_odd=True, closePath=True)
    shape.commit()
    return (right - left) * scale


def draw_rule(page, x0: float, x1: float, y: float) -> None:
    shape = page.new_shape()
    shape.draw_rect(pymupdf.Rect(x0, y, x1, y + 0.6))
    shape.finish(fill=(0, 0, 0), color=None)
    shape.commit()


def draw_marks(page, x: float, base: float, marks: list, size: float = 11.0) -> float:
    """`marks` from `x`: (char, style) set on the baseline; ("frac", numerator, denominator[,
    points up, points down, size factor]),
    ("over", char, style) with a rule above, ("sup", char, style) raised and small, ("raised",
    char, style, points) off its line, ("stretched", char, points[, least height[, size
    factor]]) a bracket set round a fraction and so off the line, or ("junk",) a contour
    that is no glyph. Returns the right edge."""
    for mark in marks:
        kind = mark[0]
        if kind == "frac":
            _, top, bottom, *where = mark
            lift, drop, grown = (*where, 6.0, 6.4, 0.9)[:3]
            wide = max(
                draw_marks(pymupdf.open().new_page(), 0, 100, m, size * grown)
                for m in (top, bottom)
            )
            draw_rule(page, x, x + wide + 2, base - 3.6)
            draw_marks(page, x + 1, base - lift, top, size * grown)
            draw_marks(page, x + 1, base + drop, bottom, size * grown)
            x += wide + 5
        elif kind == "over":
            width = draw_glyph(page, mark[1], mark[2], x, base, size)
            draw_rule(page, x - 0.5, x + width + 0.5, base - 9.2)
            x += width + 3
        elif kind == "sup":
            x += draw_glyph(page, mark[1], mark[2], x, base - 4.5, size * 0.7) + 1.5
        elif kind == "raised":
            x += draw_glyph(page, mark[1], mark[2], x, base - mark[3], size) + 3
        elif kind == "stretched":
            lift, tall, grown = (*mark[2:], 1100.0, 1.0)[:3]
            x += draw_glyph(page, mark[1], UP, x, base - lift, size * grown, stretched=tall) + 1
        elif kind == "junk":
            shape = page.new_shape()
            shape.draw_bezier((x, base), (x + 4, base - 9), (x + 1, base - 2), (x + 5, base - 4))
            shape.draw_bezier((x + 5, base - 4), (x + 6, base - 1), (x + 2, base + 3), (x, base))
            shape.finish(fill=(0, 0, 0), color=None)
            shape.commit()
            x += 8
        else:
            x += draw_glyph(page, mark[0], mark[1], x, base, size) + 3
    return x


IT, UP = "italic", "upright"
TAIL = " is the value of the quantity here."
OUTLINED_ROWS = {  # name: (typed before in (text, font), the drawn marks)
    "minus": (
        [("so ", "helv")],
        [("T", IT), ("−", UP), ("frac", [("x", IT)], [("2", UP)]), ("x", IT), ("sup", "2", UP)],
    ),
    "overline": ([("so ", "helv")], [("over", "x", IT), ("-", UP)]),  # and a word hyphen
    "refused": ([("so ", "helv")], [("x", IT), ("raised", "−", UP, 3.5), ("2", UP)]),
    "unmatched": ([("so ", "helv")], [("x", IT), ("junk",), ("2", UP)]),
    "ring": ([("so ", "helv")], [("x", IT), ("∘", UP), ("x", IT)]),
    "arrow": ([("so ", "helv")], [("x", IT), ("→", UP), ("⎯", UP), ("x", IT)]),
    "double": ([("so ", "helv")], [("C", UP), ("═", UP), ("O", UP)]),
    "shaft": ([("so ", "helv")], [("x", IT), ("⎯", UP), ("x", IT)]),
    "bar": ([("so ", "helv")], [("x", IT), ("|", UP), ("y", IT)]),
    "long": ([("so ", "helv")], [("x", IT), ("←", UP), ("⎯", UP), ("→", UP), ("x", IT)]),
    "capital": ([("so ", "helv")], [("x", IT), ("Φ", UP), ("x", IT)]),
    "twice": ([("so ", "helv"), ("F", "symb"), (" ", "helv")], [("Φ", UP)]),
    "comma": ([("so ", "helv")], [("x", IT), ("2", UP), (",", UP)]),  # the sentence's comma
    "bracket": ([("so ", "helv")], [("(", UP), ("x", IT), ("−", UP), ("2", UP), (".", UP)]),
    "typed": (
        [("so ", "helv"), ("f(x) =", "tiit"), (" ", "helv")],
        [("frac", [("x", IT)], [("2", UP)])],
    ),
    "typedcomma": (  # typed characters and a drawn fraction, then the sentence's comma
        [("so ", "helv"), ("f(x) =", "tiit"), (" ", "helv")],
        [("frac", [("x", IT)], [("2", UP)]), (",", UP)],
    ),
    "typedbracket": (  # a bracket typed after the drawn marks, its partner in the next sentence
        [("so ", "helv"), ("f", "tiit")],
        [("x", IT), ("2", UP)],
        [("(", "tiit")],
    ),
    "sign": ([("so ", "helv")], [("-", UP), ("3", UP), ("x", IT)]),  # a hyphen before a digit
    "keptcomma": (  # a typed glyph stands beyond the drawn comma: layout cannot move it
        [("so ", "helv")],
        [("x", IT), ("2", UP)],
        [("y", "tiit")],
        [(",", UP)],
    ),
    "stretched": (  # a stretched bracket, set off the baseline, and the full stop after it
        [("so ", "helv")],
        [("x", IT), ("2", UP), ("stretched", ")", 1.65), (".", UP)],
    ),
}  # fmt: skip


def outlined_page() -> tuple[bytes, dict[str, float]]:
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H + 100)  # the rows are many
    baselines: dict[str, float] = {}
    y = 80.0
    for name, (typed, marks, *rest) in OUTLINED_ROWS.items():
        x = 72.0
        for text, font in typed:
            page.insert_text((x, y), text, fontsize=11, fontname=font)
            x += pymupdf.get_text_length(text, font, 11)
        x = draw_marks(page, x + 2, y, marks)
        late = rest[1] if len(rest) > 1 else []  # drawn after the typed text, left of it
        beyond = draw_marks(pymupdf.open().new_page(), x, y, late) - x
        start = x
        for text, font in rest[0] if rest else []:  # typed after the drawn marks
            page.insert_text((x - 1 + beyond, y), text, fontsize=11, fontname=font)
            x += pymupdf.get_text_length(text, font, 11)
        if late:
            draw_marks(page, start, y, late)
            x += beyond
        page.insert_text((x + 2, y), TAIL, fontsize=11)
        page.insert_text(
            (72, y + 16), "Another line of the same paragraph is set below.", fontsize=11
        )
        baselines[name] = y
        y += 34
    y += 50  # a display formula on a line of its own, with its number drawn beside it
    end = draw_marks(page, 250, y, [("x", IT), ("−", UP), ("2", UP)])
    draw_marks(page, end + 9, y, [("(", UP), ("1", UP), (".", UP), ("2", UP), (")", UP)])
    page.insert_text(
        (72, y - 40), "The paragraph above this display formula has words in it.", fontsize=11
    )
    page.insert_text(
        (72, y + 40), "The paragraph below this display formula has words in it.", fontsize=11
    )
    baselines["display"] = y
    return doc.tobytes(), baselines


@pytest.fixture(scope="module")
def outlined():
    layout.release()
    pdf, baselines = outlined_page()
    found = {}
    for e in layout.analyze(pdf).elements:
        if e.kind is Kind.EQUATION:
            name = min(baselines, key=lambda k: abs(baselines[k] - e.bbox[3]))
            glyphs = layout.line_glyphs(pdf, e, (72, 540), facts=False)
            found[name] = e.model_copy(update={"glyphs": glyphs})
    layout.release()
    return found


# (row, the model's reading, how the step takes it): the reading is the whole answer; every
# row is a different formula, so what a reading is compared with is the row's own characters.
OUTLINED_READINGS = [
    ("minus", r"T-\frac{x}{2}x^{2}", "passes"),  # a minus, a bar, a script, a look-alike letter
    ("minus", r"T+\frac{x}{2}x^{2}", "sign_mismatch"),  # a flipped sign
    ("minus", r"Τ-\frac{x}{2}x^{2}", "symbol_mismatch"),  # a Greek capital for the drawn Latin T
    ("overline", r"\bar{x}", "passes"),  # the rule over x is no character; the edge hyphen is prose
    ("refused", r"x-2", "no_text_layer"),  # the minus cannot be named: no check, a decision
    ("unmatched", r"x+2", "no_text_layer"),  # a contour no glyph has: the same
    ("ring", r"x\circ x", "passes"),
    ("arrow", r"x\to -x", "passes"),  # a ⎯ after a head that points right is a minus
    ("arrow", r"x\to x", "sign_mismatch"),
    ("arrow", r"x=-x", "sign_mismatch"),
    ("double", r"\mathrm{C}=\mathrm{O}", "passes"),
    ("shaft", r"x-x", "passes"),  # a lone ⎯ is a minus
    ("shaft", r"x+x", "sign_mismatch"),
    ("bar", r"x|y", "passes"),
    ("bar", r"x\mid y", "passes"),  # the divides sign for a drawn bar: the class's other member
    ("bar", r"x\mid z", "symbol_mismatch"),
    ("bar", "xy", "mark_mismatch"),  # the drawn bar is left out: no letter or sign differs
    ("bar", "x,y", "mark_mismatch"),  # a comma for the drawn bar
    ("ring", "xx", "mark_mismatch"),  # the drawn ring (a degree sign, a composition) is left out
    ("long", r"x\leftrightarrow x", "passes"),  # ← ⎯ → drawn side by side are one arrow
    ("capital", r"x\Phi x", "passes"),
    ("capital", "xФx", "passes"),  # the Cyrillic member of the drawn Φ's class
    ("twice", r"\Phi\Phi", "passes"),  # the same letter typed and drawn
    ("twice", "ФΦ", "symbol_mismatch"),  # only the drawn one has the Cyrillic member
    ("typed", r"f(x)=\frac{x}{2}", "passes"),  # typed `f(x) =` and a drawn fraction, together
    ("typed", r"f(y)=\frac{x}{2}", "symbol_mismatch"),  # the typed x is compared too
    ("typed", r"f(x)=\frac{x}{3}", "symbol_mismatch"),  # and the drawn 2
    ("keptcomma", "x2y,", "passes"),  # the comma it draws at its end stays in the reading
    ("display", r"x-2\quad(1.2)", "passes"),  # the number drawn beside it is taken out
    ("display", r"x+2\quad(1.2)", "sign_mismatch"),
]


@pytest.mark.parametrize(("row", "latex", "outcome"), OUTLINED_READINGS)
def test_a_formula_drawn_as_outlines_is_checked_against_the_characters_it_draws(
    outlined, row, latex, outcome
):
    # (the production profile: the glyphs are read, and a display's number is taken out)
    fix = run(outlined[row], latex, equation_glyph_checks=True, equation_glyph_reconcile=True)
    codes = failed_codes(fix) - {"number_dropped"}  # the display's number: a note, not a check
    if outcome == "passes":
        assert codes == set()
        assert fix.review != "required"
    else:
        assert outcome in codes
        assert fix.review == "required"
        assert (outcome == "no_text_layer") == ("no_text_layer" in codes)


def test_the_sentence_marks_a_formula_draws_in_its_ink_stay_in_the_paragraph(outlined):
    # MathJax draws the comma or full stop after a formula, the bracket it opens and the hyphen
    # of "x-axis" in the formula's ink: they are the paragraph's text, once, where they were
    # printed, and no part of the element (its box and its decode are what is left).
    import re

    from readablestem.config import Settings
    from readablestem.pipeline.run import convert_pdf

    pdf, _ = outlined_page()
    client = FakeVisionClient(responders={"equation": answer("x^{2}")})
    html = convert_pdf(pdf, settings=Settings(_env_file=None), client=client).result.html  # type: ignore[call-arg]
    text = re.sub(r"<math.*?</math>", "[M]", html, flags=re.S)
    assert len(re.findall(r"\[M\], is the value", text)) == 2  # drawn, and typed with the drawn
    assert len(re.findall(r"\(\[M\]\. is the value", text)) == 1
    assert len(re.findall(r"\[M\]\). is the value", text)) == 1  # past a stretched bracket
    # a typed bracket goes there too; an opening one is the next word's: "[M] (is", not "[M](" and
    # a closing one or a sentence mark is the word's before it, "[M]),"
    assert len(re.findall(r"\[M\] \(is the value", text)) == 1
    assert text.count(", is the value") == 2  # and no other paragraph has one
    # the hyphen of "x-intercept" joins its word: the blank after the formula is the text layer's
    assert len(re.findall(r"\[M\]-is the value", text)) == 1
    assert "[M] ," not in text
    # a hyphen at the left edge with a digit after it is a sign: it stays in the formula, and
    # the word before it is not joined to the formula
    assert "so-[M]" not in text
    assert "-" in {m.char for m in outlined["sign"].outline.marks}
    for name, left in (("comma", ","), ("bracket", "(."), ("stretched", ").")):
        marks = {m.char for m in outlined[name].outline.marks}
        assert not marks & set(left)
        assert outlined[name].outline.complete
    for name, left in (("typedcomma", ","), ("typedbracket", "(")):
        assert left not in (outlined[name].text or "")  # the typed characters of the element


# A two-line display: (char, style, x) on a baseline, with a fraction's tall brackets and rule.
STRAY_DISPLAY = [
    (207.7, [("S", IT, 236.8), ("=", UP, 268.2), ("(", UP, 279.9), ("1", UP, 283.6),
             ("2", UP, 287.7), ("−", UP, 294.6), ("3", UP, 303.5), (")", UP, 308.4),
             ("=", UP, 347.4), ("0", UP, 358.8), (".", UP, 364.1), ("4", UP, 366.1),
             ("0", UP, 370.9)]),
    (201.2, [("1", UP, 325.3)]),
    (214.3, [("3", UP, 322.1), ("0", UP, 326.8)]),
    (230.8, [("(", UP, 226.2), ("1", UP, 230.0), ("2", UP, 234.0), ("−", UP, 240.9),
             ("3", UP, 249.8), (")", UP, 254.8), ("=", UP, 263.2), ("1", UP, 275.4),
             ("1", UP, 280.2), ("=", UP, 289.4), ("w", IT, 300.7), ("i", IT, 307.0),
             ("d", IT, 310.0), ("t", IT, 316.0), ("h", IT, 319.5)]),
]  # fmt: skip


def test_a_drawn_formula_whose_box_holds_ink_no_picture_has_is_no_complete_decode():
    # Layout keeps some of this display's marks out of its picture (they become figures of their
    # own), yet they are inside its box, so the crop shows them: the decode lacks them.
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    for y in (150, 164, 270, 284):
        page.insert_text((72, y), "A paragraph of words around the display formula goes here.")
    for base, marks in STRAY_DISPLAY:
        for char, style, x in marks:
            draw_glyph(page, char, style, x, base, 9.6)
    draw_glyph(page, "(", UP, 314.7, 214.0, 26.0)
    draw_glyph(page, ")", UP, 333.9, 214.0, 26.0)
    draw_rule(page, 321.6, 332.0, 204.1)
    layout.release()
    (display,) = [e for e in layout.analyze(doc.tobytes()).elements if e.kind is Kind.EQUATION]
    layout.release()
    assert display.outline is not None
    assert not display.outline.complete
    assert "stray" in display.outline.causes


def test_a_formula_alone_on_the_wrapped_line_of_a_sentence_is_its_own_equation():
    # A sentence with a formula in it wraps, and the second line holds only a formula: the
    # clustering of drawings (12 pt) joins the ink of the two lines, which are 6 pt apart, and
    # the outlines' lines come from the drawing itself, since no typed row stands beside the
    # second. The first line's formula stays in its sentence and the second is a display
    # after it, each its own picture and in reading order. Each boundary between two lines is
    # decided on its own: two display lines under that sentence, with no words beside either,
    # are one display, not a display to a line.
    def equations(
        lines: int, first: list | None = None, leading: float = 14.0
    ) -> list[tuple[str, int, float]]:
        doc = pymupdf.open()
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((72, 100), "so", fontsize=11, fontname="helv")
        draw_marks(page, 90, 100, first or [("x", IT), ("−", UP), ("2", UP)])
        page.insert_text((190, 100), "solves", fontsize=11, fontname="helv")
        for n in range(lines):
            draw_marks(page, 90, 100 + leading * (n + 1), [("x", IT), ("+", UP), (str(n + 2), UP)])
        page.insert_text((72, 160), "The paragraph below has words in it.", fontsize=11)
        layout.release()
        found = layout.analyze(doc.tobytes()).elements
        layout.release()
        eqs = sorted((e for e in found if e.kind is Kind.EQUATION), key=lambda e: e.bbox[1])
        return [(e.display, int(e.bbox[1] // 10), e.bbox[3] - e.bbox[1]) for e in eqs]

    one = equations(1)
    assert [(d, y) for d, y, _ in one] == [("inline", 9), ("block", 10)]
    assert all(h < 12 for _, _, h in one)
    two = equations(2)
    assert [(d, y) for d, y, _ in two] == [("inline", 9), ("block", 10)]
    assert two[1][2] > 20

    # A bracket taller than the text is set on the maths axis, lower than the baseline of the
    # line it stands on (here 2.2 pt for the shortest size variant), and gives the size of the
    # text and no baseline: the line under it is 1.13 em away, one line of its own.
    # (drawn 1 % larger than the text, so that its size, the larger, is the one that fixes the
    # band's baseline)
    axis = [
        ("stretched", "(", -2.2, 1100.0, 1.01),
        ("x", IT), ("−", UP), ("2", UP),
        ("stretched", ")", -2.2, 1100.0, 1.01),
    ]  # fmt: skip
    assert [(d, y) for d, y, _ in equations(1, axis, 12.4)] == [("inline", 9), ("block", 10)]

    # A display-style fraction among words: its bar stands beside `x =` (one band with them),
    # its numerator 11.4 pt above the line, 0.7 em clear of the bar. Ink next to a thin rule on the
    # side of another band is its numerator: one formula.
    fraction = [
        ("x", IT), ("=", UP),
        ("frac", [("a", IT), ("+", UP), ("b", IT)], [("n", IT)], 11.4, 6.4, 1.0),
    ]  # fmt: skip
    assert [(d, y) for d, y, _ in equations(0, fraction)] == [("inline", 8)]

    # Numbered exercises that each hold a rule of their own stay lines: a rule joins two bands
    # only through ink next to it that is a fraction's numerator or denominator. The ink of the
    # line above is not (it is a line away, and its descenders may touch the bar of the next
    # line's root), and neither is anything at a root's bar (a radical sign at its left end).
    top, bottom = [("a", IT), ("+", UP), ("b", IT)], [("c", IT), ("−", UP), ("2", UP)]
    rows = {
        "fractions": (24, 3, [("x", IT), ("=", UP), ("frac", top, bottom, 3.4, 5.0, 1.0)]),
        "roots": (16, 2, [("y", IT), (",", UP), ("y", IT), ("√", UP), ("over", "x", IT)]),
    }
    for pitch, count, marks in rows.values():
        doc = pymupdf.open()
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((72, 80), "Evaluate each.", fontsize=11, fontname="helv")
        for n in range(count):
            page.insert_text((72, 120 + pitch * n), f"{n + 7}.", fontsize=11, fontname="helv")
            draw_marks(page, 100, 120 + pitch * n, marks)
        page.insert_text((72, 300), "The paragraph below has words in it.", fontsize=11)
        layout.release()
        found = layout.analyze(doc.tobytes()).elements
        layout.release()
        assert len([e for e in found if e.kind is Kind.EQUATION]) == count

    # Item tags and equation numbers are told from a formula's own characters. Two displays that
    # each have an equation number of their own beside them are two equations; one number for the
    # two lines is one display. Lettered parts, "(a)" and "(b)", are items of the text: each has
    # its own line (the tag at the left, as the list code reads it), and a tag typed beside a
    # drawn formula in a sentence is the sentence's, not part of the formula's span.
    def displays(tags: dict[float, str], x: float) -> list[int]:
        doc = pymupdf.open()
        page = doc.new_page(width=PAGE_W, height=PAGE_H)
        page.insert_text((72, 80), "The relations are", fontsize=11, fontname="helv")
        for n, y in enumerate((130, 144)):
            draw_marks(page, 200, y, [("x", IT), ("+", UP), (str(n + 2), UP)])
            if y in tags:
                page.insert_text((x, y), tags[y], fontsize=11, fontname="helv")
        page.insert_text((72, 200), "The paragraph below has words in it.", fontsize=11)
        layout.release()
        found = layout.analyze(doc.tobytes()).elements
        layout.release()
        return [int(e.bbox[3] - e.bbox[1]) for e in found if e.kind is Kind.EQUATION]

    assert len(displays({130: "(1)", 144: "(2)"}, 500)) == 2
    assert len(displays({130: "(1)"}, 500)) == 1
    assert len(displays({130: "(a)", 144: "(b)"}, 170)) == 2

    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text((72, 100), "Find the field: (a)", fontsize=11, fontname="helv")
    end = draw_marks(page, 160, 100, [("x", IT), ("−", UP), ("2", UP)])
    page.insert_text((end + 1, 100), ", (b)", fontsize=11, fontname="helv")
    draw_marks(page, end + 30, 100, [("x", IT), ("+", UP), ("3", UP)])
    layout.release()
    found = layout.analyze(doc.tobytes()).elements
    layout.release()
    assert [e.text for e in found if e.kind is Kind.EQUATION] == [None, None]
    sentence = next(e.text for e in found if e.kind is Kind.PARAGRAPH) or ""
    assert sentence.startswith("Find the field: (a) ⟦")

    # Typed words are never part of a formula's span: a sentence's "A" (the article, one letter
    # long and followed by a word) after a drawn symbol stays in the sentence, and the symbol's
    # box holds its own ink.
    doc = pymupdf.open()
    page = doc.new_page(width=PAGE_W, height=PAGE_H)
    page.insert_text((72, 100), "the object over a time interval", fontsize=11, fontname="helv")
    lead = pymupdf.get_text_length("the object over a time interval ", fontname="helv", fontsize=11)
    end = draw_marks(page, 72 + lead, 100, [("k", IT)])
    page.insert_text((end + 2.2, 100), "A calculator is used", fontsize=11, fontname="helv")
    end = draw_marks(page, end + 130, 100, [("y", IT), ("+", UP), ("3", UP)])
    page.insert_text((72, 160), "The paragraph below has words in it.", fontsize=11)
    layout.release()
    found = layout.analyze(doc.tobytes()).elements
    layout.release()
    sentence = next(e.text for e in found if e.kind is Kind.PARAGRAPH) or ""
    assert " A calculator is used " in sentence
    assert min(e.bbox[2] - e.bbox[0] for e in found if e.kind is Kind.EQUATION) < 8
