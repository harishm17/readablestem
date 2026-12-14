"""Review at scale: accept many at once, filter the decision list, report an item, and leave
a page out from its card (`web.bulk_accept`, `routes/bulk.py`, `routes/review.py`).

The document is `fixtures.web.review_doc` with equations and figures added in every state
the bulk actions must tell apart: an undecided equation or figure that failed nothing (accepted
in bulk), and ones with a failed check, a flag from the second check, an error-level check, a
decorative mark, an empty alt text, and a decision already made (left alone).
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, BOB, WebEnv, job_id_from, login, token, upload
from readablestem.core.types import (
    Check,
    ConversionOutput,
    DocumentResult,
    Element,
    EquationFix,
    FigureFix,
    Fix,
    Kind,
    Status,
    Verification,
)
from readablestem.web import bulk_accept
from readablestem.web.db import ReviewEdit, session_scope
from readablestem.web.review import BULK_KEY, WRITE_KEY

BOX = (50.0, 600.0, 200.0, 620.0)
EQUATION_CANDIDATES = ["p1-e2", "p2-e7"]
FIGURE_CANDIDATES = ["p1-e6", "p2-e12"]  # p2-e12: its second check ran and passed


def _equation(eid: str, page: int, order: int, **fix) -> tuple[Element, Fix]:
    element = Element(id=eid, kind=Kind.EQUATION, page=page, bbox=BOX, order=order, display="block")
    equation = EquationFix(latex="x", mathml="<math><mi>x</mi></math>", speech="x")
    return element, Fix(
        element_id=eid, kind=Kind.EQUATION, equation=equation, review="required", **fix
    )


def _figure(eid: str, page: int, order: int, figure: FigureFix, **fix) -> tuple[Element, Fix]:
    element = Element(id=eid, kind=Kind.FIGURE, page=page, bbox=BOX, order=order)
    return element, Fix(element_id=eid, kind=Kind.FIGURE, figure=figure, review="required", **fix)


def scaled_output() -> ConversionOutput:
    output = review_output()
    result = output.result
    # p1-e2 (equation) and p1-e6 (figure) wait with nothing failed once its warning is gone.
    for fix in result.fixes:
        if fix.element_id == "p1-e2":
            fix.checks = [Check(name="latex.allowed_commands", passed=True)]
    flagged = Verification(check="equation_match", flagged=True)
    chart = FigureFix(figure_type="chart", alt="A line that rises.")
    needs = Status.NEEDS_REVIEW
    added = [
        _equation("p2-e7", 1, 70, status=needs, confidence=0.6),
        _equation("p2-e8", 1, 71, status=needs, verifications=[flagged]),
        _equation(
            "p2-e9",
            1,
            72,
            status=needs,
            checks=[Check(name="mathml.structure", passed=False, code="bad_arity")],
        ),
        _equation("p2-e10", 1, 73, status=Status.EDITED),
        _equation(
            "p2-e11",
            1,
            74,
            status=needs,
            checks=[Check(name="equation.text_layer_style", passed=False, severity="warning")],
        ),
        _figure(
            "p2-e12",
            1,
            75,
            chart,
            status=needs,
            verifications=[Verification(check="figure_alt", flagged=False)],
        ),
        _figure(
            "p2-e13", 1, 76, FigureFix(figure_type="photo", alt="", decorative=True), status=needs
        ),
        _figure("p2-e14", 1, 77, FigureFix(figure_type="photo", alt="  "), status=needs),
        _figure(
            "p2-e15",
            1,
            78,
            chart,
            status=needs,
            checks=[Check(name="alt.length", passed=False, severity="warning", code="alt_long")],
        ),
        _figure("p2-e16", 1, 79, chart, status=Status.ACCEPTED),
        # The second check gave no answer (it failed open): not "every check passed".
        _equation(
            "p2-e17", 1, 80, status=needs, verifications=[Verification(check="equation_match")]
        ),
    ]
    for element, fix in added:
        result.elements.append(element)
        result.fixes.append(fix)
    return output


@pytest.fixture
def scaled(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = scaled_output()
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def stored(env) -> DocumentResult:
    return DocumentResult.model_validate(env.job(env.job_id).result_json)


def statuses(env) -> dict[str, str]:
    return {f.element_id: f.status.value for f in stored(env).fixes}


def edits(env) -> list[ReviewEdit]:
    with session_scope(env.ctx.factory) as session:
        return list(session.scalars(select(ReviewEdit).order_by(ReviewEdit.created_at)))


def version(env) -> str:
    return str(env.job(env.job_id).result_version or 0)


def accept(env, slug: str, **fields):
    form = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"), "view": "list"}
    form |= {"version": version(env)} | fields
    return env.browser.post(f"/jobs/{env.job_id}/accept/{slug}", data=form, follow_redirects=False)


# --------------------------------------------------------------------------- the rules


def test_only_undecided_items_with_nothing_failed_are_candidates():
    result = scaled_output().result
    assert [f.element_id for f in bulk_accept.candidates(result, "equations")] == (
        EQUATION_CANDIDATES
    )
    assert [f.element_id for f in bulk_accept.candidates(result, "figures")] == FIGURE_CANDIDATES
    offers = {o.slug: o.count for o in bulk_accept.offers(result)}
    assert offers == {"equations": 2, "figures": 2}
    # A single item is decided on its card: "Accept many figures (1)" is not offered.
    result.fix_for("p2-e12").status = Status.ACCEPTED
    assert {o.slug: o.count for o in bulk_accept.offers(result)} == {"equations": 2}
    # A reading made again that passes every check keeps the band of the failure it replaced:
    # a decision asked in band 1 to 3 is never accepted in bulk.
    result.fix_for("p2-e7").band = 2
    assert [f.element_id for f in bulk_accept.candidates(result, "equations")] == ["p1-e2"]


def test_an_equation_whose_accent_differs_from_the_pdf_is_never_accepted_in_bulk():
    from readablestem.config import MAIN_MODEL
    from readablestem.models.fake import FakeVisionClient
    from readablestem.pipeline.equation_step import accent_check, transcribe
    from readablestem.pipeline.math_canonical import latex_to_mathml
    from test_steps_support import equation_element, make_settings, use_fallback_router

    # The reading drops the hat the PDF shows; the model is sure, the letters agree.
    answer = {"is_equation": True, "latex": "W = 2", "confidence": 0.99}
    client = FakeVisionClient(responders={"equation": lambda req: answer})
    settings = make_settings()
    with pytest.MonkeyPatch.context() as patch:
        use_fallback_router(patch)
        step = transcribe(
            equation_element(display="inline", text="\U0001d44a\u02c6= 2", element_id="p2-e30"),
            b"\x89PNG",
            client=client,
            settings=settings,
        )
    assert [r.model for r in client.requests] == [MAIN_MODEL]
    assert [c.code for c in step.failed_checks] == ["accent_mismatch"]
    # The accent of a word in the equation's text ("même") is in the PDF and in the reading:
    # no difference, so no decision is asked for it.
    words = equation_element(display="block", text="x = 1 même si y = 0", element_id="p2-e31")
    assert accent_check(words, latex_to_mathml(r"x = 1 \text{ même si } y = 0")) is None
    result = scaled_output().result
    element = Element(id="p2-e30", kind=Kind.EQUATION, page=1, bbox=BOX, order=90, display="block")
    result.elements.append(element)
    result.fixes.append(step)
    assert step.pending and not bulk_accept.is_bulk_candidate(step, "equations", element)
    assert "p2-e30" not in [f.element_id for f in bulk_accept.candidates(result, "equations")]
    assert "p2-e30" not in [c.element_id for c in bulk_accept.accept_all(result, "equations")]


# --------------------------------------------------------------------------- the decision


def test_accepting_changes_only_the_listed_items_in_one_write_marked_bulk(scaled):
    before = statuses(scaled)
    start = int(version(scaled))
    preview = scaled.browser.get(f"/jobs/{scaled.job_id}/accept/equations?view=list")
    assert preview.status_code == 200
    response = accept(scaled, "equations")
    assert response.status_code == 303
    after = statuses(scaled)
    for eid in EQUATION_CANDIDATES:
        assert before[eid] == "needs_review" and after[eid] == "accepted"
    assert {k: v for k, v in after.items() if k not in EQUATION_CANDIDATES} == {
        k: v for k, v in before.items() if k not in EQUATION_CANDIDATES
    }
    assert int(version(scaled)) == start + 1  # one write
    recorded = edits(scaled)
    assert [e.element_id for e in recorded] == EQUATION_CANDIDATES
    assert all(
        e.after[BULK_KEY] == "equations" and e.after[WRITE_KEY] == start + 1 for e in recorded
    )
    assert all(e.action == "accept" and e.before["status"] == "needs_review" for e in recorded)
    fixes = {f.element_id: f for f in stored(scaled).fixes}
    assert all(fixes[e].reviewed for e in EQUATION_CANDIDATES)


def test_an_item_left_unticked_is_not_accepted(scaled):
    page = scaled.browser.get(f"/jobs/{scaled.job_id}/accept/equations?view=list").text
    assert all(f'name="ids" value="{eid}"' in page for eid in EQUATION_CANDIDATES)
    before = statuses(scaled)
    none = accept(scaled, "equations", shown=EQUATION_CANDIDATES)
    assert none.status_code == 303 and statuses(scaled) == before  # none ticked: none accepted
    response = accept(scaled, "equations", shown=EQUATION_CANDIDATES, ids=["p2-e7"])
    assert response.status_code == 303
    after = statuses(scaled)
    assert after["p2-e7"] == "accepted" and after["p1-e2"] == before["p1-e2"]


def test_undo_takes_the_whole_action_back_as_one_step(scaled):
    original = statuses(scaled)
    accept(scaled, "equations")
    listing = scaled.browser.get(f"/jobs/{scaled.job_id}/review/list").text
    assert 'data-role="undo"' in listing  # offered on the page that follows
    undone = scaled.browser.post(
        f"/jobs/{scaled.job_id}/undo",
        data={
            "csrf_token": token(scaled.browser, f"/jobs/{scaled.job_id}/review"),
            "version": version(scaled),
            "view": "list",
        },
    )
    assert undone.status_code in (200, 303)
    assert statuses(scaled) == original
    undo_edits = [e for e in edits(scaled) if e.action == "undo"]
    assert sorted(e.element_id for e in undo_edits) == EQUATION_CANDIDATES
    assert not any(f.reviewed for f in stored(scaled).fixes if f.element_id in EQUATION_CANDIDATES)


def test_the_form_needs_the_csrf_token(scaled):
    before = statuses(scaled)
    response = scaled.browser.post(
        f"/jobs/{scaled.job_id}/accept/equations",
        data={"csrf_token": "forged", "version": version(scaled)},
    )
    assert response.status_code == 403
    assert statuses(scaled) == before and edits(scaled) == []


def test_another_person_cannot_see_or_accept_them(scaled):
    bob = scaled.client()
    login(bob, BOB)
    path = f"/jobs/{scaled.job_id}/accept/equations"
    assert bob.get(path).status_code == 404
    post = bob.post(path, data={"csrf_token": token(bob, "/app"), "version": version(scaled)})
    assert post.status_code == 404
    assert edits(scaled) == []
    anonymous = scaled.client()
    assert anonymous.get(path, follow_redirects=False).status_code in (303, 401, 404)


def test_a_page_drawn_before_the_last_change_is_refused_and_nothing_is_accepted(scaled):
    stale = version(scaled)
    first = scaled.browser.post(
        f"/jobs/{scaled.job_id}/review/p1-e2",
        data={
            "csrf_token": token(scaled.browser, f"/jobs/{scaled.job_id}/review"),
            "view": "list",
            "action": "accept",
            "version": stale,
        },
    )
    assert first.status_code == 303
    before = statuses(scaled)
    refused = accept(scaled, "equations", version=stale)
    assert refused.status_code == 409
    assert "Equation 1 changed in another tab or window" in refused.text  # it says which
    assert statuses(scaled) == before
    assert [e.element_id for e in edits(scaled)] == ["p1-e2"]
    # Nothing of another kind changed, so the figures drawn at the same version are accepted,
    # and so is a page of equations that did not list the one decided.
    assert accept(scaled, "figures", version=stale).status_code == 303
    assert statuses(scaled)["p1-e6"] == "accepted"
    assert accept(scaled, "equations", version=stale, ids=["p2-e7"]).status_code == 303
    assert statuses(scaled)["p2-e7"] == "accepted"


# --------------------------------------------------------------------------- leave a page out


def kept_page_output() -> ConversionOutput:
    output = review_output()
    result = output.result
    result.elements.append(
        Element(id="p2-e9", kind=Kind.FIGURE, page=1, bbox=(0.0, 0.0, 612.0, 792.0), order=99)
    )
    result.fixes.append(
        Fix(
            element_id="p2-e9",
            kind=Kind.FIGURE,
            status=Status.FAILED,
            reason="scanned_page",
            review="required",
            group_key="pg-p2-e9",
            group_size=1,
        )
    )
    output.crops["p2-e9"] = output.crops["p1-e6"]
    return output


# --------------------------------------------------------------------------- review fixes


def test_an_item_read_from_an_image_is_never_a_bulk_candidate_whatever_its_checks_say():
    """ADR 0007, point 12: handwritten and scanned maths and tables are each their own decision,
    also when nothing failed and a second reader agreed (the failed check that normally keeps
    them out is not what the rule rests on)."""
    from readablestem.core.types import IMAGE_PAGE_REASON, Check
    from readablestem.web.review import is_clean_table, is_image_page_item

    result = scaled_output().result
    element = next(e for e in result.elements if e.id == "p1-e2")
    fix = result.fix_for("p1-e2")
    assert fix is not None and bulk_accept.is_bulk_candidate(fix, "equations", element)
    element.reasons = [*element.reasons, IMAGE_PAGE_REASON]
    fix.checks = [Check(name="image_page.second_reader", passed=True, code="second_reader_agrees")]
    assert is_image_page_item(element)
    assert not bulk_accept.is_bulk_candidate(fix, "equations", element)
    assert "p1-e2" not in [f.element_id for f in bulk_accept.candidates(result, "equations")]
    assert len(bulk_accept.candidates(result, "equations")) == len(EQUATION_CANDIDATES) - 1
    assert "equations" not in {o.slug for o in bulk_accept.offers(result)}  # one: its own card
    changes = bulk_accept.accept_all(result, "equations")
    assert "p1-e2" not in [c.element_id for c in changes]
    assert result.fix_for("p1-e2").pending  # type: ignore[union-attr]
    # the table rule too: an image-page table is not a clean table
    assert not is_clean_table(result.fixes[0], element)
