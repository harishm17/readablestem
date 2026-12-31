"""T3-5: edit what the tool did not propose.

The words of a paragraph, a line made a heading, a picture or an equation the tool did not
find. Uses fixtures.web.review_doc (a real PDF and a result measured on it). The model is the
offline client with an answer set per test: no key, no cost. Every edit marks the HTML out of
date (it is made when somebody asks for it), is stored as a ReviewEdit, goes through the
review's version guard and can be undone.
"""

from __future__ import annotations

import dataclasses
import re
from html import unescape

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload, with_file
from readablestem.core.types import (
    ConversionOutput,
    DocumentResult,
    Element,
    Fix,
    Kind,
    Status,
)
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import equation_step
from readablestem.web import page_edits
from readablestem.web.database import utc_today
from readablestem.web.db import Blob, Job, session_scope
from readablestem.web.quota import rereads_used

PARAGRAPH = "p1-e1"  # "A rigid body turning with angular velocity ⟦p1-e2⟧ moves a point ..."
PLAIN = "p1-e4"  # "Discuss vectors and scalars with the class."
CODE = "p1-e8"
ENTRY = "p1-e9"
NEXT = "p1-e10"  # a plain paragraph, then another: the two sit side by side
AFTER = "p1-e11"
OPTIONS = "p1-e12"  # list item "(A) 3 m (B) 5 m (C) 7 m", layout flagged it: a decision waits

EQUATION_ANSWER = {"is_equation": True, "latex": "x^2 + 1", "confidence": 0.99}


def edit_output() -> ConversionOutput:
    output = review_output()
    result = output.result
    result.elements.append(
        Element(id=CODE, kind=Kind.PARAGRAPH, page=0, bbox=(72.0, 600.0, 540.0, 640.0), order=50,
                text="for i in range(3):\n    print(i)", preformatted=True)
    )  # fmt: skip
    result.elements.append(
        Element(id=ENTRY, kind=Kind.PARAGRAPH, page=0, bbox=(72.0, 650.0, 540.0, 670.0), order=51,
                text="Vector a quantity with size and direction", term_end=6)
    )  # fmt: skip
    for number, eid in enumerate((NEXT, AFTER)):
        top = 680.0 + 20 * number
        result.elements.append(
            Element(id=eid, kind=Kind.PARAGRAPH, page=0, bbox=(72.0, top, 540.0, top + 15.0),
                    order=52 + number, text=f"A paragraph beside it, number {number + 1}.")
        )  # fmt: skip
    options = Element(
        id=OPTIONS, kind=Kind.LIST_ITEM, page=0, bbox=(72.0, 720.0, 540.0, 735.0), order=54,
        text="3 m (B) 5 m (C) 7 m", list_marker="(A)", list_ordered=True, list_level=0,
        reasons=["option_labels"],
    )  # fmt: skip
    result.elements.append(options)
    result.fixes.append(
        Fix(element_id=OPTIONS, kind=Kind.LIST_ITEM, status=Status.NEEDS_REVIEW,
            review="required", sources=["text"], reason="text.option_labels")
    )  # fmt: skip
    return output


