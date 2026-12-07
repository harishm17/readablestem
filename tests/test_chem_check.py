# ruff: noqa: RUF001, E501
"""A chemistry reading's species against the PDF's text layer (`pipeline.chem_check`):
what it catches (a neighbour word taken into a formula, a reaction cut mid-way, a subscript
read as a coefficient, a flipped charge sign, a state, an arrow, an element), what it leaves
alone (right readings, however the text layer breaks a formula, and everything that is not
chemistry), and its place in the equation step and a reviewer's edit."""

from __future__ import annotations

import pytest

from readablestem.config import CHEAP_MODEL, MAIN_MODEL
from readablestem.core.types import Element, EquationFix, Fix, Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import chem_check as cc
from readablestem.pipeline.equation_step import transcribe
from readablestem.pipeline.validate import safe_latex_to_mathml
from readablestem.web import edit_check
from test_steps_support import equation_element, make_settings, use_fallback_router

SETTINGS = make_settings()


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def ml(latex: str) -> str:
    return safe_latex_to_mathml(latex, "block")


def kinds(text: str, latex: str) -> tuple[str, ...] | None:
    """None: the check does not apply; () : it agrees; else the kinds of difference."""
    diff = cc.compare_species(text, ml(latex))
    return None if diff is None else diff.kinds


AGCL = "Ag+(aq) + Cl−(aq) −→AgCl(s)"
AGCL_TEX = r"\text{Ag}^+\text{(aq)} + \text{Cl}^-\text{(aq)} \longrightarrow \text{AgCl}\text{(s)}"
PBCRO4 = "Pb2+(aq) + CrO4 2−(aq) −→PbCrO4(s)"
PBCRO4_TEX = (
    r"\text{Pb}^{2+}\text{(aq)} + \text{CrO}_4^{2-}\text{(aq)} \longrightarrow "
    r"\text{PbCrO}_4\text{(s)}"
)
WATER = "H2 O(𝑔) −→H2 O(𝑙)"
WATER_TEX = r"\text{H}_2\text{O}\text{(g)} \longrightarrow \text{H}_2\text{O}\text{(l)}"


# ------------------------------------------------------------------ right readings


@pytest.mark.parametrize(
    ("text", "latex"),
    [
        (AGCL, AGCL_TEX),
        # a list, with the comma and a label the text layer keeps
        (
            "(a) H2 O(𝑙) ⇌H+ (𝑎𝑞) + OH−(𝑎𝑞); (b) CO3 2−, F−",
            r"\text{(a) }\text{H}_2\text{O}\text{(l)} \rightleftharpoons \text{H}^+\text{(aq)} + "
            r"\text{OH}^-\text{(aq)}; \text{ (b) }\text{CO}_3^{2-}, \text{F}^-",
        ),
    ],
)
def test_a_right_reading_agrees(text, latex):
    assert kinds(text, latex) == ()


def test_the_order_of_species_on_one_side_of_an_arrow_is_not_compared():
    # a fraction's numerator and denominator come out of the text layer in an order of
    # their own
    text = "[H3O+][CH3CO2 −] [H3O+] 2 𝐾a = [CH3CO2H] ≈ [CH3CO2H]0"
    latex = (
        r"K_a = \frac{[\text{H}_3\text{O}^+][\text{CH}_3\text{CO}_2^-]}{[\text{CH}_3\text{CO}_2\text{H}]}"
        r" \approx \frac{[\text{H}_3\text{O}^+]^2}{[\text{CH}_3\text{CO}_2\text{H}]_0}"
    )
    assert kinds(text, latex) == ()


# ---------------------------------------------------------------------------- errors


IONIZATION = "H2 O(𝑙) ⇌H+ (𝑎𝑞) + OH−(𝑎𝑞)"
IONIZATION_TEX = (
    r"2\text{HO}\text{(l)} \rightleftharpoons \text{H}^+\text{(aq)} + \text{OH}^-\text{(aq)}"
)
SPLIT = "2 H2 O(𝑙) −→2 H2 (𝑔) + O2 (𝑔)"
SPLIT_TEX = r"\text{H}_2\text{O}\text{(l)} \rightarrow 2\text{H}_2\text{(g)} + \text{O}_2\text{(g)}"
HF = "HF(aq) ⇌H+ (aq) + F−(aq)"
HF_TEX = r"\text{HF}\text{(aq)} \rightarrow \text{H}^+\text{(aq)} + \text{F}^-\text{(aq)}"
PEROXIDE = "H2 O2 (l) −→H2 O(l) + O2 (g)"
PEROXIDE_TEX = (
    r"\text{H}_2\text{O}\text{(l)} \rightarrow \text{H}_2\text{O}\text{(l)} + \text{O}_2\text{(g)}"
)


