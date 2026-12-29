"""A reading is checked against the glyphs it covers, and its letter styles against the fonts.

Extent: a reading of the line goes on past the box (`T = 2\\pi` boxed, `\\sqrt{m/k}` after
it), so the text layer of the box alone is the wrong thing to compare it with
(`text_layer_compare.extend_text_layer`, `Element.glyphs`).
Styles: the letters of a reading against the style of each glyph (CMMIB is bold italic, CMBX bold
upright, CMR upright, CMMI italic, MSBM double-struck): `compare_letter_styles`.
"""

from __future__ import annotations

import pytest

from readablestem.core.types import Element, GlyphContext, Kind
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import text_layer_compare as tl
from readablestem.pipeline.equation_step import transcribe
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


# ----------------------------------------------------- the step, on a stored job's glyphs


def inline(text: str, **glyphs: str) -> Element:
    """An inline element as a stored job holds it: its text, and the glyphs under the box
    (`span`) and to the right of it (`after`), as `GlyphContext` writes them."""
    return Element(
        id="p1-e1",
        kind=Kind.EQUATION,
        page=0,
        bbox=(100, 390, 130, 402),
        order=0,
        display="inline",
        text=text,
        glyphs=GlyphContext(**glyphs),
    )


def answer(latex: str):
    def respond(req):
        return {"is_equation": True, "latex": latex, "confidence": 0.95}

    return lambda req: respond(req)


def run(element: Element, latex: str, **settings):
    client = FakeVisionClient(responders={"equation": answer(latex)})
    return transcribe(element, b"\x89PNG", client=client, settings=make_settings(**settings))


def failed_codes(fix) -> set[str]:
    return {c.code for c in fix.checks if not c.passed and c.code}


def test_an_extended_reading_with_a_wrong_letter_is_still_a_decision():
    # `x = 2 m/k` on the page, `x = 2` in the box
    element = inline(
        "x = 2", span=GlyphContext.encode(g("x=2")), after=GlyphContext.encode(g("m/k"))
    )
    assert "symbol_mismatch" not in failed_codes(run(element, r"x = 2\frac{m}{k}"))
    fix = run(element, r"x = 2\frac{m}{j}")
    assert "symbol_mismatch" in failed_codes(fix)
    assert fix.review == "required"


def test_a_bold_upright_vector_read_as_bold_italic_is_a_note():
    # `v` is Times-Bold on the page; a style is a heuristic about a font, so it is a note
    bold_v = "\U0001d42f"
    element = inline(bold_v, span=GlyphContext.encode([(bold_v, "bold")]))
    fix = run(element, r"\boldsymbol{v}")
    assert "glyph_style_mismatch" in failed_codes(fix)
    assert fix.review == "optional"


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
