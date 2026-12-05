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


def test_every_form_carries_the_version_its_page_was_drawn_at(ux):
    page = screen(ux)
    forms = re.findall(
        r"<form method=\"post\" action=\"/jobs/[^\"]+/review/[^\"]+\".*?</form>", page, re.S
    )
    assert forms
    for form in forms:
        assert '<input type="hidden" name="version" value="0">' in form
    listing = ux.browser.get(f"/jobs/{ux.job_id}/review/list").text
    assert listing.count('name="version" value="0"') == listing.count('name="view" value="list"')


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


def test_stale_group_and_list_view_writes_are_refused_too(ux):
    # One member of the group decided in another tab: the group action, drawn before, is refused.
    assert post(ux, "p1-e7", action="accept", version="0").status_code == 303
    group = post(ux, GROUP, action="reject", version="0")
    assert group.status_code == 409
    assert "Your choice was not saved" in group.text
    assert {f.status.value for f in stored(ux).fixes if f.group_key == GROUP} == {
        "accepted",
        "needs_review",
    }
    assert post(ux, "p1-e6", action="accept", version="1").status_code == 303
    listed = post(ux, "p1-e6", action="reject", version="1", view="list")
    assert listed.status_code == 409
    assert "<h1>All items as a list</h1>" in listed.text
    assert (
        f'href="/jobs/{ux.job_id}/review/list?at=item-p1-e6#item-p1-e6">Reload this page</a>'
        in listed.text
    )
    assert stored(ux).fix_for("p1-e6").status.value == "accepted"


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


def test_bold_omega_typed_as_words_is_caught(ux):
    response = post(ux, "p1-e2", action="edit", latex=r"bold \omega", version="0")
    assert response.status_code == 422
    assert "Your edit has b, d, l and o, which the PDF does not." in text_of(panel(response.text))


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


def test_the_one_click_fix_is_offered_only_when_save_edit_takes_it(ux, monkeypatch):
    from readablestem.web import compare, edit_check

    result = stored(ux)
    element = next(e for e in result.elements if e.id == "p1-e2")
    fix = result.fix_for("p1-e2")
    found = compare.compare_equation(element, fix)
    suggestion = compare.suggest_fix(element, fix, found)
    assert suggestion is not None and suggestion.latex == r"\boldsymbol{\omega}"
    real = edit_check.check_equation_edit

    def differs(*args):
        checked = real(*args)
        checked.meaning = ["The PDF has 8 where your edit has 3."]
        return checked

    monkeypatch.setattr(edit_check, "check_equation_edit", differs)
    assert compare.suggest_fix(element, fix, found) is None


def test_saving_an_unchanged_edit_changes_nothing(ux):
    response = post(ux, "p1-e2", action="edit", latex="  \\omega ", version="0")
    assert response.status_code == 422
    assert (
        "Nothing changed. Choose Accept to keep it as it is, or change the LaTeX first."
        in text_of(panel(response.text))
    )
    alt = "A car on a road between a house and a school."
    response = post(ux, "p1-e6", action="edit", alt=alt, version="0")
    assert response.status_code == 422
    assert "Nothing changed." in text_of(panel(response.text))
    assert edits(ux) == [] and version_of(ux) == 0


def test_saving_a_rejected_figures_text_unchanged_puts_it_back(ux):
    assert post(ux, "p1-e6", action="reject", acknowledge="on", version="0").status_code == 303
    alt = "A car on a road between a house and a school."
    assert post(ux, "p1-e6", action="edit", alt=alt, version="1").status_code == 303
    assert stored(ux).fix_for("p1-e6").status.value == "edited"


@pytest.mark.parametrize(
    ("latex", "sentence"),
    [
        (r"\frac{a}{b", "It has one more { than }: add the missing }."),
        (r"\frac{a}}{b}", "It has one more } than {: add the missing {."),
        (r"\omegaa + \foo", r"\omegaa and \foo are not commands this tool supports"),
        (r"\input{x}", r"\input could read files or change settings, so it is never allowed."),
        (r"\begin{tikzpicture}x\end{tikzpicture}", "The tikzpicture environment is not supported"),
    ],
)
def test_latex_that_cannot_be_used_is_explained_by_naming_the_problem(latex, sentence):
    from readablestem.pipeline.validate import check_latex
    from readablestem.web.edit_check import latex_problems

    failed = [c for c in check_latex(latex) if not c.passed]
    said = " ".join(latex_problems(latex, failed))
    assert said.startswith(sentence) or f" {sentence}" in said, said
    assert "latex." not in said  # no check codes


