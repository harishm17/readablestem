"""Sign and relation check between the PDF text layer and the transcription.

Review gap (2026-10-08): the symbol check compares letters, digits and Greek letters
only, so a dropped or flipped sign was accepted with nothing to review: e^{-λt} read as
e^{λt}, a = -9.8 read as a = 9.8, x ≤ 1 read as x < 1. Harish's decision: sign and
operator differences are meaning-level and need a decision (`sign_mismatch`, review
"required"); multiplication style (× vs · vs juxtaposition) stays out of it except for a
dot product read as a cross product; a lone bold digit stays a cosmetic style note.

Text layers here are what layout really reads: Chromium writes math-italic letters and
U+2212 for a minus, TeX's CMSY minus is U+2212 too, and Chromium prints a vector accent
as a standalone arrow and \\overline as U+2015.
"""

from __future__ import annotations

import unicodedata
from functools import cache
from pathlib import Path

import pytest

from readablestem.config import ANTHROPIC_CHEAP_MODEL as CHEAP_MODEL
from readablestem.config import ANTHROPIC_MAIN_MODEL as MAIN_MODEL
from readablestem.core.triage import tier_reasons
from readablestem.core.types import Element, Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step, signs
from readablestem.pipeline.equation_step import transcribe
from readablestem.pipeline.layout import Layout, analyze
from readablestem.pipeline.signs import compare_signs
from readablestem.pipeline.validate import safe_latex_to_mathml
from steps_support import equation_element, make_settings

FIXTURES = Path(__file__).parent / "fixtures" / "layout"
LATEX = FIXTURES / "latex"

PNG = b"\x89PNG equation crop"
SETTINGS = make_settings()

# Chromium-style text layers (math italic letters, U+2212 minus).
IT = {ch: unicodedata.lookup(f"MATHEMATICAL ITALIC SMALL {ch.upper()}") for ch in "abcdegtvwxy"}
IT_N = "\U0001d441"  # italic capital N
IT_LAMBDA = "\U0001d706"
MINUS = "−"


def mathml(latex: str, display: str = "block") -> str:
    return safe_latex_to_mathml(latex, display)  # type: ignore[arg-type]


def differs(text_layer: str | None, latex: str) -> tuple[str, ...] | None:
    result = compare_signs(text_layer, mathml(latex))
    return None if result is None else result.differs


# ------------------------------------------------------------------ flips and drops

FLIPS = [
    pytest.param(
        f"{IT_N}= {IT_N}0 {IT['e']}{MINUS}{IT_LAMBDA}{IT['t']}",
        r"N = N_0 e^{\lambda t}",
        (signs.MINUS,),
        id="decay-exponent-sign-dropped",
    ),
    pytest.param(
        f"{IT['x']}≤1",
        r"x < 1",
        (signs.LESS, signs.LESS_EQUAL),
        id="le-read-as-lt",
    ),
    pytest.param(
        f"{IT['a']}±{IT['b']}", r"a + b", (signs.PLUS, signs.PLUS_MINUS), id="pm-read-as-plus"
    ),
    # A plain-text page (no maths font): an ASCII hyphen-minus standing alone is a minus.
    pytest.param("a = -9.8 m/s2", r"a = 9.8\ \text{m/s}^2", (signs.MINUS,), id="ascii-minus"),
    # A dot product read as a cross product (bold vectors on both sides of the sign).
    pytest.param(
        "𝐯 = 𝛚 × 𝐫.",
        r"\mathbf{v} = \boldsymbol{\omega} \cdot \mathbf{r}.",
        (signs.VECTOR_PRODUCT,),
        id="cross-product-read-as-dot",
    ),
]


@pytest.mark.parametrize(("text_layer", "latex", "expected"), FLIPS)
def test_a_sign_or_relation_that_differs_is_found(text_layer, latex, expected):
    assert differs(text_layer, latex) == expected


# ------------------------------------------------------------------ must not flag

SAME = [
    # Hyphens in words: in \text{} they are skipped; in the PDF between two letters they
    # may be a hyphen, so they cannot make a flag.
    pytest.param("time-dependent 𝑣", r"\text{time-dependent } v", id="text-hyphen"),
    # An en dash between digits is a range, not a minus the reading lost.
    pytest.param("problems 1–3: 𝑥 = 2", r"x = 2", id="range"),
    # Multiplication style: ×, · and juxtaposition are the same for scalars.
    pytest.param("𝐹= 2.0 × 103 N · m", r"F = 2.0 \cdot 10^{3}\ \text{N m}", id="times-as-cdot"),
    # Chromium prints a vector accent as a standalone arrow, \overline as U+2015 and a
    # tilde accent as ~; TeX leaves combining accents. None of them is a sign.
    pytest.param(
        f"→{IT['d']}= →{IT['d']}{IT['g']}{MINUS} →{IT['d']}0",
        r"\vec{d} = \vec{d}_g - \vec{d}_0",
        id="chromium-vector-arrows",
    ),
    # TeX builds long arrows from a minus (or =) and an arrow.
    pytest.param(f"{IT['x']} {MINUS}→ 0", r"x \longrightarrow 0", id="tex-long-arrow"),
]


