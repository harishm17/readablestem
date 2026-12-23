"""A reading is checked against the glyphs it covers, and its letter styles against the fonts.

Extent: a reading of the line goes on past the box (`T = 2\\pi` boxed, `\\sqrt{m/k}` after
it), so the text layer of the box alone is the wrong thing to compare it with
(`text_layer_compare.extend_text_layer`, `layout.line_glyphs`, `Element.glyphs`).
Styles: the letters of a reading against the style of each glyph (CMMIB is bold italic, CMBX bold
upright, CMR upright, CMMI italic, MSBM double-struck): `compare_letter_styles`.
"""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import Element, GlyphContext, Kind
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import layout
from readablestem.pipeline import text_layer_compare as tl
from readablestem.pipeline.equation_step import (
    transcribe,
)
from readablestem.pipeline.run import convert_pdf
from steps_support import make_settings


def g(text: str, style: str | None = "italic") -> list[tuple[str, str | None]]:
    return [(c, style if c.isalpha() else None) for c in text]


def rows(glyphs, latex):
    return [r.letter for r in tl.compare_letter_styles(glyphs, latex)]


@pytest.mark.parametrize(
    ("page", "latex", "differ"),
    [
        ("upright", r"\operatorname{Cov}(X)", ""),
        ("bold", r"\operatorname{rref}", ""),  # the reading does not say the weight of a name
        ("upright", r"\operatorname{\mathbf{Cov}}", ""),  # nor does a font inside it
        ("italic", r"\operatorname{Cov}(X)", "Cov"),  # an italic run read as a name: a product
        ("bold", r"\mathrm{rref}", "ref"),  # a font still says its style
    ],
)
def test_a_name_the_reading_marks_agrees_with_upright_or_bold_glyphs_not_italic(
    page, latex, differ
):
    word = "rref" if "rref" in latex else "Cov"
    glyphs = g(word, page) + g("(X)", "italic")
    assert sorted(set(rows(glyphs, latex))) == sorted(set(differ))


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


def with_glyphs(pdf: bytes, element: Element) -> Element:
    glyphs = layout.line_glyphs(pdf, element, (72, 540))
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


def test_an_extended_reading_with_a_wrong_letter_is_still_a_decision(pdf):
    fix = run(with_glyphs(pdf, span_of(pdf, "x = 2")), r"x = 2\frac{m}{j}")
    assert "symbol_mismatch" in failed_codes(fix)
    assert fix.review == "required"


def test_a_bold_upright_vector_read_as_bold_italic_is_a_note(pdf):
    # `v` is Times-Bold on the page; a style is a heuristic about a font, so it is a note
    fix = run(with_glyphs(pdf, span_of(pdf, "v", y=430)), r"\boldsymbol{v}")
    assert "glyph_style_mismatch" in failed_codes(fix)
    assert fix.review == "optional"


# ------------------------------------------------ a font that stores a sign under a wrong name


def read_rules(rules: list[str], readings: list[str], equals: str, plus: str = "+"):
    """What the readings of a page of formulas ask, and its notes on misnamed signs; `equals`
    and `plus` are the characters the page's fonts store for those signs."""
    doc = pymupdf.open()
    page = doc.new_page()
    for k, rule in enumerate(rules):
        x, y = 250.0, 100 + 60 * k
        lead = "We then have, for every one of the cases that were given above, this rule:"
        page.insert_text((72, y), lead, fontsize=11, fontname="Times-Roman")
        left, right = rule.replace(" ", "").replace("+", plus).split("=")
        for text, font in ((left, "Times-Italic"), (equals, "Courier"), (right, "Times-Italic")):
            page.insert_text((x, y + 28), text, fontsize=11, fontname=font)
            x += pymupdf.get_text_length(text, font, 11) + 4
    given = iter(readings)
    client = FakeVisionClient(responders={"equation": lambda req: answer(next(given))(req)})
    result = convert_pdf(
        doc.tobytes(), settings=make_settings(), client=client, concurrency=1
    ).result
    asked = {f.equation.latex: f.review for f in result.fixes if f.equation is not None}
    return asked, [n.count for n in result.notices if n.code == "signs_misnamed"]


def test_a_sign_every_formula_contradicts_is_one_note_and_a_wrong_digit_still_asks():
    """The four formulas print an equals sign their font calls "¼" (as journals' maths fonts
    do): no formula asks about it, and the one with a misread digit still does."""
    rules = ["E = k + 7", "F = q + r", "G = h + 5", "H = m + n"]
    asked, notes = read_rules(rules, ["E = k + 1", *rules[1:]], "¼")
    assert asked == {"E = k + 1": "required", **dict.fromkeys(rules[1:], "none")}
    assert notes == [4]


@pytest.mark.parametrize("plus", ["+", "!"])
def test_a_character_every_reading_drops_is_the_readings_fault_and_not_the_fonts(plus):
    # (with "!" stored for the plus, each reading has a sign the PDF's text lacks, elsewhere)
    rules = ["E = k + m7", "F = q + n7", "G = h + r7"]
    readings = [rule.replace("7", "") for rule in rules]
    asked, notes = read_rules(rules, readings, "=", plus)
    assert set(asked.values()) == {"required"} and notes == []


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
