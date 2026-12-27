"""The review card's one-click choices for a doubtful symbol (`web.reading_chips`, H10).

A handwritten display equation (page 2 of the review document, made to look like one) with
another reading that differs in one symbol: `X + y = 2` on the page, `x + y = 2` in the other
reading. The choices are ordinary edits: validated, audited, undoable, never chosen for the
person, and absent when there are no alternatives.
"""

from __future__ import annotations

import re

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from readablestem.core.types import (
    IMAGE_PAGE_REASON,
    Check,
    Element,
    EquationFix,
    FigureFix,
    Fix,
    Kind,
    ReaderDoubt,
    ReadingAlternatives,
    Status,
)
from readablestem.pipeline import equation_step, reading_alternatives
from readablestem.web import reading_chips
from readablestem.web.db import ReviewEdit, session_scope
from test_web_review_split import screen, section, stored

ID = "p2-e2"


def handwritten_output():
    output = review_output()
    result = output.result
    element = next(e for e in result.elements if e.id == ID)
    element.reasons = [IMAGE_PAGE_REASON]
    element.text = None  # a picture of handwriting: no text layer to compare with
    latex = "X + y = 2"
    mathml, _ = equation_step._convert(latex, "block")
    fix = next(f for f in result.fixes if f.element_id == ID)
    fix.status, fix.review, fix.confidence = Status.NEEDS_REVIEW, "required", 0.6
    fix.equation = EquationFix(latex=latex, mathml=mathml or "", speech="capital X plus y equals 2",
                               display="block")  # fmt: skip
    fix.checks = [
        Check(name="equation.no_text_layer", passed=False, severity="warning",
              code="no_text_layer"),
    ]  # fmt: skip
    element.alternatives = reading_alternatives.from_reading(latex, "x + y = 2", "block")
    assert element.alternatives is not None
    return output


@pytest.fixture
def chipped(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = handwritten_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def card(env) -> str:
    return section(screen(env, f"?item={ID}"), 'id="decision"', 'id="page-view"')


def pick(env, latex: str):
    page = screen(env, f"?item={ID}")
    version = re.search(r'name="version" value="(\d+)"', page).group(1)  # type: ignore[union-attr]
    return env.browser.post(
        f"/jobs/{env.job_id}/review/{ID}",
        data={
            "csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"),
            "view": "split",
            "version": version,
            "action": "edit",
            "origin": "second_reader_choice",
            "latex": latex,
        },
    )


# --------------------------------------------------------------------------- choosing


def test_a_choice_is_an_ordinary_edit_checked_audited_and_undoable(chipped):
    response = pick(chipped, "x + y = 2")
    assert response.status_code in (200, 303)
    fix = stored(chipped).fix_for(ID)
    assert fix is not None and fix.status is Status.EDITED and fix.reviewed
    assert fix.equation.latex == "x + y = 2"  # type: ignore[union-attr]
    assert fix.equation.mathml and "<math" in fix.equation.mathml  # type: ignore[union-attr]
    with session_scope(chipped.ctx.factory) as session:
        edits = [e for e in session.scalars(select(ReviewEdit)).all() if e.element_id == ID]
    assert [e.action for e in edits] == ["edit"]
    # the choices are not offered again for a decided item, nor for another reading
    assert 'value="x + y = 2"' not in card(chipped)
    page = screen(chipped, f"?item={ID}")
    version = re.search(r'name="version" value="(\d+)"', page).group(1)  # type: ignore[union-attr]
    undone = chipped.browser.post(
        f"/jobs/{chipped.job_id}/undo",
        data={
            "csrf_token": token(chipped.browser, f"/jobs/{chipped.job_id}/review"),
            "version": version,
            "view": "split",
        },
    )
    assert undone.status_code in (200, 303)
    back = stored(chipped).fix_for(ID)
    assert back is not None and back.status is Status.NEEDS_REVIEW
    assert back.equation.latex == "X + y = 2"  # type: ignore[union-attr]
    assert 'value="x + y = 2"' in card(chipped)  # the choice is open again


# --------------------------------------------------------------------------- the pieces