def test_the_edit_checks_are_the_equation_steps_own():
    """`web.edit_check.evaluate` runs the step's evaluation without a model answer: the
    same checks, codes and MathML as `equation_step._evaluate` on the same LaTeX."""
    from readablestem.core.types import Element, Kind
    from readablestem.pipeline import equation_step
    from readablestem.web.edit_check import evaluate

    cases = [
        (r"\omega", "𝛚", "inline"),
        (r"\boldsymbol{\omega}", "𝛚", "inline"),
        (r"e^{\lambda t}", "e−λt", "block"),
        (r"v = d / t", "v = d / t", "block"),
        (r"x^2 + 3", "x2 + 8", "block"),
        (r"\mathbf{d}_0 = 0", "\U0001d41d\U0001d7ce = 0", "block"),
        (r"\frac{a}{b", "a b", "block"),
        (r"a + b", None, "block"),
    ]
    for latex, text, display in cases:
        element = Element(
            id="p1-e1", kind=Kind.EQUATION, page=0, bbox=(0, 0, 1, 1), order=0, text=text,
            display=display,
        )  # fmt: skip
        output = equation_step.EquationOutput(is_equation=True, latex=latex, confidence=1.0)
        step = equation_step._evaluate(output, [], element, display)
        mathml, speech, checks = evaluate(step.latex, display, element)
        assert mathml == step.mathml, latex
        assert speech == step.speech, latex
        assert [(c.name, c.passed, c.code) for c in checks] == [
            (c.name, c.passed, c.code) for c in step.checks
        ], latex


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


def test_the_live_check_says_what_save_edit_would(ux):
    response = live(ux, r"{\omega}")
    assert response.status_code == 200
    html = response.text
    assert "<!doctype" not in html.lower()  # a fragment, not a page
    assert "Differs from the PDF:" in html
    assert "The ω is bold in the PDF (a vector) but plain in your edit." in html
    assert '<p id="live-status-p1-e2" hx-swap-oob="innerHTML">' in html
    assert "Your LaTeX differs from the PDF where it changes the meaning." in html
    assert '<math xmlns="http://www.w3.org/1998/Math/MathML"' in html  # the preview
    good = live(ux, r"\boldsymbol{\omega}").text
    assert "Your LaTeX can be saved: it matches the PDF&#39;s own text." in good
    assert "Read aloud roughly as:</span> “bold omega”" in good
    broken = live(ux, r"\frac{a}{b").text
    assert "Cannot be used yet:" in broken and "It has one more { than }" in broken
    assert "Your LaTeX cannot be saved yet. The problem is listed below." in broken
    # Unchanged: nothing to say, and the status emptied.
    same = live(ux, r"\omega").text
    assert "<math" not in same
    assert '<p id="live-status-p1-e2" hx-swap-oob="innerHTML"></p>' in same
    assert stored(ux).fix_for("p1-e2").status.value == "needs_review"  # nothing saved
    assert edits(ux) == []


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


def test_undo_a_group_decision_and_a_stale_or_empty_undo(ux):
    assert post(ux, GROUP, action="reject", version="0").status_code == 303
    assert undo(ux, "0").status_code == 303  # a page from before that decision: refused
    assert {f.status.value for f in stored(ux).fixes if f.group_key == GROUP} == {"rejected"}
    page = screen(ux)
    assert "Nothing was undone" in page and "undo again if you still want to" in page  # a next step
    response = undo(ux, "1")
    assert response.headers["location"] == f"/jobs/{ux.job_id}/review?item={GROUP}"
    assert {f.status.value for f in stored(ux).fixes if f.group_key == GROUP} == {"needs_review"}
    back = ux.browser.get(response.headers["location"]).text
    assert "Repeated heading “Teacher Support”: Undone. They are waiting for your decision" in (
        text_of(back)
    )
    # Undoing again would undo the undo: not offered, and refused.
    undo(ux, "2")
    assert {f.status.value for f in stored(ux).fixes if f.group_key == GROUP} == {"needs_review"}
    assert "There is nothing to undo here." in screen(ux)
    assert undo(ux, "").status_code == 303 and version_of(ux) == 2  # no version: refused


