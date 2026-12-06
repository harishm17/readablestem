"""A box the main model says is not an equation goes back to what the PDF has there
(`pipeline.not_equation`): words where the PDF has characters, the figure step where it has none.
Nobody is asked, and the reviewer's "Not an equation" is the same function. Hand-made elements
and fixes, as in `test_equation_twice.py`."""

from __future__ import annotations

import pytest

from readablestem.core import triage
from readablestem.core.types import (
    Check,
    Element,
    FigureFix,
    Fix,
    Kind,
    ModelCall,
    Status,
)
from readablestem.pipeline import not_equation


def equation(number: int, text: str | None, *, display: str = "inline", parent="p1-e0") -> Element:
    return Element(
        id=f"p1-e{number}",
        kind=Kind.EQUATION,
        page=0,
        bbox=(100, 100 + number, 130, 110 + number),
        order=number,
        text=text,
        display=display,  # type: ignore[arg-type]
        parent_id=parent if display == "inline" else None,
        reasons=["layout_equation"],
    )


def verdict(number: int, *, unconfirmed: bool = False) -> Fix:
    checks = (
        [
            Check(
                name="equation.not_equation",
                passed=False,
                severity="warning",
                code=not_equation.UNCONFIRMED_CODE,
            )
        ]
        if unconfirmed
        else []
    )
    return Fix(
        element_id=f"p1-e{number}",
        kind=Kind.EQUATION,
        status=Status.ABSTAINED,
        reason="not_equation",
        checks=checks,
    )


def paragraph(text: str) -> Element:
    return Element(
        id="p1-e0", kind=Kind.PARAGRAPH, page=0, bbox=(72, 98, 300, 112), order=0, text=text
    )


def test_typed_characters_go_back_to_the_line_or_the_page_and_no_decision_is_left():
    elements = [
        paragraph("see ⟦p1-e1⟧ here"),
        equation(1, "A  B"),
        equation(2, "C", display="block"),
    ]
    fixes = {"p1-e1": verdict(1), "p1-e2": verdict(2)}
    elements, fixes, dropped = not_equation.settle(elements, fixes)
    by_id = {e.id: e for e in elements}
    assert [f.element_id for _, f in dropped] == ["p1-e1", "p1-e2"] and fixes == {}
    assert by_id["p1-e0"].text == "see A B here" and "p1-e1" not in by_id
    assert by_id["p1-e2"].kind is Kind.PARAGRAPH and by_id["p1-e2"].text == "C"
    assert by_id["p1-e2"].reasons == [] and by_id["p1-e2"].display is None


def test_what_cannot_be_put_back_or_was_not_confirmed_by_the_main_model_stays_a_decision():
    # a cheap model's verdict the main model could not confirm; a line that is not there any more
    elements = [paragraph("no mark here"), equation(1, "A"), equation(2, "B")]
    fixes = {"p1-e1": verdict(1, unconfirmed=True), "p1-e2": verdict(2)}
    settled, left, dropped = not_equation.settle(elements, dict(fixes))
    assert dropped == [] and settled == elements and set(left) == {"p1-e1", "p1-e2"}
    assert all(triage.tier_for(fix) == "required" for fix in left.values())


def test_a_box_with_no_characters_is_a_picture_for_the_figure_step_not_words():
    picture = equation(3, None, display="block")
    fix = verdict(3)
    assert not_equation.is_picture(fix, picture, tied=False)
    assert not not_equation.is_picture(fix, picture, tied=True)  # a table's cell
    assert not not_equation.is_picture(verdict(3, unconfirmed=True), picture, tied=False)
    assert not not_equation.is_picture(fix, equation(3, "x", display="block"), tied=False)
    assert not_equation.as_figure(picture).kind is Kind.FIGURE
    with pytest.raises(not_equation.NotPossible):
        not_equation.to_text([picture], picture.id)
    # nothing about it is words: settle leaves it for the run, which has the figure step
    assert not_equation.settle([picture], {"p1-e3": fix})[2] == []


def test_the_run_puts_words_back_and_gives_a_picture_to_the_figure_step(monkeypatch):
    import pymupdf

    from readablestem.config import Settings
    from readablestem.core.budget import InMemorySpendGuard, JobBudget
    from readablestem.models.fake import FakeVisionClient
    from readablestem.pipeline import equation_step, figure_step, layout, run
    from readablestem.pipeline.layout import Layout

    def crop(pdf, element, **kw) -> bytes:
        pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
        pixmap.set_rect(pixmap.irect, (30, 30, 30))
        return pixmap.tobytes("png")

    document = Layout(
        elements=[
            paragraph("so ⟦p1-e1⟧ holds"),
            equation(1, "A B"),
            equation(2, None, display="block"),
        ],
        page_count=1,
        pages=[0],
        title="T",
        lang="en",
    )

    def transcribe(element, png, *, client, settings, context_text=None, **kw) -> Fix:
        call = ModelCall(step="equation", model=settings.main_model, prompt_version="v")
        return verdict(int(element.id[-1])).model_copy(update={"calls": [call]})

    def describe(element, png, *, client, settings, context_text=None, **kw) -> Fix:
        assert element.kind is Kind.FIGURE
        call = ModelCall(step="figure", model=settings.main_model, prompt_version="v")
        return Fix(
            element_id=element.id,
            kind=Kind.FIGURE,
            status=Status.ACCEPTED,
            figure=FigureFix(alt="A bar chart of three values.", figure_type="chart"),
            calls=[call],
            review="optional",
        )

    monkeypatch.setattr(layout, "analyze", lambda pdf, **kw: document)
    monkeypatch.setattr(layout, "crop", crop)
    monkeypatch.setattr(layout, "release", lambda pdf=None: None)
    monkeypatch.setattr(equation_step, "transcribe", transcribe)
    monkeypatch.setattr(figure_step, "describe", describe)
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=1.0), max_usd=1.0, max_calls=100)
    out = run.convert_pdf(
        b"%PDF-",
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        client=FakeVisionClient(budget=budget),
    )
    result = out.result
    by_id = {e.id: e for e in result.elements}
    assert by_id["p1-e0"].text == "so A B holds" and "p1-e1" not in by_id
    assert by_id["p1-e2"].kind is Kind.FIGURE
    assert [(f.element_id, f.kind) for f in result.fixes] == [("p1-e2", Kind.FIGURE)]
    assert result.stats.required_decisions == 0
    # the dropped verdict was paid for, and so was the picture's description (the picture's own
    # verdict is kept by the run's recorder, which these stand-in steps do not go through)
    assert result.stats.model_calls == 2
