"""T3-2: decisions carry over when a revised PDF is uploaded.

The rules of `web/carry.py` on small constructed results (an item is the same item only
when its picture is, a changed item never inherits a decision, an accepted proposal is
carried only if the tool proposes the same again), then the whole path: decide, upload a
revised version, convert, and see the card and the carried decisions.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from fixtures.web.support import (
    ALICE,
    BOB,
    PNG,
    WebEnv,
    fake_output,
    job_id_from,
    login,
    make_pdf,
    token,
    upload,
)
from readablestem.core.types import (
    ConversionOutput,
    DocumentResult,
    DocumentStats,
    Element,
    EquationFix,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    PageFinding,
    Status,
)
from readablestem.pipeline.pdf_pages import PdfRefused
from readablestem.web import carry, carry_snapshot
from readablestem.web.db import Blob, Job, session_scope

# --------------------------------------------------------------------------- the rules


def png(n: int) -> bytes:
    """A different picture for each n (a PNG with something after its end: decoders skip it)."""
    return PNG + bytes([n])


def equation(eid: str, page: int = 0, y: float = 0.0, latex: str = "x") -> tuple[Element, Fix]:
    element = Element(
        id=eid, kind=Kind.EQUATION, page=page, bbox=(0, y, 100, y + 20), order=int(y) + page * 1000,
        display="block",
    )  # fmt: skip
    fix = Fix(
        element_id=eid,
        kind=Kind.EQUATION,
        status=Status.NEEDS_REVIEW,
        confidence=0.5,
        equation=EquationFix(
            latex=latex, mathml="<math><mi>x</mi></math>", speech="x", display="block"
        ),
    )
    return element, fix


def figure(eid: str, page: int = 0, y: float = 0.0, alt: str = "a line") -> tuple[Element, Fix]:
    element = Element(
        id=eid, kind=Kind.FIGURE, page=page, bbox=(0, y, 100, y + 50), order=int(y) + page * 1000,
        caption="Figure 1",
    )  # fmt: skip
    fix = Fix(
        element_id=eid,
        kind=Kind.FIGURE,
        status=Status.NEEDS_REVIEW,
        confidence=0.5,
        figure=FigureFix(figure_type="chart", alt=alt),
    )
    return element, fix


def result_of(*pairs: tuple[Element, Fix]) -> DocumentResult:
    return DocumentResult(
        pipeline_version="test",
        elements=[e for e, _ in pairs],
        fixes=[f for _, f in pairs],
        stats=DocumentStats(pages=2, cost_usd=0, latency_ms=0, model_calls=0),
    )


def decide(fix: Fix, status: Status, **changes) -> Fix:
    """The fix as a reviewer left it."""
    fix.status = status
    fix.reviewed = True
    for name, value in changes.items():
        setattr(fix, name, value)
    return fix


def test_an_accept_is_not_carried_when_the_tool_now_proposes_something_else():
    before_e, before_f = equation("p1-e0", latex="x")
    decide(before_f, Status.ACCEPTED)
    new_e, new_f = equation("p1-e0", latex="y")
    old, new = result_of((before_e, before_f)), result_of((new_e, new_f))
    report, changes = carry.carry_decisions(old, {"p1-e0": png(1)}, new, {"p1-e0": png(1)})
    assert changes == [] and report.suggestion_changed == ["p1-e0"]
    assert new_f.pending


def test_an_accept_is_not_carried_over_an_error_found_since():
    before_e, before_f = equation("p1-e0")
    decide(before_f, Status.ACCEPTED)
    new_e, new_f = equation("p1-e0")
    new_e.findings = [PageFinding(version_says="x", page_shows="y", why="Another letter.")]
    old, new = result_of((before_e, before_f)), result_of((new_e, new_f))
    report, changes = carry.carry_decisions(old, {"p1-e0": png(1)}, new, {"p1-e0": png(1)})
    assert changes == [] and report.suggestion_changed == ["p1-e0"]
    assert new_f.pending


def test_an_edit_stays_on_an_item_that_asks_again_until_it_is_decided():
    """An error found since asks about an edited item. Nobody answers, and the document is
    converted again: the item still has the edit and still asks, also where the tool now accepts
    its own reading. Accepted by the person, it keeps the edit."""
    before_e, before_f = equation("p1-e0", latex="z")
    decide(before_f, Status.EDITED)
    old = result_of((before_e, before_f))
    for accepted_before, by_tool in ((False, False), (False, True), (False, False), (True, False)):
        if accepted_before:
            decide(old.fixes[0], Status.ACCEPTED)
        new_e, new_f = equation("p1-e0")
        if by_tool:
            new_f.status = Status.ACCEPTED
        else:
            new_e.findings = [PageFinding(version_says="x", page_shows="y", why="Another letter.")]
        new = result_of((new_e, new_f))
        carry.carry_decisions(old, {"p1-e0": png(1)}, new, {"p1-e0": png(1)})
        assert new_f.equation is not None and new_f.equation.latex == "z"
        assert new_f.pending is not accepted_before
        old = new


OLD_WORDS, NEW_WORDS = "Dose in mg \u27e6p1-e7\u27e7", "Dose in Mg \u27e6p1-e9\u27e7"


@pytest.mark.parametrize(
    ("kind", "status", "words", "written"),
    [
        # The person set the level: it goes onto the new words and their own equation.
        (Kind.HEADING, Status.EDITED, OLD_WORDS, (1, NEW_WORDS)),
        # The person wrote other words, for a heading that now says something else.
        (Kind.HEADING, Status.EDITED, "Daily dose \u27e6p1-e7\u27e7", None),
        (Kind.PARAGRAPH, Status.ACCEPTED, None, None),
        (Kind.LIST_ITEM, Status.REJECTED, None, None),
        (Kind.FIGURE, Status.EDITED, None, None),  # a description written for the caption
    ],
)
def test_a_decision_never_brings_or_affirms_words_the_new_file_does_not_have(
    kind, status, words, written
):
    """A unit that changed its case ("mg", "Mg") is found as the same item, and asked again
    unless the decision did not touch the words."""

    def version(text: str, equation_id: str) -> tuple[DocumentResult, Fix]:
        figure_ = kind is Kind.FIGURE
        element = Element(
            id="p1-e0", kind=kind, page=0, bbox=(0, 0, 100, 20), order=0,
            text=None if figure_ else text, caption_marked=text if figure_ else None,
            caption="Dose in mg" if figure_ else None,
        )  # fmt: skip
        fix = Fix(
            element_id="p1-e0",
            kind=kind,
            status=Status.NEEDS_REVIEW,
            reason="text.option_labels" if kind in (Kind.PARAGRAPH, Kind.LIST_ITEM) else None,
            heading=HeadingFix(level=2, text=text) if kind is Kind.HEADING else None,
            figure=FigureFix(figure_type="chart", alt="Doses") if figure_ else None,
        )
        return result_of((element, fix), equation(equation_id, y=40)), fix

    old, decided = version(OLD_WORDS, "p1-e7")
    new, fix = version(NEW_WORDS, "p1-e9")
    decide(decided, status)
    if words is not None:
        decided.heading = HeadingFix(level=1, text=words)
    crops = {"p1-e0": png(1)}
    report, _ = carry.carry_decisions(
        old, crops | {"p1-e7": png(2)}, new, crops | {"p1-e9": png(2)}
    )
    if written is None:
        assert [*report.changed, *report.suggestion_changed] == ["p1-e0"]
        assert report.carried == []
        assert fix.pending
    else:
        assert report.carried == ["p1-e0"]
        assert fix.heading is not None and (fix.heading.level, fix.heading.text) == written


# --------------------------------------------------------------------------- the whole path


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.alice = client
        env.bob = env.client()
        login(env.bob, BOB)
        yield env
        env.bob.close()


def first_output() -> ConversionOutput:
    """The small fake document with a different picture for each item, so each is its own
    item: p1-e3 equation and p1-e4 figure wait for decisions, p1-e5 was not converted."""
    output = fake_output()
    output.crops = {"p1-e3": png(3), "p1-e4": png(4), "p1-e5": png(5)}
    return output


def revised_output() -> ConversionOutput:
    """The same document revised: the equation p1-e3 is unchanged, the figure p1-e4's
    picture changed, and the third item p1-e5 is unchanged and still not converted."""
    output = first_output()
    output.crops = {"p1-e3": png(3), "p1-e4": png(40), "p1-e5": png(5)}
    return output


def revise(env, client, first: str, name: str = "notes-v2.pdf") -> str:
    response = client.post(
        "/jobs",
        data={"csrf_token": token(client), "revises": first},
        files={"pdf": (name, make_pdf(1), "application/pdf")},
    )
    return job_id_from(response)


def _snapshot_kept(env, job_id: str) -> bool:
    with session_scope(env.ctx.factory) as session:
        return bool(
            session.scalar(
                select(Blob.id).where(Blob.job_id == job_id, Blob.kind == carry_snapshot.KIND)
            )
        )


def test_a_revision_that_cannot_go_on_loses_its_snapshot_and_a_canceled_one_keeps_it(web):
    """WS20.2: what was kept of the earlier document goes with a revision no "Try again" is
    offered for (the file cannot be converted), and stays for one that can still be started
    (canceled), which then carries its decisions although the earlier document is gone."""
    env = web
    env.converter.output = first_output()
    first = job_id_from(upload(env.alice, make_pdf(1)))
    env.run_worker()
    path = f"/jobs/{first}/review"
    env.alice.post(f"{path}/p1-e3", data={"csrf_token": token(env.alice, path), "action": "accept"})

    env.converter.output = revised_output()
    broken = revise(env, env.alice, first, "broken.pdf")
    canceled = revise(env, env.alice, first, "later.pdf")
    assert _snapshot_kept(env, broken) and _snapshot_kept(env, canceled)
    cancel = env.alice.post(
        f"/jobs/{canceled}/cancel", data={"csrf_token": token(env.alice, f"/jobs/{canceled}")}
    )
    assert cancel.status_code == 303
    env.converter.raises = PdfRefused("encrypted", "no")
    env.run_worker()
    env.converter.raises = None
    assert env.job(broken).status == "failed" and env.job(canceled).error_code == "canceled"
    assert not _snapshot_kept(env, broken)
    assert _snapshot_kept(env, canceled)

    env.alice.post(
        f"/jobs/{first}/delete", data={"csrf_token": token(env.alice, "/app"), "confirm": "yes"}
    )
    again = env.alice.post(
        f"/jobs/{canceled}/retry", data={"csrf_token": token(env.alice, f"/jobs/{canceled}")}
    )
    assert again.status_code == 303
    env.run_worker()
    report = carry.CarryReport.from_json(env.job(canceled).carried_json)
    assert report.carried == ["p1-e3"] and not _snapshot_kept(env, canceled)


def test_someone_elses_document_cannot_be_named_as_the_earlier_version(web):
    env = web
    env.converter.output = first_output()
    first = job_id_from(upload(env.alice, make_pdf(1)))
    env.run_worker()
    response = env.bob.post(
        "/jobs",
        data={"csrf_token": token(env.bob), "revises": first},
        files={"pdf": ("v2.pdf", make_pdf(1), "application/pdf")},
    )
    assert response.status_code == 400
    assert "was not found" in response.text
    # A made-up id is refused the same way, and nothing is queued.
    response = env.alice.post(
        "/jobs",
        data={"csrf_token": token(env.alice), "revises": "0" * 32},
        files={"pdf": ("v2.pdf", make_pdf(1), "application/pdf")},
    )
    assert response.status_code == 400
    with session_scope(env.ctx.factory) as session:
        assert [j.id for j in session.scalars(select(Job))] == [first]