def test_the_skip_link_goes_straight_to_the_decision(ux):
    page = screen(ux)
    links = re.findall(r'<a class="skip-link" href="([^"]+)">([^<]+)</a>', page)
    assert links == [("#main", "Skip to main content"), ("#decision-title", "Skip to the decision")]
    assert 'id="decision-title" tabindex="-1"' in page


# --------------------------------------------------------------------------- BW12, the text layer


def spoken(env, element_id: str, speech: str) -> None:
    """Give a stored proposal the reading the pipeline would (the fixture stores its
    LaTeX there)."""
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None and job.result_json is not None
        data = dict(job.result_json)
        data["fixes"] = [
            fix | {"equation": fix["equation"] | {"speech": speech}}
            if fix["element_id"] == element_id
            else fix
            for fix in data["fixes"]
        ]
        job.result_json = data


@pytest.mark.parametrize(
    ("said", "text_layer"),
    [
        ("x squared plus y squared equals r squared", "x2 + y2 = r2"),  # flat superscripts
        ("sine theta", "sin θ"),  # a function name
        ("v equals d divided by t", "v = d / t"),
        ("the fraction a plus b over c end fraction", "a + b c"),  # structure words
        ("double-struck cap R to the power n", "Rn"),  # a style the PDF cannot carry
        ("omega", ""),
        ("", "𝛚"),
    ],
)
def test_structure_and_unseen_styles_are_never_marked(said, text_layer):
    from readablestem.web.speech_diff import spoken_diff

    assert spoken_diff(said, text_layer) is None


# --------------------------------------------------------------------------- MF19 session end

JOB = "0123456789abcdef0123456789abcdef"


@pytest.mark.parametrize(
    ("path", "kept"),
    [
        ("/app", True),
        ("/admin", True),
        (f"/jobs/{JOB}", True),
        (f"/jobs/{JOB}/review", True),
        (f"/jobs/{JOB}/review?item=p1-e2&page=2&accepted=1", True),
        (f"/jobs/{JOB}/review/list", True),
        (f"/jobs/{JOB}/view", True),
        ("/courses", True),  # every page of a signed-in person is built from the routes
        ("/account", True),
        (f"/jobs/{JOB}/share", True),
        (f"/jobs/{JOB}/listen", True),
        ("//elsewhere.example/app", False),
        ("/\\elsewhere.example", False),
        ("https://elsewhere.example/app", False),
        ("/app?next=//elsewhere.example", False),
        (f"/jobs/{JOB}/review?item=%3Cscript%3E", False),
        ("/jobs/../app", False),
        ("/static/app.js", False),  # not a page of a signed-in person
        (f"/jobs/{JOB}/nothing-here", False),
        ("/login", False),
        ("", False),
        (None, False),
    ],
)
def test_only_pages_of_this_app_are_come_back_to(ux, path, kept):
    from types import SimpleNamespace

    from readablestem.web.return_to import safe_return

    request = SimpleNamespace(app=ux.browser.app)  # ty: ignore[invalid-argument-type]
    assert safe_return(request, path) == (path if kept else None)  # ty: ignore[invalid-argument-type]


def test_signing_in_comes_back_to_the_page_and_not_to_one_of_its_pictures(ux):
    """A page whose session ended still asks for its pictures and stylesheet: they are not
    where signing in goes."""
    ux.browser.cookies.clear()
    page = f"/jobs/{ux.job_id}/review"
    assert ux.browser.get(page, follow_redirects=False).status_code == 303
    picture = ux.browser.get(
        f"/jobs/{ux.job_id}/pages/1.png",
        headers={"Sec-Fetch-Dest": "image"},
        follow_redirects=False,
    )
    assert picture.status_code == 303
    assert login(ux.browser, ALICE).headers["location"] == page


def test_a_form_posted_after_the_cookie_expired_gets_the_signed_out_page(ux):
    """Not only a decision: any form posted when nobody is signed in says the session ended
    (the cookie, and the form's token with it, were gone)."""
    ux.browser.cookies.clear()
    response = ux.browser.post("/courses", data={"csrf_token": "stale", "name": "Physics"})
    assert response.status_code == 403
    assert "Your session ended, so this was not saved." in response.text
    assert 'href="/dev-login"' in response.text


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
