"""Equation step with the page math pass's second reading (ADR 0006): the main model reads the
crop first; agreement by another model lifts a fallback reading, a reading the page
contradicts is a decision (nobody is left to ask); layout-only spans lose a little confidence;
with no second reading nothing changes."""

from __future__ import annotations

import pytest

from readablestem.config import ANTHROPIC_CHEAP_MODEL as CHEAP_MODEL
from readablestem.config import ANTHROPIC_MAIN_MODEL as MAIN_MODEL
from readablestem.core.types import IMAGE_PAGE_READER_REREAD_REASON, Element, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step
from readablestem.pipeline.equation_step import transcribe
from steps_support import equation_element, make_settings

PNG = b"\x89PNG equation crop"
SETTINGS = make_settings()


def out(latex: str, confidence: float = 0.95) -> dict:
    return {"is_equation": True, "latex": latex, "confidence": confidence}


def by_model(*, main=None, cheap=None) -> FakeVisionClient:
    table = {MAIN_MODEL: main, CHEAP_MODEL: cheap}
    return FakeVisionClient(responders={"equation": lambda req: table[req.model]})


def element(
    *,
    display="inline",
    text="x = 5",
    page_latex: str | None = None,
    status: str | None = "span",
    page_model: str | None = CHEAP_MODEL,
) -> Element:
    return equation_element(display=display, text=text).model_copy(
        update={"page_latex": page_latex, "page_status": status, "page_model": page_model}
    )


def run(client, el):
    return transcribe(el, PNG, client=client, settings=SETTINGS)


def models(client: FakeVisionClient) -> list[str]:
    return [r.model for r in client.requests]


def page_checks(fix) -> dict[str, bool]:
    return {c.name: c.passed for c in fix.checks if c.name.startswith("equation.page_reading")}


# --------------------------------------------------------------------------- agreement


def test_a_fallback_answer_is_accepted_only_when_another_model_agrees():
    """The main model is out and the fallback reads 0.8, below the 0.85 bar. A page reading by
    the same cheap model is no independent check: a person is asked, whatever the settings name
    for the page pass (the model that made the reading is the one its call says). A page reading
    by another model saying the same lifts it, and nobody asks the main model again."""
    client = FakeVisionClient(
        fail_models={MAIN_MODEL: "api_error"}, defaults={"equation": out("x = 5", 0.8)}
    )
    fix = run(client, element(page_latex="x=5"))
    assert fix.status == Status.NEEDS_REVIEW
    assert "fallback_not_reread" in {c.code for c in fix.failed_checks}
    client = FakeVisionClient(
        fail_models={MAIN_MODEL: "api_error"}, defaults={"equation": out("x = 5", 0.8)}
    )
    fix = run(client, element(page_latex="x=5", page_model=MAIN_MODEL))
    assert fix.status == Status.ACCEPTED
    assert models(client) == [MAIN_MODEL, CHEAP_MODEL]
    assert fix.confidence == pytest.approx(equation_step.PAGE_AGREE_CONFIDENCE)
    assert page_checks(fix) == {equation_step.PAGE_READING: True}
    assert "fallback_not_reread" not in {c.code for c in fix.failed_checks}


def test_agreement_never_overrides_a_failed_text_layer_check():
    """The page pass and the crop both read a 6 where the PDF's text layer has a 5."""
    client = by_model(main=out("x = 6", 0.95))
    fix = run(client, element(page_latex="x = 6", text="x = 5"))
    assert fix.status == Status.NEEDS_REVIEW
    assert {c.code for c in fix.failed_checks} & {"symbol_mismatch", "text_layer_mismatch"}


# ------------------------------------------------------------------------- disagreement


def test_a_reading_the_page_contradicts_is_a_required_decision_with_no_one_left_to_ask():
    client = by_model(main=out("x = 5", 0.97))
    fix = run(client, element(display="block", page_latex="x = 7", text=None))
    assert models(client) == [MAIN_MODEL]
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert page_checks(fix) == {equation_step.PAGE_READING: False}
    assert equation_step.PAGE_READING_CODE in {c.code for c in fix.failed_checks}


@pytest.mark.parametrize(
    ("label", "page_latex", "review"),
    [
        ("(4)", r"y = f \quad (4)", "none"),
        ("(A.4)", r"y = f \;\; (A.4)", "none"),
        ("(4)", "y = f(4)", "required"),
        ("(4)", r"y = f\,(4)", "required"),
    ],
)
def test_the_printed_number_in_one_reading_is_no_difference_and_an_argument_is(
    label, page_latex, review
):
    client = by_model(main=out("y = f", 0.97))
    shown = element(display="block", page_latex=page_latex, text=None)
    fix = run(client, shown.model_copy(update={"equation_label": label}))
    assert fix.review == review


def test_a_reread_of_a_readers_display_offers_the_readers_reading_as_the_other_one():
    """ "Read again" of a display the page reader proposed: the fresh crop reading is the
    proposal, and where the reader's differs it is shown beside it, for the reviewer to pick."""
    client = by_model(main=out("x = 5", 0.97))
    reread = element(display="block", page_latex="x = 7", text=None)
    reread = reread.model_copy(update={"reasons": [IMAGE_PAGE_READER_REREAD_REASON]})
    fix = run(client, reread)
    assert fix.status == Status.NEEDS_REVIEW and fix.review == "required"
    assert fix.equation is not None and fix.equation.latex == "x = 5"
    assert (fix.equation.other_latex, fix.equation.other_source) == ("x = 7", "page_reader")
    assert equation_step.READER_CROP_CODE in {c.code for c in fix.failed_checks}
