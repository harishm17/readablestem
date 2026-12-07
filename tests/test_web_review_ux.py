"""Review screen fixes from the UX review (docs/web.md "Review screen"): the stale-tab guard
(MF12), edits checked like proposals (MF3), Undo and plain names for the decisions (MF14),
notes that name their item (MF15), where the speech differs (BW12), what a screen reader
gets from the PDF, and getting back to a decision after the session ended (MF19).

Uses the real-shaped document of fixtures.web.review_doc: decision 1 is the bold omega read
plain (equation p1-e2), 2 the figure p1-e6, 3 the "Teacher Support" heading group; an
optional note on equation p1-e5. The browser side (axe, reflow, focus, no JavaScript,
the live check and the kept draft) is in test_web_review_ux_browser.py.
"""

# Bold and double-struck maths letters and the multiplication sign are the point here.

from __future__ import annotations

import re
from html import unescape

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import GROUP, review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from readablestem.core.types import DocumentResult
from readablestem.web.db import Job, ReviewEdit, session_scope


@pytest.fixture
def ux(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = review_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def screen(env, query: str = "", status: int = 200) -> str:
    response = env.browser.get(f"/jobs/{env.job_id}/review{query}")
    assert response.status_code == status, response.status_code
    return response.text


def post(env, target: str, **fields):
    data = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review")} | fields
    return env.browser.post(f"/jobs/{env.job_id}/review/{target}", data=data)


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def section(html: str, start: str, end: str) -> str:
    begin = html.index(start)
    return html[begin : html.index(end, begin)]


def panel(html: str) -> str:
    return section(html, 'id="decision"', 'class="optional-area"')


def stored(env) -> DocumentResult:
    return DocumentResult.model_validate(env.job(env.job_id).result_json)


def version_of(env) -> int:
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None
        return job.result_version


def edits(env) -> list[ReviewEdit]:
    with session_scope(env.ctx.factory) as session:
        rows = session.scalars(
            select(ReviewEdit).order_by(ReviewEdit.created_at, ReviewEdit.id)
        ).all()
        session.expunge_all()
        return list(rows)


# --------------------------------------------------------------------------- MF12 stale tab


def test_a_write_from_an_out_of_date_tab_is_refused_and_says_so(ux):
    # Tab A accepts equation 1; tab B, drawn before, then tries to keep it as an image.
    assert post(ux, "p1-e2", action="accept", version="0").status_code == 303
    response = post(ux, "p1-e2", action="reject", version="0")
    assert response.status_code == 409
    fix = stored(ux).fix_for("p1-e2")
    assert fix.status.value == "accepted"  # tab A's decision stands
    assert version_of(ux) == 1 and len(edits(ux)) == 1
    page = response.text
    box = section(page, '<div class="error-summary stale-notice"', "</div>")
    assert 'role="alert"' in box and "autofocus" in box
    assert "Your choice was not saved" in box
    assert "changed in another tab or window after this page was opened" in box
    assert "Equation 1 is now: accepted by you." in text_of(box)
    assert f'<a href="/jobs/{ux.job_id}/review?item=p1-e2">Reload this page</a>' in box
    # The page shows the decision as it is now, with forms that carry the new version.
    assert "Decided: Accepted by you" in panel(page)
    assert 'name="version" value="1"' in page


def test_a_page_from_before_other_decisions_still_saves_the_items_they_did_not_touch(ux):
    # Five decisions on five different items, every one sent from the page drawn at version 0
    # (a second tab, or cards decided in quick succession): all five are stored.
    members = [f.element_id for f in stored(ux).fixes if f.group_key == GROUP]
    for target in ["p1-e2", "p1-e6", *members]:
        assert post(ux, target, action="accept", version="0").status_code == 303, target
    pending = [f.element_id for f in stored(ux).fixes if f.pending]
    assert pending == [] and version_of(ux) == 5 and len(edits(ux)) == 5
    # The item itself having changed since is what refuses a write, and only that one.
    assert post(ux, "p1-e2", action="reject", version="0").status_code == 409
    assert stored(ux).fix_for("p1-e2").status.value == "accepted"
    # A page left out moves other elements: it refuses every item's form drawn before it.
    omit = ux.browser.post(
        f"/jobs/{ux.job_id}/pages/2/omit",
        data={"csrf_token": token(ux.browser, f"/jobs/{ux.job_id}/review"), "version": "5"},
    )
    assert omit.status_code == 303 and version_of(ux) == 6
    assert post(ux, "p1-e6", action="reject", version="5").status_code == 409
    # A write that left no record of what it touched (the tool's own) cannot be told apart.
    with session_scope(ux.ctx.factory) as session:
        job = session.get(Job, ux.job_id)
        assert job is not None
        job.result_version += 1
    assert post(ux, "p1-e6", action="reject", version="6").status_code == 409


def test_a_refused_stale_edit_keeps_what_was_typed(ux):
    assert post(ux, "p1-e2", action="accept", version="0").status_code == 303
    response = post(ux, "p1-e2", action="edit", latex=r"\boldsymbol{\omega}", version="0")
    assert response.status_code == 409
    assert r"\boldsymbol{\omega}</textarea>" in panel(response.text)
    # ... in an open edit box, and the notice says it is there.
    assert '<details class="edit-box" open>' in panel(response.text)
    assert "What you typed is kept below." in response.text
    assert stored(ux).fix_for("p1-e2").status.value == "accepted"  # the first tab's decision stands
    # Choosing again from the refreshed page works.
    assert (
        post(ux, "p1-e2", action="edit", latex=r"\boldsymbol{\omega}", version="1").status_code
        == 303
    )


# --------------------------------------------------------------------------- MF3 edits


MEANING = (
    "Your LaTeX differs from the PDF where it changes the meaning: The ω is bold in the PDF "
    "(a vector) but plain in your edit. Correct it, or choose Use my edit anyway if you are "
    "sure."
)


def test_an_edit_that_changes_the_meaning_is_not_used_without_asking(ux):
    # A plain omega again (written another way), where the PDF has a bold one.
    response = post(ux, "p1-e2", action="edit", latex=r"{\omega}", version="0")
    assert response.status_code == 422
    body = panel(response.text)
    assert MEANING in text_of(body)
    assert '<a href="#latex-p1-e2">' in response.text  # the error summary
    assert re.search(r'value="edit_anyway"[^>]*>Use my edit anyway<', body)
    assert "{\\omega}</textarea>" in body
    assert stored(ux).fix_for("p1-e2").status.value == "needs_review"
    assert edits(ux) == [] and version_of(ux) == 0


def test_use_my_edit_anyway_saves_it_and_records_the_choice(ux):
    response = post(ux, "p1-e2", action="edit_anyway", latex=r"{\omega}", version="0")
    assert response.status_code == 303
    fix = stored(ux).fix_for("p1-e2")
    assert fix.status.value == "edited" and fix.equation.latex == r"{\omega}"
    # The failed check stays on the fix: the record shows what the reviewer overrode.
    assert any(c.code == "style_mismatch" and not c.passed for c in fix.checks)
    (edit,) = edits(ux)
    assert edit.action == "edit" and edit.after["anyway"] is True
    page = ux.browser.get(response.headers["location"]).text
    assert "Your edit was saved as you wrote it, although it differs from the PDF." in page


def test_an_edit_that_changes_a_mark_the_pdf_draws_is_a_meaning_level_difference():
    """A formula drawn as outlines (`x|y`, every mark named by the decode) is exact: a reviewer's
    edit that drops the bar or puts a comma for it fails `equation.drawn_marks` as the step's own
    reading does, and needs "Use my edit anyway"."""
    from readablestem.core.types import (
        Element,
        EquationFix,
        Fix,
        GlyphContext,
        Kind,
        OutlineDecode,
        OutlineMark,
        Status,
        drawn_code,
    )
    from readablestem.pipeline import equation_step
    from readablestem.pipeline.layout import outline_table
    from readablestem.pipeline.validate import safe_latex_to_mathml
    from readablestem.web.edit_check import check_equation_edit, evaluate

    table = outline_table.classes()
    drawn = [
        next(c for c in table if c.canon == char and c.style == style)
        for char, style in (("x", "italic"), ("|", "upright"), ("y", "italic"))
    ]
    glyphs = GlyphContext(
        span=GlyphContext.encode([("x", "italic"), ("|", "upright"), ("y", "italic")]),
        drawn="".join(drawn_code(c.id) for c in drawn),
    )
    outline = OutlineDecode(
        marks=[
            OutlineMark(char=c.canon, cls=c.id, style="-", seq=i, box=(i * 5.0, 0, i * 5.0 + 4, 8))
            for i, c in enumerate(drawn)
        ],
        complete=True,
    )
    element = Element(
        id="p1-e1", kind=Kind.EQUATION, page=0, bbox=(0, 0, 15, 8), order=0, text="x|y",
        display="inline", glyphs=glyphs, outline=outline,
    )  # fmt: skip
    assert equation_step.is_decoded(element)
    stored = r"x\mid y"
    fix = Fix(
        element_id="p1-e1",
        kind=Kind.EQUATION,
        status=Status.NEEDS_REVIEW,
        equation=EquationFix(
            latex=stored, mathml=safe_latex_to_mathml(stored, "inline"), speech="", display="inline"
        ),
    )
    assert not check_equation_edit(element, fix, r"x \vert y").failed
    for edited in ("xy", "x,y"):
        found = check_equation_edit(element, fix, edited)
        assert {c.code for c in found.failed} == {"mark_mismatch"}, edited
        assert len(found.meaning) == 1, edited
        # the same checks, codes and MathML as the step's own evaluation of that reading
        mathml, _, checks = evaluate(edited, "inline", element)
        output = equation_step.EquationOutput(is_equation=True, latex=edited, confidence=1.0)
        step = equation_step._evaluate(output, [], element, "inline")
        assert mathml == step.mathml
        assert [(c.name, c.passed, c.code) for c in checks] == [
            (c.name, c.passed, c.code) for c in step.checks
        ]


# --------------------------------------------------------------------------- live check


def live(env, latex: str, target: str = "p1-e2"):
    data = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"), "latex": latex}
    return env.browser.post(f"/jobs/{env.job_id}/review/{target}/check", data=data)


def test_the_live_check_of_a_formula_the_pdf_draws_compares_with_the_characters_drawn(ux):
    """An equation drawn as outlines has no text to compare with, but its decoded characters
    (`Element.outline`, `Element.glyphs.drawn`) stand in for it: a Cyrillic Ф for the drawn
    upright Φ is the same character to the check, and the messages say the PDF draws it."""
    from readablestem.core.types import drawn_code

    phi = 580  # the glyph table's upright Φ, whose class also holds the Cyrillic Ф
    mark = {"char": "Φ", "cls": phi, "style": "u", "seq": 0, "box": [0, 0, 1, 1]}
    with session_scope(ux.ctx.factory) as session:
        job = session.get(Job, ux.job_id)
        assert job is not None and job.result_json is not None
        data = dict(job.result_json)
        data["elements"] = [
            element
            | {
                "text": None,
                "glyphs": {"span": "Φu", "drawn": drawn_code(phi)},
                "outline": {"marks": [mark], "complete": True},
            }
            if element["id"] == "p1-e2"
            else element
            for element in data["elements"]
        ]
        job.result_json = data
    for latex in (r"\Phi", "Ф"):
        good = live(ux, latex).text
        assert "Your LaTeX can be saved: it matches the characters the PDF draws." in good, latex
        assert "no text here" not in good and "own text" not in good, latex
    wrong = live(ux, r"\Psi").text  # a drawn Φ read as a Ψ is still caught
    assert "The PDF has φ where your edit has ψ." in wrong
    assert "Your LaTeX differs from the PDF where it changes the meaning." in wrong
    assert "no text here" not in wrong
    assert edits(ux) == []


def test_the_live_check_needs_the_owner_a_token_and_an_equation(ux):
    assert live(ux, "x", target="p1-e6").status_code == 404  # a figure
    assert live(ux, "x", target="p9-e9").status_code == 404
    forged = ux.browser.post(
        f"/jobs/{ux.job_id}/review/p1-e2/check", data={"csrf_token": "forged", "latex": "x"}
    )
    assert forged.status_code == 403
    # Signed out in another tab: the session's token still matches, and the answer is
    # empty, so the page the reviewer is typing in stays as it is.
    csrf = token(ux.browser, f"/jobs/{ux.job_id}/review")
    with session_scope(ux.ctx.factory) as session:
        job = session.get(Job, ux.job_id)
        assert job is not None
        job.user.session_version += 1
    gone = ux.browser.post(
        f"/jobs/{ux.job_id}/review/p1-e2/check", data={"csrf_token": csrf, "latex": "x"}
    )
    assert gone.status_code == 204 and gone.text == ""


def test_the_live_check_logs_no_content(ux, caplog, capsys):
    import logging

    caplog.set_level(logging.DEBUG)
    live(ux, r"\SECRETLATEX{x} + \omega")
    assert "SECRETLATEX" not in caplog.text
    assert "SECRETLATEX" not in capsys.readouterr().out


# --------------------------------------------------------------------------- MF14


def undo(env, version: str, **extra):
    data = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review"), "version": version}
    return env.browser.post(f"/jobs/{env.job_id}/undo", data=data | extra)


def test_undo_puts_the_last_decision_back(ux):
    response = post(ux, "p1-e2", action="edit", latex=r"\boldsymbol{\omega}", version="0")
    page = ux.browser.get(response.headers["location"]).text
    notice = section(page, '<div class="decision-notice"', "</div>")
    assert f'action="/jobs/{ux.job_id}/undo"' in notice
    assert 'name="version" value="1"' in notice
    assert '>Undo<span class="visually-hidden"> this decision</span>' in notice
    response = undo(ux, "1")
    assert response.status_code == 303
    assert response.headers["location"] == f"/jobs/{ux.job_id}/review?item=p1-e2"
    fix = stored(ux).fix_for("p1-e2")
    assert fix.status.value == "needs_review" and fix.equation.latex == r"\omega"
    assert not fix.reviewed
    assert [c.code for c in fix.checks if not c.passed] == ["style_mismatch"]  # as before
    assert version_of(ux) == 2
    assert [e.action for e in edits(ux)] == ["edit", "undo"]
    back = ux.browser.get(response.headers["location"]).text
    assert "Equation 1: Undone. It is waiting for your decision again. 3 decisions left." in (
        text_of(back)
    )
    heading = re.search(r'<h2 id="decision-title"[^>]*>', back).group(0)
    assert "autofocus" in heading  # focus is back on the decision
    assert "/undo" not in section(back, '<div class="decision-notice"', "</div>")  # no undo of undo
    # The output is the one from before the decision, re-rendered.
    assert "bold omega" not in (ux.job(ux.job_id).html or "")


# --------------------------------------------------------------------------- MF19 session end

JOB = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize(
    ("path", "kept"),
    [
        (f"/jobs/{JOB}/review?item=p1-e2&page=2&accepted=1", True),
        ("//elsewhere.example/app", False),
        ("https://elsewhere.example/app", False),
    ],
)
def test_only_pages_of_this_app_are_come_back_to(ux, path, kept):
    from types import SimpleNamespace

    from readablestem.web.return_to import safe_return

    request = SimpleNamespace(app=ux.browser.app)  # ty: ignore[invalid-argument-type]
    assert safe_return(request, path) == (path if kept else None)  # ty: ignore[invalid-argument-type]


def sign_out_elsewhere(env) -> None:
    """Sign out on another device: that ends every session of the account."""
    other = env.client()
    login(other, ALICE)
    assert other.post("/logout", data={"csrf_token": token(other)}).status_code == 303


def test_a_decision_after_the_session_ended_comes_back_after_sign_in(ux):
    csrf = token(ux.browser, f"/jobs/{ux.job_id}/review")
    sign_out_elsewhere(ux)
    fields = {"action": "edit", "latex": r"\boldsymbol{\omega}", "version": "0"}
    response = ux.browser.post(
        f"/jobs/{ux.job_id}/review/p1-e2", data={"csrf_token": csrf} | fields
    )
    assert response.status_code == 401
    page = response.text
    assert "<h1>Please sign in again</h1>" in page
    assert "Your session ended, so this was not saved." in page
    assert "Sign in again to come back to the same decision." in page
    assert 'href="/dev-login"' in page  # the sign-in choices are on the page itself
    # app.js shows this line when this tab kept a draft of that form.
    assert f'<p class="hint" data-draft-for="/jobs/{ux.job_id}/review/p1-e2" hidden>' in page
    assert "boldsymbol" not in page  # what was typed is never sent back by the server
    assert stored(ux).fix_for("p1-e2").status.value == "needs_review"
    response = login(ux.browser, ALICE)
    assert response.headers["location"] == f"/jobs/{ux.job_id}/review?item=p1-e2"
    assert "Decision 1 of 3" in screen(ux, "?item=p1-e2")