@pytest.fixture
def edits(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = edit_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def stored(env) -> DocumentResult:
    return DocumentResult.model_validate(env.job(env.job_id).result_json)


def version(env) -> str:
    return str(env.job(env.job_id).result_version or 0)


def edit_post(env, element_id: str, **fields):
    path = f"/jobs/{env.job_id}/review"
    data = {"csrf_token": token(env.browser, path), "version": version(env)} | fields
    return env.browser.post(f"/jobs/{env.job_id}/edit/{element_id}", data=data)


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def element(env, element_id: str) -> Element:
    found = next(e for e in stored(env).elements if e.id == element_id)
    return found


def test_options_run_together_are_split_from_their_card(edits):
    """A list item whose options ran together: its card offers to split it one part per
    option (the page tools' split), and "keep the original", which would give students the
    same words as "Looks right", is not a choice."""
    page = edits.browser.get(f"/jobs/{edits.job_id}/review?item={OPTIONS}").text
    form = re.search(
        rf'<form[^>]*action="/jobs/{edits.job_id}/edit/{OPTIONS}".*?</form>', page, re.S
    )
    assert form is not None and 'name="action" value="split"' in form.group(0)
    assert 'data-role="split-options"' in page
    lines = unescape(re.search(r'name="lines" value="([^"]*)"', form.group(0)).group(1))
    path = f"/jobs/{edits.job_id}/review"
    reject = {
        "csrf_token": token(edits.browser, path),
        "version": version(edits),
        "action": "reject",
    }
    assert edits.browser.post(f"{path}/{OPTIONS}", data=reject).status_code == 422
    assert edit_post(edits, OPTIONS, action="split", lines=lines).status_code == 303
    result = stored(edits)
    parts = [e for e in result.elements if e.kind is Kind.LIST_ITEM and e.order >= 54]
    assert [(e.list_marker, e.text) for e in parts][:3] == [
        ("(A)", "3 m"),
        ("(B)", "5 m"),
        ("(C)", "7 m"),
    ]
    assert not any(f.pending for f in result.fixes if f.element_id == OPTIONS)


# --------------------------------------------------------------------------- the words


def test_changing_the_words_keeps_the_equation_where_it_is(edits):
    typed = "A rigid body turning with angular velocity [equation 1] moves a point r quickly."
    response = edit_post(edits, PARAGRAPH, action="text", text=typed)
    assert response.status_code == 303
    assert "tools=1" in response.headers["location"]
    kept = element(edits, PARAGRAPH)
    assert (
        kept.text == "A rigid body turning with angular velocity ⟦p1-e2⟧ moves a point r quickly."
    )
    job = edits.job(edits.job_id)
    assert job.html_stale is True  # nothing rendered on the click
    html = with_file(edits).html or ""
    assert "moves a point r quickly." in html
    assert "<math" in html.split("moves a point r quickly")[0].split("angular velocity")[-1]


def test_words_typed_in_another_language_lose_the_mark_of_the_old_ones(edits):
    with session_scope(edits.ctx.factory) as session:
        job = session.get(Job, edits.job_id)
        elements = [
            e | {"lang": "fr"} if e["id"] == PLAIN else e for e in job.result_json["elements"]
        ]
        job.result_json = {**job.result_json, "elements": elements}
    english = "The velocity of a particle is the rate of change of its position with time."
    for typed, lang in [("La vitesse.", "fr"), (english, None)]:
        assert edit_post(edits, PLAIN, action="text", text=typed).status_code == 303
        assert element(edits, PLAIN).lang == lang


def test_words_opened_from_their_question_lead_back_to_it_while_it_is_open(edits):
    """The question's link leads to the field of the words, and saving them to the question
    again, which still waits; a save from the list of the page's lines stays at the page's tools."""

    # A question that new words alone do not answer, and one that they do.
    fix = {"element_id": PLAIN, "kind": "paragraph", "status": "needs_review"}
    fix |= {"review": "required", "reason": "low_confidence"}
    words = {**fix, "element_id": NEXT, "reason": "text.rtl_order"}
    with session_scope(edits.ctx.factory) as session:
        job = session.get(Job, edits.job_id)
        job.result_json = {**job.result_json, "fixes": [*job.result_json["fixes"], fix, words]}
    review = f"/jobs/{edits.job_id}/review"
    card = edits.browser.get(f"{review}?item={PLAIN}").text
    link = unescape(re.search(r'href="([^"]*)" data-role="change-words"', card).group(1))
    address, field = link.split("#")
    opened = edits.browser.get(address).text
    assert f'<textarea id="{field}" name="text"' in opened
    form = re.search(rf'<form[^>]*/edit/{PLAIN}".*?</form>', opened, re.S).group(0)
    kept = dict(re.findall(r'type="hidden" name="(after|action)" value="(\w+)"', form))
    refused = edit_post(edits, PLAIN, **kept, text="")
    assert refused.status_code == 422 and 'name="after"' in refused.text
    saved = edit_post(edits, PLAIN, **kept, text="Discuss vectors with the class.")
    assert saved.headers["location"] == f"{review}?item={PLAIN}"
    assert stored(edits).fix_for(PLAIN).pending
    assert "The text was changed." in text_of(edits.browser.get(saved.headers["location"]).text)
    listed = edit_post(edits, PLAIN, action="text", text="Discuss scalars with the class.")
    assert "tools=1" in listed.headers["location"]
    # Words that answer it lead on to the next question, not back to one left open before it.
    answered = edit_post(edits, NEXT, **kept, text="A paragraph beside it, read again.")
    assert answered.headers["location"].startswith(f"{review}?item={OPTIONS}")


def test_a_number_typed_into_a_heading_stands_for_the_one_latex_printed(edits):
    edit_post(edits, NEXT, action="heading", level="2")
    with session_scope(edits.ctx.factory) as session:
        job = session.get(Job, edits.job_id)
        elements = [
            e | {"printed": "1.1 "} if e["id"] == NEXT else e for e in job.result_json["elements"]
        ]
        job.result_json = {**job.result_json, "elements": elements}
    for typed, shown in [("Bodies", "1.1 Bodies"), ("2.3 Bodies", "2.3 Bodies")]:
        assert edit_post(edits, NEXT, action="text", text=typed).status_code == 303
        heading = re.search(rf'<h2[^>]*id="{NEXT}".*?</h2>', with_file(edits).html or "", re.S)
        assert heading and text_of(heading.group(0)) == shown


def test_an_equation_may_not_be_left_out_or_repeated_or_invented(edits):
    for typed, problem in [
        (
            "A rigid body turning with angular velocity omega moves a point.",
            "Keep the mark [equation 1] in the text, or remove the equation as well.",
        ),
        ("It is [equation 1] and [equation 1] again.", "twice"),
        ("Angular velocity [equation 1] and ⟦p1-e5⟧ here.", "⟦p1-e5⟧"),
    ]:
        response = edit_post(edits, PARAGRAPH, action="text", text=typed)
        assert response.status_code == 422, typed
        assert problem in unescape(response.text)
        assert "[equation 1]" in unescape(response.text)
    assert element(edits, PARAGRAPH).text and "⟦p1-e2⟧" in (element(edits, PARAGRAPH).text or "")


def test_the_words_are_cleaned_and_escaped_like_any_text(edits):
    hostile = 'Use <script>alert(1)</script> "x" & y​\x00 now'
    response = edit_post(edits, PLAIN, action="text", text=hostile)
    assert response.status_code == 303
    kept = element(edits, PLAIN)
    assert kept.text == 'Use <script>alert(1)</script> "x" & y now'
    html = with_file(edits).html or ""
    assert "<script>alert(1)</script>" not in html
    assert "Use &lt;script&gt;alert(1)&lt;/script&gt; &quot;x&quot; &amp; y now" in html or (
        "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    )
    assert "\x00" not in html and "​" not in html


@pytest.mark.parametrize(
    ("typed", "problem"),
    [
        ("Discuss vectors and scalars with the class.", "Nothing changed"),
        ("x " * 3001, "under 6000 characters"),
    ],
)
def test_text_that_cannot_be_used_is_refused_with_what_was_typed(edits, typed, problem):
    response = edit_post(edits, PLAIN, action="text", text=typed)
    assert response.status_code == 422
    assert problem in unescape(response.text)
    assert element(edits, PLAIN).text == "Discuss vectors and scalars with the class."
    assert 'aria-invalid="true"' in response.text


def test_undo_gives_the_words_back(edits):
    edit_post(edits, PLAIN, action="text", text="Something else entirely.")
    path = f"/jobs/{edits.job_id}/review"
    done = edits.browser.post(
        f"/jobs/{edits.job_id}/undo",
        data={"csrf_token": token(edits.browser, path), "version": version(edits)},
    )
    assert done.status_code == 303
    assert element(edits, PLAIN).text == "Discuss vectors and scalars with the class."


# --------------------------------------------------------------------------- a line made a heading


def test_a_paragraph_is_made_a_heading(edits):
    response = edit_post(edits, PLAIN, action="heading", level="2")
    assert response.status_code == 303
    result = stored(edits)
    made = element(edits, PLAIN)
    fix = result.fix_for(PLAIN)
    assert made.kind is Kind.HEADING
    assert fix is not None and fix.heading is not None and fix.heading.level == 2
    assert fix.status is Status.EDITED and fix.reviewed
    html = with_file(edits).html or ""
    assert f'<h2 id="{PLAIN}">Discuss vectors and scalars with the class.</h2>' in html
    assert edits.job(edits.job_id).html_stale is False  # made when asked for


# --------------------------------------------------------------------------- one paragraph left out


def test_a_paragraph_left_out_is_listed_to_put_back_named_in_the_record_and_not_in_the_file(edits):
    page = f"/jobs/{edits.job_id}/review?page=1&tools=1&change={PLAIN}"
    assert "Leave it out" in edits.browser.get(page).text
    assert edit_post(edits, PLAIN, action="leave_out").status_code == 303
    html = with_file(edits).html or ""
    assert "Discuss vectors and scalars" not in html
    assert "One paragraph or list item on page 1 of the original PDF was left out" in text_of(html)
    # Not deleted: the page's card still lists it, as left out, with a way back.
    shown = unescape(edits.browser.get(page.replace(f"&change={PLAIN}", "")).text)
    assert "left out of the student file" in shown and "Put it back" in shown
    assert "Discuss vectors and scalars" in shown
    # The record says which words were taken out.
    record = text_of(edits.browser.get(f"/jobs/{edits.job_id}/record").text)
    assert "Left a paragraph out of the student file" in record
    assert "Discuss vectors and scalars with the class." in record
    # The summary holds the words from the stored paragraph itself, so one left out by a
    # carried change (whose row has no words) is named too.
    assert "Page 1: “Discuss vectors and scalars with the class.”" in record
    # Back, and the file is whole again.
    assert edit_post(edits, PLAIN, action="put_back").status_code == 303
    assert "Discuss vectors and scalars" in (with_file(edits).html or "")
    assert not stored(edits).left_out_blocks
    assert edit_post(edits, PLAIN, action="put_back").status_code == 422  # not left out now
    # Left out again, from a decision's card this time (on to the next decision), then undone.
    left = edit_post(edits, PLAIN, action="leave_out", after="review")
    assert left.headers["location"] == f"/jobs/{edits.job_id}/review"
    path = f"/jobs/{edits.job_id}/review"
    done = edits.browser.post(
        f"/jobs/{edits.job_id}/undo",
        data={"csrf_token": token(edits.browser, path), "version": version(edits)},
    )
    assert done.status_code == 303
    assert element(edits, PLAIN).text == "Discuss vectors and scalars with the class."
    assert not stored(edits).left_out_blocks and not [
        n for n in stored(edits).notices if n.code == "block_omitted"
    ]


# --------------------------------------------------------------------------- pictures


BOX = {"left": "10", "top": "55", "right": "50", "bottom": "70"}


def add_post(env, kind: str, number: int = 1, **fields):
    path = f"/jobs/{env.job_id}/review"
    data = {"csrf_token": token(env.browser, path), "version": version(env), "kind": kind}
    return env.browser.post(f"/jobs/{env.job_id}/pages/{number}/add", data=data | BOX | fields)


def test_a_picture_is_added_with_its_alt_text(edits):
    # The region is shown as it would be cut, before anything is added.
    preview = edits.browser.get(f"/jobs/{edits.job_id}/pages/1/region.png", params=BOX)
    assert preview.status_code == 200 and preview.content.startswith(b"\x89PNG")
    response = add_post(edits, "picture", alt="A sketch of a cart on a ramp.")
    assert response.status_code == 303
    assert "item=p1-x1" in response.headers["location"]
    result = stored(edits)
    added = next(e for e in result.elements if e.id == "p1-x1")
    fix = result.fix_for("p1-x1")
    assert added.kind is Kind.FIGURE and added.page == 0
    assert (
        fix is not None
        and fix.figure is not None
        and fix.figure.alt == "A sketch of a cart on a ramp."
    )
    assert fix.status is Status.EDITED and fix.reviewed and fix.review == "none"
    # It takes an order number of its own.
    assert len({e.order for e in result.elements}) == len(result.elements)
    with session_scope(edits.ctx.factory) as session:
        crop = session.scalar(select(Blob).where(Blob.kind == "crop", Blob.element_id == "p1-x1"))
        assert crop is not None and crop.content.startswith(b"\x89PNG")
    html = with_file(edits).html or ""
    assert 'alt="A sketch of a cart on a ramp."' in html
    assert edits.job(edits.job_id).cost_usd == 0.01  # the conversion's own: no model was asked


@pytest.mark.parametrize(
    ("alt", "problem"),
    [
        ("", "Write the alt text"),
        ("<script>alert(1)</script>", "was not saved"),
    ],
)
def test_alt_text_for_an_added_picture_is_checked_like_any_alt_text(edits, alt, problem):
    response = add_post(edits, "picture", alt=alt)
    assert response.status_code == 422
    assert problem in unescape(response.text)
    assert not any(e.id == "p1-x1" for e in stored(edits).elements)
    assert "region.png" in response.text  # still on step two, the numbers kept
    assert "<script>alert(1)</script>" not in response.text


def test_a_region_off_the_page_or_too_small_is_refused(edits):
    for bad in (
        {"left": "-5"},
        {"right": "150"},
        {"left": "40", "right": "40.2"},
        {"left": "0", "top": "0", "right": "100", "bottom": "100"},
        {"left": "nan"},
    ):
        response = add_post(edits, "picture", alt="x y z", **bad)
        assert response.status_code == 422, bad
    assert not any(e.id.startswith("p1-x") for e in stored(edits).elements)


def test_the_most_that_can_be_added_is_limited(edits, monkeypatch):
    monkeypatch.setattr(page_edits, "MAX_ADDED", 2)
    for n in range(page_edits.MAX_ADDED):
        assert (
            add_post(edits, "picture", alt=f"Picture number {n + 1} of the set.").status_code == 303
        )
    response = add_post(edits, "picture", alt="One too many pictures.")
    assert response.status_code == 422
    assert "added already" in unescape(response.text)


def test_the_stale_form_adds_nothing(edits):
    old = version(edits)
    edit_post(edits, PLAIN, action="text", text="Changed.")
    path = f"/jobs/{edits.job_id}/review"
    data = {
        "csrf_token": token(edits.browser, path),
        "version": old,
        "kind": "picture",
        "alt": "x y z",
    } | BOX
    response = edits.browser.post(f"/jobs/{edits.job_id}/pages/1/add", data=data)
    assert response.status_code == 303
    assert not any(e.id.startswith("p1-x") for e in stored(edits).elements)
    landed = unescape(edits.browser.get(response.headers["location"]).text)
    assert "Nothing was changed" in landed and "make the change again" in landed  # a next step


# --------------------------------------------------------------------------- equations


def with_model(env, answer):
    """The offline client answers equation reads with `answer` (None: the model refuses)."""
    env.clients = []

    def factory(settings, budget):
        client = FakeVisionClient(budget=budget, defaults={"equation": answer} if answer else {})
        env.clients.append(client)
        return client

    env.ctx.client_factory = factory


def test_an_equation_read_is_refused_when_the_document_has_used_its_allowance(tmp_path):
    env = WebEnv(tmp_path, max_usd_per_job=0.0001, max_usd_per_page=0.0001)
    env.converter.output = edit_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        with_model(env, EQUATION_ANSWER)
        response = add_post(env, "equation")
        assert response.status_code == 422
        assert "This document has reached its limit" in unescape(response.text)
        assert not any(e.id == "p1-x1" for e in stored(env).elements)
        assert env.job(env.job_id).cost_usd == pytest.approx(0.01, abs=1e-9)  # the conversion's


def _rereads_today(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return rereads_used(session, next(iter(_user_ids(env))), utc_today())


def test_the_same_crop_read_again_is_answered_from_the_record(edits, monkeypatch):
    """F-093: the second read of one crop makes no call, charges nothing and counts nothing;
    a changed prompt is another question."""
    with_model(edits, EQUATION_ANSWER)
    before = edits.job(edits.job_id)
    assert add_post(edits, "equation").status_code == 303
    one = edits.job(edits.job_id)
    assert add_post(edits, "equation").status_code == 303
    two = edits.job(edits.job_id)
    assert sum(len(c.requests) for c in edits.clients) == 1
    assert one.model_calls == before.model_calls + 1 and two.model_calls == one.model_calls
    assert one.cost_usd > before.cost_usd and two.cost_usd == one.cost_usd
    assert _rereads_today(edits) == 1  # an invited account is counted, not limited
    assert [e.id for e in stored(edits).elements if e.id.startswith("p1-x")] == ["p1-x1", "p1-x2"]

    real = equation_step.load_prompt
    monkeypatch.setattr(
        equation_step,
        "load_prompt",
        lambda name: dataclasses.replace(real(name), version="changed"),
    )
    assert add_post(edits, "equation").status_code == 303
    assert sum(len(c.requests) for c in edits.clients) == 2
    assert _rereads_today(edits) == 2


def _user_ids(env):
    with session_scope(env.ctx.factory) as session:
        return {j.user_id for j in session.scalars(select(Job))}


def test_reads_are_rate_limited_per_person(tmp_path):
    env = WebEnv(tmp_path, rate_limits_enabled=True)
    env.converter.output = edit_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        with_model(env, EQUATION_ANSWER)
        env.ctx.limiter.rules["reread"] = type(env.ctx.limiter.rules["reread"])(1, 600)
        codes = [add_post(env, "equation").status_code for _ in range(2)]
        assert codes == [303, 429]