@pytest.mark.parametrize(("text_layer", "latex"), SAME)
def test_the_same_signs_do_not_flag(text_layer, latex):
    assert differs(text_layer, latex) == ()


# ------------------------------------------------------------------ arrows built from pieces
# Review 2026-10-08: TeX draws long and extensible arrows as a shaft of minus glyphs glued
# to a head, and a real minus can touch the same head. Deleting every minus glued to an
# arrow deleted real ones, so a correct answer needed a decision. Text layers below are
# what layout reads from Tectonic (Computer Modern), Chromium and KaTeX printouts.


# ------------------------------------------------------------------ the equation step


def out(latex: str, confidence: float = 0.95) -> dict:
    return {"is_equation": True, "latex": latex, "confidence": confidence}


def by_model(**answers) -> FakeVisionClient:
    table = {MAIN_MODEL: answers.get("main"), CHEAP_MODEL: answers.get("cheap")}
    return FakeVisionClient(responders={"equation": lambda request: table[request.model]})


def run(client: FakeVisionClient, element: Element):
    return transcribe(element, PNG, client=client, settings=SETTINGS)


def codes(fix) -> set[str]:
    return {c.code for c in fix.failed_checks if c.code}


DECAY = f"{IT_N}= {IT_N}0 {IT['e']}{MINUS}{IT_LAMBDA}{IT['t']}"


def test_a_sign_mismatch_needs_a_decision_and_lowers_the_confidence():
    fix = run(by_model(main=out(r"N = N_0 e^{\lambda t}")), equation_element(text=DECAY))
    assert codes(fix) == {"sign_mismatch"}
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert fix.confidence == pytest.approx(0.95 * equation_step.MEANING_MISMATCH_FACTOR)
    check = next(c for c in fix.checks if c.name == "equation.text_layer_signs")
    assert check.severity == "warning" and not check.passed
    assert tier_reasons(fix) == ["sign_mismatch"]
    assert fix.equation is not None  # the proposal stays for the reviewer to correct


def test_no_sign_check_against_a_text_layer_that_is_a_different_equation():
    # A strong symbol mismatch: the text layer is no evidence for the signs either.
    fix = run(by_model(main=out(r"E = -mc^2")), equation_element(text="F = ma"))
    assert codes(fix) == {"text_layer_mismatch"}
    assert all(c.name != "equation.text_layer_signs" for c in fix.checks)


# ------------------------------------------------------------------ PDF level: LaTeX


@cache
def layout_of(path: Path) -> Layout:
    return analyze(path.read_bytes())


def equation(layout: Layout, text: str) -> Element:
    """The equation whose text layer is `text` (spaces ignored)."""
    squeeze = "".join(text.split())
    found = [
        e
        for e in layout.elements
        if e.kind == Kind.EQUATION and "".join((e.text or "").split()) == squeeze
    ]
    assert len(found) == 1, (text, [e.text for e in layout.elements if e.kind == Kind.EQUATION])
    return found[0]


def test_latex_pdfs_cmsy_signs():
    element = equation(layout_of(LATEX / "calculus_notes.pdf"), "f(a + h) −f(a) f′(a) = lim h→0 h")
    right = r"f'(a) = \lim_{h \to 0} \frac{f(a + h) - f(a)}{h}"
    wrong = r"f'(a) = \lim_{h \to 0} \frac{f(a + h) + f(a)}{h}"
    # The text layer is trustworthy: the right answer has the same letters and digits.
    assert equation_step.text_layer_symbols_differ(element.text, mathml(right)) is False
    assert differs(element.text, right) == ()
    wrong_signs = differs(element.text, wrong)
    assert wrong_signs, wrong


# ------------------------------------------------------------------ PDF level: Chromium


def test_chromium_printed_pdfs():
    element = equation(layout_of(FIXTURES / "worked_example.pdf"), "𝑣𝑓= 𝑣0 + 𝑎𝑡 = 0 + 2 × 3 = 6")
    right = r"v_f = v_0 + at = 0 + 2 \cdot 3 = 6"  # \cdot for ×: cosmetic, no flag
    assert differs(element.text, right) == ()
    assert differs(element.text, r"v_f = v_0 - at = 0 + 2 \times 3 = 6")
