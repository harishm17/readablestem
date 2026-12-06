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
    Status,
)
from readablestem.pipeline.layout import LayoutError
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


def heading(eid: str, text: str, order: int, level: int = 2) -> tuple[Element, Fix]:
    element = Element(
        id=eid, kind=Kind.HEADING, page=0, bbox=(0, order * 30, 100, order * 30 + 20),
        order=order, text=text, font_size=14, bold=True,
    )  # fmt: skip
    fix = Fix(
        element_id=eid,
        kind=Kind.HEADING,
        status=Status.NEEDS_REVIEW,
        heading=HeadingFix(level=level, text=text),
    )
    return element, fix


def text_decision(eid: str, text: str, kind: Kind = Kind.PARAGRAPH) -> tuple[Element, Fix]:
    element = Element(
        id=eid, kind=kind, page=0, bbox=(0, 0, 100, 20), order=0, text=text,
        reasons=["rtl_text"],
    )  # fmt: skip
    fix = Fix(
        element_id=eid,
        kind=kind,
        status=Status.NEEDS_REVIEW,
        review="required",
        reason="text.rtl_order",
    )
    return element, fix


# --------------------------------------------------------------------------- the whole path


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path, feature_notation_memory=True)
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


def stored(env, job_id: str) -> Job:
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        session.expunge(job)
        return job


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
    env.converter.raises = LayoutError("encrypted", "no")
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
