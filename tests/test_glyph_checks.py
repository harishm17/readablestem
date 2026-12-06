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
from readablestem.pipeline.equation_step import (
    transcribe,
)
from test_steps_support import make_settings, use_fallback_router


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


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


def run(element: Element, latex: str):
    client = FakeVisionClient(responders={"equation": answer(latex)})
    return transcribe(element, b"\x89PNG", client=client, settings=make_settings())


def failed_codes(fix) -> set[str]:
    return {c.code for c in fix.checks if not c.passed and c.code}


def test_an_extended_reading_with_a_wrong_letter_is_still_a_decision(pdf):
    fix = run(with_glyphs(pdf, span_of(pdf, "x = 2")), r"x = 2\frac{m}{j}")
    assert "symbol_mismatch" in failed_codes(fix)
    assert fix.review == "required"


def test_a_bold_upright_vector_read_as_bold_italic_is_a_decision(pdf):
    # `v` is Times-Bold on the page
    fix = run(with_glyphs(pdf, span_of(pdf, "v", y=430)), r"\boldsymbol{v}")
    assert "glyph_style_mismatch" in failed_codes(fix)
    assert fix.review == "required"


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