def element_and_fix(latex: str, alternatives: ReadingAlternatives | None):
    element = Element(
        id="e", kind=Kind.EQUATION, page=0, bbox=(0, 0, 1, 1), order=0, display="block",
        alternatives=alternatives,
    )  # fmt: skip
    fix = Fix(
        element_id="e", kind=Kind.EQUATION, status=Status.NEEDS_REVIEW, review="required",
        equation=EquationFix(latex=latex, mathml="<math/>", speech="", display="block"),
    )  # fmt: skip
    return element, fix


def test_chips_only_for_the_reading_they_were_made_for_and_only_while_open():
    alt = reading_alternatives.from_reading("X + y = 2", "x + y = 2", "block")
    element, fix = element_and_fix("X + y = 2", alt)
    assert reading_chips.chips_for(element, fix) is not None
    fix.equation.latex = "X + y = 3"  # type: ignore[union-attr]
    assert reading_chips.chips_for(element, fix) is None
    fix.equation.latex = "X + y = 2"  # type: ignore[union-attr]
    fix.status = Status.ACCEPTED
    assert reading_chips.chips_for(element, fix) is None
    assert reading_chips.chips_for(None, fix) is None
    element.alternatives = None
    fix.status = Status.NEEDS_REVIEW
    assert reading_chips.chips_for(element, fix) is None


def test_the_mark_is_only_for_a_reading_the_card_offered():
    from readablestem.web.review import CHOICE_KEY, CHOICE_ORIGIN, apply_review

    for latex, marked in (("x + y = 2", True), ("X + y = 3", False)):
        result = handwritten_output().result
        change = apply_review(result, ID, "edit", {"latex": latex, "origin": CHOICE_ORIGIN})
        assert change.after.get(CHOICE_KEY, False) is marked, latex
    # without the form's say-so a matching edit is an ordinary one
    result = handwritten_output().result
    assert CHOICE_KEY not in apply_review(result, ID, "edit", {"latex": "x + y = 2"}).after


def _bold_too(element, fix):
    element.text = "X + \U0001d432 = 2"  # the y is bold in the PDF


def _read_again(element, fix):
    element.alternatives, element.doubts = None, [ReaderDoubt(reading="Z", alt="z")]


def _nothing_held_it(element, fix):
    fix.checks.append(
        Check(name="equation.no_text_layer", passed=False, severity="warning", code="no_text_layer")
    )
    fix.confidence = 0.1


def _missing(element, fix):
    fix.reason = "text.not_on_page"


@pytest.mark.parametrize(
    ("change", "names_it"),
    [(_bold_too, True), (_read_again, False), (_nothing_held_it, False), (_missing, False)],
)
def test_the_card_asks_about_one_doubt_only_when_that_is_all_there_is(tmp_path, change, names_it):
    """A button that keeps one reading answers the whole item, so the card names the doubt only
    when the student page has that reading and nothing else asks. A letter that is also bold in
    the PDF is only listed: its one-click repair would close the doubt unseen."""
    output = handwritten_output()
    element = next(e for e in output.result.elements if e.id == ID)
    fix = next(f for f in output.result.fixes if f.element_id == ID)
    fix.checks = [Check(name="page_reader", passed=False, severity="warning", code="reader_doubt")]
    change(element, fix)
    env = WebEnv(tmp_path)
    env.converter.output = output
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        bar = section(card(env), 'class="answers', "</ol>")
    assert ("Keep “" in bar) is names_it and "mathbf" not in bar


@pytest.mark.parametrize(
    ("alt", "again", "stands"),
    [
        ("An arrow of 10 N and one of 10.5 N.", None, True),
        ("An arrow of 10.5 N.", None, False),
        # A close-up has corrected one 10; which of the two was doubted is not known.
        ("An arrow of 10 N and one of 18 N.", "An arrow of 10 N and one of 10 N.", False),
    ],
)
def test_a_figures_doubt_stands_only_for_the_words_it_was_noted_on(alt, again, stands):
    figure = FigureFix(alt=alt, first_reading=FigureFix(alt=again) if again else None)
    fix = Fix(element_id="f", kind=Kind.FIGURE, status=Status.NEEDS_REVIEW, figure=figure)
    element = next(e for e in review_output().result.elements if e.kind is Kind.FIGURE)
    element.doubts = [ReaderDoubt(reading="10", alt="18")]
    [doubt] = reading_chips.doubts_of(element, fix)
    assert doubt.stands is stands
    assert (reading_chips.one_doubt(None, [doubt]) is not None) is stands