@pytest.mark.parametrize(
    ("text", "latex", "kind"),
    [
        pytest.param(IONIZATION, IONIZATION_TEX, "coefficient", id="subscript-read-as-coefficient"),
        pytest.param(PEROXIDE, PEROXIDE_TEX, "elements", id="moved-count"),
    ],
)
def test_the_species_check_names_what_the_reading_got_wrong(text, latex, kind):
    diff = cc.compare_species(text, ml(latex))
    assert diff is not None and diff.kinds == (kind,)


# ------------------------------------------------------ where the check stays out


@pytest.mark.parametrize(
    ("text", "latex"),
    [
        ("x2 + y2 = r2", "x^2+y^2=r^2"),
        ("I(l) = V(g) / R", r"I(l) = V(g)/R"),
    ],
)
def test_text_that_is_not_chemistry_is_not_checked(text, latex):
    assert kinds(text, latex) is None


def test_a_reading_the_parser_cannot_use_is_not_a_failure():
    assert cc.compare_species(AGCL, "<math><mrow") is None


# ------------------------------------------------------------ in the equation step


def out(latex: str, confidence: float = 0.95) -> dict:
    return {"is_equation": True, "latex": latex, "confidence": confidence}


def by_model(**answers) -> FakeVisionClient:
    table = {MAIN_MODEL: answers.get("main"), CHEAP_MODEL: answers.get("cheap")}
    return FakeVisionClient(responders={"equation": lambda req: table[req.model]})


def run(client, element):
    return transcribe(element, b"\x89PNG crop", client=client, settings=SETTINGS)


@pytest.mark.parametrize(
    ("text", "latex"),
    [
        (PBCRO4, PBCRO4_TEX.replace(r"\text{CrO}_4^{2-}", r"\text{PbCrO}_4^{2-}")),
        (AGCL, AGCL_TEX.replace("^+", "^-", 1)),
    ],
    ids=["neighbour", "charge sign"],
)
def test_a_wrong_species_reading_is_a_required_decision(text, latex):
    fix = run(by_model(main=out(latex)), equation_element(text=text))
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert {c.code for c in fix.failed_checks} >= {"species_mismatch"}
    assert fix.equation is not None  # the proposal is kept for the person's decision
    assert fix.confidence == pytest.approx(0.95 * 0.6)


def test_an_answer_with_a_wrong_species_is_not_accepted():
    short = r"\text{Ag}^+\text{(aq)} + \text{Cl}^-\text{(aq)}"
    element = equation_element(text="Ag+(aq) + Cl−(aq)", display="inline")
    assert run(by_model(main=out(short)), element).status == Status.ACCEPTED
    wrong = run(by_model(main=out(short.replace("(aq)", "(s)", 1))), element)
    assert wrong.status == Status.NEEDS_REVIEW and wrong.review == "required"
    assert [c.model for c in wrong.calls] == [MAIN_MODEL]


def test_mathematics_gets_no_species_check():
    fix = run(by_model(main=out(r"v = 36\ \text{m/s}")), equation_element(text="𝑣 = 36 m/s"))
    assert all(c.name != "equation.text_layer_species" for c in fix.checks)


# ------------------------------------------------------------ a reviewer's edit


def edit_case(text: str, stored: str):
    element = Element(
        id="p1-e1", kind=Kind.EQUATION, page=0, bbox=(0, 0, 10, 10), order=1,
        text=text, font_size=10, display="block",
    )  # fmt: skip
    fix = Fix(
        element_id="p1-e1",
        kind=Kind.EQUATION,
        status=Status.NEEDS_REVIEW,
        equation=EquationFix(latex=stored, mathml=ml(stored), speech=""),
    )
    return element, fix


def test_an_edit_with_a_subscript_read_as_a_coefficient_is_a_meaning_level_difference():
    text = "H2 O(𝑙) ⇌H+ (𝑎𝑞) + OH−(𝑎𝑞)"
    stored = r"\text{H}_2\text{O}\text{(l)} \rightleftharpoons \text{H}^+\text{(aq)} + \text{OH}^-\text{(aq)}"
    element, fix = edit_case(text, stored)
    found = edit_check.check_equation_edit(
        element, fix, stored.replace(r"\text{H}_2", "2 \\text{H}", 1)
    )
    assert {c.code for c in found.failed} == {"species_mismatch"}
    assert found.meaning == ["The PDF has H2O(l) where your edit has 2 HO(l)."]


# ------------------------------------- a label over the arrow, MathML made by the converter
# (`safe_latex_to_mathml` writes the label as a bare child of the `mover`)


def _labelled(label: str) -> str:
    return r"\text{N}_2 + 3\text{H}_2 \xrightarrow{" + label + r"} 2\text{NH}_3"


@pytest.mark.parametrize("label", [r"\text{heat}", r"\Delta", r"\text{Fe}"])
def test_a_label_over_the_arrow_does_not_run_into_the_next_species(label):
    flat = cc.mathml_flat(ml(_labelled(label)))
    assert flat.endswith(" 2NH3") and "heat2" not in flat and "Fe2" not in flat
