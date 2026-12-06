"""Equation step with the page witness's reading (`FEATURE_PAGE_WITNESS`): agreement is a note
only (no lift, no lower review level: P(correct | agree) was 94.8% on the D2 oracle, under 97%;
it is a second reader, so a fallback answer it agrees with is not owed a main reading); a
disagreement is a required decision that shows both readings, the one nearer the extent's
glyphs first; a witness-only element and a differing extent are required decisions; with no
witness reading nothing changes."""

from __future__ import annotations

import pytest

from readablestem.config import CHEAP_MODEL, MAIN_MODEL
from readablestem.core.types import Element, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step
from readablestem.pipeline.equation_step import transcribe
from test_steps_support import equation_element, make_settings, use_fallback_router

PNG = b"\x89PNG equation crop"
SETTINGS = make_settings()


@pytest.fixture(autouse=True)
def _router(monkeypatch):
    use_fallback_router(monkeypatch)


def out(latex: str, confidence: float = 0.95) -> dict:
    return {"is_equation": True, "latex": latex, "confidence": confidence}


def by_model(*, main=None, cheap=None) -> FakeVisionClient:
    table = {MAIN_MODEL: main, CHEAP_MODEL: cheap}
    return FakeVisionClient(responders={"equation": lambda req: table[req.model]})


def element(
    *,
    text="x = 5",
    witness: str | None = None,
    status: str | None = "match",
    display="inline",
    witness_model: str = MAIN_MODEL,
) -> Element:
    return equation_element(display=display, text=text).model_copy(
        update={
            "witness_latex": witness,
            "witness_status": status if witness else None,
            "witness_model": witness_model if witness else None,
        }
    )


def run(client, el):
    return transcribe(el, PNG, client=client, settings=SETTINGS)


def models(client: FakeVisionClient) -> list[str]:
    return [r.model for r in client.requests]


def witness_checks(fix) -> dict[str, bool]:
    return {c.name: c.passed for c in fix.checks if c.name.startswith("equation.witness")}


# ------------------------------------------------------------------------------ no witness


# --------------------------------------------------------------------------------- agree


def test_agreement_lifts_nothing_and_only_stands_in_for_the_main_models_reading():
    """The main model's answer is read once, witness or not, and an agreeing witness lifts
    nothing. A fallback answer (the main model was down) is the only reading and asks; with an
    agreeing witness of the main model it is a second reading, so it is accepted at its own
    confidence; when the witness itself fell back to the cheap model there are two cheap
    readings, and it asks."""
    main = by_model(main=out("x = 5", 0.9))
    fix = run(main, element(witness="x = 5"))
    assert models(main) == [MAIN_MODEL]
    assert fix.status is Status.ACCEPTED and fix.confidence == pytest.approx(0.9)

    def down() -> FakeVisionClient:
        return FakeVisionClient(
            fail_models={MAIN_MODEL: "api_error"}, defaults={"equation": out("x = 5", 0.9)}
        )

    alone = run(down(), element())
    assert alone.status is Status.NEEDS_REVIEW
    assert "fallback_not_reread" in {c.code for c in alone.failed_checks}
    witnessed = run(down(), element(witness="x = 5"))
    assert witnessed.status is Status.ACCEPTED and witnessed.confidence == pytest.approx(0.9)
    twice_cheap = run(down(), element(witness="x = 5", witness_model=CHEAP_MODEL))
    assert twice_cheap.status is Status.NEEDS_REVIEW
    assert "fallback_not_reread" in {c.code for c in twice_cheap.failed_checks}


# ------------------------------------------------------------------------------ disagree


def test_a_disagreement_keeps_the_reading_nearer_the_glyphs_and_shows_the_other():
    """The text layer has 5; the crop (twice) read 6 and the witness read 5: the witness wins,
    the crop's reading is the other one, and a person decides."""
    client = by_model(main=out("x = 6", 0.97))
    fix = run(client, element(text="x = 5", witness="x = 5"))
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert fix.equation is not None
    assert fix.equation.latex == "x = 5"
    assert (fix.equation.other_latex, fix.equation.other_source) == ("x = 6", "crop")
    assert witness_checks(fix)[equation_step.WITNESS_READING] is False
    assert equation_step.WITNESS_MISMATCH_CODE in {c.code for c in fix.failed_checks}


def test_a_glyph_tie_keeps_the_crop_and_is_still_a_required_decision_with_both_readings():
    """Against the text layer "a b" the crop's "a c" and the witness's "a d" are equally far."""
    client = by_model(main=out("a c", 0.97))
    fix = run(client, element(text="a b", witness="a d"))
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert fix.equation is not None and fix.equation.latex == "a c"
    assert (fix.equation.other_latex, fix.equation.other_source) == ("a d", "page_witness")


def test_a_slash_in_the_glyphs_breaks_a_tie_on_the_letters_for_the_witness():
    """The page writes "-2/3". The crop read a fraction, the witness the slash: the letters
    tie, the slash decides for the witness, and the crop's reading is the other one (still a
    required decision). E1 dev: 2 equations of 914."""
    client = by_model(main=out(r"-\frac{2}{3}", 0.97))
    fix = run(client, element(text="\u22122/3", witness="-2/3"))
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert fix.equation is not None and fix.equation.latex == "-2/3"
    assert (fix.equation.other_latex, fix.equation.other_source) == (r"-\frac{2}{3}", "crop")


def test_a_witness_reading_that_does_not_convert_is_the_other_reading_never_the_proposal():
    client = by_model(main=out("x = 5", 0.97))
    fix = run(client, element(text="x = 5", witness=r"\frac{x"))
    assert fix.equation is not None and fix.equation.latex == "x = 5"
    assert fix.status == Status.NEEDS_REVIEW
    assert fix.equation.other_latex == r"\frac{x"


# ------------------------------------------------------------------ extent, witness-only


def test_an_extent_that_differs_cannot_agree_and_is_a_decision_when_the_readings_differ():
    client = by_model(main=out("x = 5", 0.9))
    fix = run(client, element(text="x = 5", witness="x = 5 + 1", status="extent"))
    assert fix.status == Status.NEEDS_REVIEW
    assert witness_checks(fix) == {equation_step.WITNESS_EXTENT: False}
    assert fix.equation is not None and fix.equation.other_latex == "x = 5 + 1"
    assert models(client) == [MAIN_MODEL]


def test_a_formula_only_the_witness_found_is_always_a_required_decision():
    client = by_model(main=out("x = 5", 0.97))
    fix = run(client, element(text="x = 5", witness="x = 5", status="added"))
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert equation_step.WITNESS_ADDED_CODE in {c.code for c in fix.failed_checks}
    assert witness_checks(fix)[equation_step.WITNESS_READING] is True  # the crop agrees: no other
    assert fix.equation is not None and fix.equation.other_latex is None
