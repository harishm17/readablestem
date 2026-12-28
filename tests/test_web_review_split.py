"""The review screen (routes/split.py): one decision at a time beside the page.

Uses the real-shaped document of fixtures.web.review_doc (a PDF made with PyMuPDF and the
result the pipeline would make of it) and the real validators, assembler and page
renderer. Decisions: 1 the bold omega read plain (equation p1-e2), 2 the figure p1-e6,
3 the "Teacher Support" heading group; one optional note (equation p1-e5).

The page image routes are in test_web_page_images.py; the list view (`/review/list`) in
test_web_review*.py; axe, reflow and keyboard in test_web_review_split_browser.py.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import re
from html import unescape

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import GROUP, review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from readablestem.core import triage
from readablestem.core.types import Check, DocumentResult, Fix, Kind, ReaderDoubt, Status
from readablestem.pipeline.reading_alternatives import Doubt, resolve_doubts
from readablestem.web import listen
from readablestem.web.db import Job, ReviewEdit, session_scope
from readablestem.web.review import FIGURE_KEEP_ACK, apply_to_waiting
from readablestem.web.security import APP_CSP


@pytest.fixture
def split(tmp_path):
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
    """Visible-ish text: tags removed, whitespace collapsed."""
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def section(html: str, start: str, end: str) -> str:
    begin = html.index(start)
    return html[begin : html.index(end, begin)]


def panel(html: str) -> str:
    return section(html, 'id="decision"', 'id="page-view"')


def stored(env) -> DocumentResult:
    return DocumentResult.model_validate(env.job(env.job_id).result_json)


# --------------------------------------------------------------------------- deciding


def test_a_decision_sent_twice_is_saved_once(split):
    """The one submit rule (SW43): the same request token again gets the first answer and
    saves nothing; a new token for the decision the item has now gets "Already saved"; a
    form without a token is checked as before."""
    from readablestem.web.db import RequestToken

    page = panel(screen(split, "?item=p1-e2"))
    sent = re.search(r'name="request_token" value="([^"]+)"', page)
    assert sent, "the decision form carries a request token"
    first = post(split, "p1-e2", action="accept", version="0", request_token=sent.group(1))
    again = post(split, "p1-e2", action="accept", version="0", request_token=sent.group(1))
    assert first.status_code == again.status_code == 303
    assert again.headers["location"] == first.headers["location"]
    job = split.job(split.job_id)
    assert job.result_version == 1
    with session_scope(split.ctx.factory) as session:
        assert len(session.scalars(select(ReviewEdit)).all()) == 1
        (row,) = session.scalars(select(RequestToken)).all()
        assert row.route == "review.decide"
        assert set(row.outcome) == {"status", "location", "notices"}  # no content
    # No token, drawn at the old version: the item has that decision, by this reviewer.
    fresh = post(split, "p1-e2", action="accept", version="0")
    assert fresh.status_code == 303
    assert "Already saved" in text_of(split.browser.get(fresh.headers["location"]).text)
    # No token, another decision from the old page: refused as before.
    assert post(split, "p1-e2", action="reject", version="0").status_code == 409
    assert split.job(split.job_id).result_version == 1


def test_only_the_items_a_page_plays_are_read_aloud(split, monkeypatch):
    """A decided or optional item is one line of the screen: no speech is made for it, only for
    the items with a "Hear this" button."""
    assert post(split, "p1-e2", action="accept", version="0").status_code == 303
    read: list[str] = []
    real = listen.hear_for
    monkeypatch.setattr(listen, "hear_for", lambda *a, **k: read.append(a[0]) or real(*a, **k))
    for query in ("", "?accepted=1", "/list"):
        read.clear()
        page = screen(split, query)
        assert len(read) <= page.count("data-hear-a="), query
    assert read  # the list does play some


# --------------------------------------------------------------------------- contrast


def _contrast(a: str, b: str) -> float:
    def luminance(hex_colour: str) -> float:
        channels = [int(hex_colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_the_review_colours_have_enough_contrast():
    from pathlib import Path

    static = Path(__file__).parents[1] / "src/readablestem/web/static"
    css = (static / "tokens.css").read_text() + (static / "app.css").read_text()
    colours: dict[str, str] = {}
    for name, value in re.findall(r"(--[\w-]+):\s*(#[0-9a-fA-F]{6})", css):
        colours.setdefault(name, value)  # the light theme is declared first
    white = "#ffffff"
    # Marks are graphics on the white page image: 3:1 (WCAG 1.4.11).
    for mark in ("--pmark-required", "--pmark-current", "--pmark-optional", "--pmark-accepted"):
        assert _contrast(colours[mark], white) >= 3, mark
    # The numbers on the discs and the page counts are white text: 4.5:1.
    for disc in ("--pmark-required", "--pmark-current", "--ok"):
        assert _contrast(white, colours[disc]) >= 4.5, disc
    # Text on the review screen's own background.
    pairs = [
        ("--here", "--bg"),
        ("--ink-muted", "--bg"),
        ("--accent", "--bg"),
        ("--mark-optional", "--surface"),
    ]
    for text, background in pairs:
        assert _contrast(colours[text], colours[background]) >= 4.5, (text, background)


# --------------------------------------------------------------------------- older results


def _make_old(env) -> None:
    """Store the result as it was before tiers and page sizes existed, with the fields of the
    second automated check and the second maths reader that were deleted on 2026-12-14."""
    gone = {"check": "equation_match", "outcome": "ok", "probabilities": {"match": 0.9}}
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None and job.result_json is not None
        data = dict(job.result_json)
        data.pop("page_sizes", None)
        data["fixes"] = [
            {k: v for k, v in fix.items() if k not in {"review", "group_key", "group_size"}}
            | {"verifications": [gone]}
            for fix in data["fixes"]
        ]
        if data.get("image_pages") is not None:
            data["image_pages"] = data["image_pages"] | {"second_reader": {"reader": "local"}}
        job.result_json = data


def test_results_stored_before_page_sizes_and_tiers_still_load(split):
    _make_old(split)
    page = screen(split)
    # Without group keys each waiting heading is its own decision again.
    assert "Question 1 of 5" in page
    # Page sizes come from the PDF itself, so the marks are still placed.
    assert "The marks could not be placed" not in page
    assert "#box-p1-e2{left:" in section(page, "<style>", "</style>")


def test_a_page_of_size_zero_loses_its_marks_and_not_the_screen(split):
    """A PDF can state a page unit of 0: its size is then stored as 0 x 0."""
    with session_scope(split.ctx.factory) as session:
        job = session.get(Job, split.job_id)
        assert job is not None and job.result_json is not None
        sizes = job.result_json["page_sizes"]
        job.result_json = dict(job.result_json) | {"page_sizes": sizes | {"0": [0.0, 0.0]}}
    assert "#box-" not in mark_rules(split.browser.get(f"/jobs/{split.job_id}/review?item=p1-e2"))


def mark_rules(response) -> str:
    """The rules in the screen's own `<style>`, after checking that the policy of this answer
    allows exactly them: the app's policy with their hash and nothing else added."""
    (rules,) = re.findall(r"<style>(.*?)</style>", response.text, re.S)
    digest = base64.b64encode(hashlib.sha256(rules.encode()).digest()).decode()
    allowed = APP_CSP.replace("style-src 'self'", f"style-src 'self' 'sha256-{digest}'")
    assert response.headers["content-security-policy"] == allowed != APP_CSP
    return rules


def test_the_policy_of_each_screen_allows_its_own_mark_rules_and_no_other_page_changes(split):
    base = f"/jobs/{split.job_id}/review"
    assert "#box-p1-e2{left:" in mark_rules(split.browser.get(f"{base}?item=p1-e2"))
    # Beside another page than its own: that page's marks, and the size of the equation.
    beside = mark_rules(split.browser.get(f"{base}?item=p1-e2&page=2"))
    assert "#cmp-p1-e2{max-width:" in beside
    assert mark_rules(split.browser.get(f"{base}?mode=page&page=2"))
    refused = post(split, "p1-e2", action="edit", latex="\\input{x}", view="split")
    assert refused.status_code == 422
    assert "#box-p1-e2{left:" in mark_rules(refused)
    for path in (f"{base}/list", f"/jobs/{split.job_id}", f"/jobs/{split.job_id}/pages/1.png"):
        assert split.browser.get(path).headers["content-security-policy"] == APP_CSP, path


def test_an_element_id_that_is_not_a_plain_name_writes_no_rule(split):
    """Ids stand in the rules, and the result comes from the process that read the upload."""
    hostile = "p1-e5{}body{display:none}</style><script>"
    with session_scope(split.ctx.factory) as session:
        job = session.get(Job, split.job_id)
        assert job is not None and job.result_json is not None
        data = copy.deepcopy(job.result_json)
        for row in (*data["elements"], *data["fixes"]):
            for name in ("id", "element_id"):
                if row.get(name) == "p1-e5":
                    row[name] = hostile
        job.result_json = data
    rules = mark_rules(split.browser.get(f"/jobs/{split.job_id}/review?mode=page&page=1"))
    assert "#box-p1-e2{left:" in rules
    assert "p1-e5" not in rules and "body" not in rules


def test_the_reader_notes_of_a_page_are_shown_for_every_block_with_or_without_a_panel(split):
    """What the page reader told the reviewer (`reader_notes`) and its slip notes on blocks
    (one with a panel, one with none) are listed on the page view, as plain text; the
    student's page does not carry them. What the second look says is wrong in a block stands on
    its card here and in the list view."""

    def note(text: str, kind: str = "slip") -> dict[str, object]:
        return {"at": 0, "text": text, "kind": kind}

    with session_scope(split.ctx.factory) as session:
        job = session.get(Job, split.job_id)
        assert job is not None and job.result_json is not None
        data = dict(job.result_json)
        data["reader_notes"] = {"0": ["could not read the last line <b>x</b>"]}
        for element in data["elements"]:
            if element["id"] == "p1-e0":  # the heading, which has a fix and a panel
                element["notes"] = [note("heading slip")]
            if element["id"] == "p1-e4":  # a paragraph that has no fix
                element["notes"] = [note("paragraph slip"), note("a look", "look")]
            if element["id"] == "p1-e2":
                words = {
                    "version_says": "omega",
                    "page_shows": "<b>nu</b>",
                    "why": "Another letter.",
                }
                element["findings"] = [words]
        job.result_json = data
    html = screen(split, "?page=1&mode=page")
    card = section(html, 'id="page-reader-notes-title"', "</section>")
    about = section(html, 'id="about-page-title"', "</section>")
    assert "could not read the last line &lt;b&gt;x&lt;/b&gt;" in about
    assert "heading slip" in card and "paragraph slip" in card and "a look" not in card
    links = re.findall(r'<a href="[^"]*item=p1-e0[^"]*"', card)
    assert links and "p1-e4" not in card  # a link to the heading's panel, none for the paragraph
    # A question leads to the notes on the page beside it, and to none where there are none.
    to_notes = "mode=page&amp;page=1#about-page-title"
    assert to_notes in screen(split, "?item=p1-e2&page=1")
    assert "#about-page-title" not in screen(split, "?item=p1-e2&page=2")
    for view in (screen(split, "?item=p1-e2"), screen(split, "/list")):
        assert "&lt;b&gt;nu&lt;/b&gt;" in view and "Another letter." in view


def test_keeping_a_figure_without_a_description_needs_the_acknowledgement(split):
    refused = post(split, "p1-e6", action="reject", view="split")
    assert refused.status_code == 422
    assert FIGURE_KEEP_ACK in text_of(refused.text)
    assert 'id="acknowledge-error-p1-e6"' in refused.text
    assert 'href="#acknowledge-p1-e6"' in refused.text  # the error summary reaches the box
    assert stored(split).fix_for("p1-e6").status.value == "needs_review"
    done = post(split, "p1-e6", action="reject", acknowledge="on", view="split")
    assert done.status_code == 303
    assert stored(split).fix_for("p1-e6").status.value == "rejected"


def test_an_optional_note_can_be_checked_and_the_reviewer_stays_on_its_page(split):
    """An accepted note offers the accept ("Looks right"), which records it as checked; a
    note decided is not a decision, so the screen stays among the page's notes instead of
    jumping to the first open decision."""
    assert 'value="accept"' in panel(screen(split, "?item=p1-e5"))
    done = post(split, "p1-e5", action="accept", view="split")
    assert done.status_code == 303
    assert "item=p1-e5" in done.headers["location"]  # the page's only note: it stays
    fix = stored(split).fix_for("p1-e5")
    assert fix.reviewed and fix.status.value == "accepted"


def test_accept_with_a_changed_field_names_the_save_button_on_the_card(split):
    refused = post(split, "p1-e6", action="accept", alt="A different description.", view="split")
    assert refused.status_code == 422
    card = panel(refused.text)
    save = re.search(r'data-role="save"[^>]*>([^<]+)<', card)
    assert save and f"Choose {save.group(1)} to use your change" in text_of(refused.text)


def test_a_repeated_heading_can_be_decided_one_by_one_on_the_review_screen(split):
    body = screen(split, f"?item={GROUP}")
    assert 'id="group-members"' in body
    assert len(re.findall(rf'name="stay" value="{GROUP}"', body)) == 3
    assert "Answer them one by one in the list view" not in body
    first = post(split, "p1-e7", action="reject", stay=GROUP, view="split")
    assert first.status_code == 303
    assert first.headers["location"].endswith(f"?item={GROUP}#group-members")
    assert stored(split).fix_for("p1-e7").status.value == "rejected"
    assert stored(split).fix_for("p2-e0").status.value != "rejected"
    # the group's own card now asks about the two that still wait
    assert "Answer them one by one (2)" in text_of(screen(split, f"?item={GROUP}"))


# --------------------------------------------------------------------------- one cause, one card


@pytest.fixture
def places(split):
    """The document with four text blocks whose order the PDF's text may have wrong: a
    paragraph and two list items on page 1, a paragraph on page 2."""
    output = review_output()
    result = output.result
    blocks = [e for e in result.elements if e.id in {"p1-e0", "p1-e1", "p1-e4", "p2-e1"}]
    blocks[0].kind = blocks[2].kind = Kind.LIST_ITEM
    result.fixes = [f for f in result.fixes if f.element_id not in {b.id for b in blocks}]
    result.fixes += [
        Fix(element_id=b.id, kind=b.kind, status=Status.NEEDS_REVIEW, review="required",
            reason="text.rtl_order", sources=["text"])
        for b in blocks
    ]  # fmt: skip
    triage.join_places(result.fixes, result.elements)
    split.converter.output = output
    split.job_id = job_id_from(upload(split.browser, review_pdf()))
    split.run_worker()
    return split


def statuses(env) -> dict[str, str]:
    result = DocumentResult.model_validate(env.job(env.job_id).result_json)
    return {
        f.element_id: f.status.value for f in result.fixes if f.reason or f.kind is Kind.LIST_ITEM
    }


@pytest.mark.parametrize(("more", "joined"), [("", True), ("A long description.", False)])
def test_figures_with_more_than_their_alt_text_to_check_are_not_one_card(more, joined):
    """The card of several places shows a picture and its alt text: a long description beside
    them would be accepted unseen."""
    result = review_output().result
    fix = next(f for f in result.fixes if f.kind is Kind.FIGURE and f.figure is not None)
    element = next(e for e in result.elements if e.id == fix.element_id)
    figure = fix.figure.model_copy(
        update={"alt": "A cart.", "long_description": more, "facts": [], "data_table": None}
    )
    asked = {"figure": figure, "status": Status.NEEDS_REVIEW, "review": "required"}
    fixes = [fix.model_copy(update={**asked, "element_id": i}) for i in ("f1", "f2")]
    triage.join_places(fixes, [element.model_copy(update={"id": i}) for i in ("f1", "f2")])
    assert bool(fixes[0].group_key) is joined


def test_places_of_a_page_with_one_doubt_are_one_card_that_shows_each_of_them(places):
    """Five blocks of one Arabic page asked the same question five times (d3_arabic_doc)."""
    url = f"/jobs/{places.job_id}/review"
    on_page = ("p1-e0", "p1-e1", "p1-e4")
    # The equation, the figure, the headings, the three places of page 1, the one of page 2.
    assert "Question 1 of 5" in text_of(screen(places))
    # Every place is there to see, on the page and by its words, and opens alone, in both views.
    for page, link in (
        (screen(places, "?item=sg-p1-e0"), "/review?item={}#decision-title"),
        (places.browser.get(f"{url}/list").text, 'href="#item-{}"'),
    ):
        for eid in on_page:
            assert link.format(eid) in page
        assert "Discuss vectors and scalars" in page and "All 3 look right" in page
        assert "/pages/1.png" in page
        card = page[page.index('id="member-p1-e0"') : page.index("All 3 look right")]
        assert "Average speed" not in card
    # One answered alone: the others still wait, on the same card.
    alone = screen(places, "?item=p1-e4")
    assert 'action="/jobs/' + places.job_id + '/review/p1-e4"' in alone
    assert "Back to all 3 places" in alone
    drawn = re.search(r'name="version" value="(\d+)"', alone)
    assert drawn is not None
    response = post(places, "p1-e4", action="accept")
    assert response.headers["location"].endswith("/review?item=sg-p1-e0")
    assert "Both look right" in screen(places, "?item=sg-p1-e0")
    # A page drawn before that answers nothing: the person did not see the places as they are.
    assert post(places, "sg-p1-e0", action="accept", version=drawn[1]).status_code == 409
    assert post(places, "sg-p1-e0", action="reject").status_code == 422
    assert statuses(places)["p1-e1"] == "needs_review"
    # The one answer takes the places still waiting, and nothing of the other page.
    assert post(places, "sg-p1-e0", action="accept").status_code == 303
    assert statuses(places) == {
        "p1-e0": "accepted", "p1-e1": "accepted", "p1-e4": "accepted", "p2-e1": "needs_review"
    }  # fmt: skip
    data = {"csrf_token": token(places.browser, url), "version": ""}
    page = screen(places)
    assert "of 5" in text_of(page)
    version = re.search(r'name="version" value="(\d+)"', page)
    assert version is not None
    undone = places.browser.post(f"/jobs/{places.job_id}/undo", data=data | {"version": version[1]})
    assert undone.headers["location"].endswith("/review?item=sg-p1-e0")
    assert statuses(places)["p1-e0"] == statuses(places)["p1-e1"] == "needs_review"


@pytest.mark.parametrize(
    ("latex", "doubts", "joined"),
    [
        (r"\omega = 1", [(r"\omega", 1, "w")], True),
        (r"\omega^2 + \omega = 1", [(r"\omega", 1, "w"), (r"\omega", 2, "w")], True),
        (r"\omega^2 + \omega = 1", [(r"\omega", 2, "w")], False),  # sure of the first
        (r"\omega + r = 1", [(r"\omega", 1, "w"), ("r", 1, "v")], False),
        ("x = 1", [("1", 1, "7")], False),  # a digit here says nothing about one elsewhere
        ("x + y", [("+", 1, "t")], False),
    ],
)
def test_one_answer_is_asked_only_where_it_answers_every_place(latex, doubts, joined):
    """The answer is about a letter of one hand, wherever it stands in the formulas."""
    result = review_output().result
    pair = [e for e in result.elements if e.id in ("p3-e0", "p3-e1")]
    beside = (rf"{latex} + z", doubts) if "omega" not in latex else (r"\omega = 2", doubts[:1])
    beside = (beside[0], [(symbol, 1, other) for symbol, _, other in beside[1]])
    check = Check(name="page_reader.doubt", passed=False, severity="warning", code="reader_doubt")
    for element, (text, named) in zip(pair, [(latex, doubts), beside], strict=True):
        fix = next(f for f in result.fixes if f.element_id == element.id)
        assert fix.equation is not None
        fix.equation.latex, element.text = text, ""
        fix.status, fix.review, fix.checks = Status.NEEDS_REVIEW, "required", [check]
        element.doubts = [ReaderDoubt(reading=r, alt=other) for r, _, other in named]
        element.alternatives = resolve_doubts(
            text, [Doubt(r, at, [other]) for r, at, other in named], "block"
        )
    triage.join_places(result.fixes, result.elements)
    fixes = [f for f in result.fixes if f.element_id in ("p3-e0", "p3-e1")]
    assert [bool(f.group_key) for f in fixes] == [joined, joined]


def test_formulas_unsure_of_one_symbol_are_one_question_with_both_answers(split):
    """One handwritten page asked "ω or w?" nine times, once for each formula. A formula with
    another doubt stays a question of its own, and Undo takes the one answer back."""
    output = review_output()
    result = output.result
    doubted = {"p3-e0": "w", "p3-e1": "w", "p3-e2": "w", "p3-e3": r"\varpi"}
    check = Check(name="page_reader.doubt", passed=False, severity="warning", code="reader_doubt")
    for element in (e for e in result.elements if e.id in doubted):
        fix = next(f for f in result.fixes if f.element_id == element.id)
        assert fix.equation is not None
        fix.equation.latex = rf"\omega_{element.id[-1]} = 1"
        fix.status, fix.review, fix.checks = Status.NEEDS_REVIEW, "required", [check]
        other, element.text = doubted[element.id], ""  # handwriting: no words in the PDF
        element.doubts = [ReaderDoubt(reading=r"\omega", alt=other)]
        element.alternatives = resolve_doubts(
            fix.equation.latex, [Doubt(r"\omega", 1, [other])], "block"
        )
    triage.join_places(result.fixes, result.elements)
    split.converter.output = output
    split.job_id = job_id_from(upload(split.browser, review_pdf()))
    split.run_worker()

    def readings() -> dict[str, tuple[str, str]]:
        fixes = {f.element_id: f for f in stored(split).fixes}
        return {
            i: (f.equation.latex.split("_")[0], f.status.value)
            for i in doubted
            if (f := fixes[i]).equation is not None
        }

    asked = readings()
    card = text_of(panel(screen(split, "?item=sg-p3-e0")))
    assert "Greek omega" in card and "the letter w" in card and "in all 3" in card
    done = post(split, "sg-p3-e0", action="other_reading")
    assert done.status_code == 303
    assert readings() == {i: ("w", "edited") for i in list(doubted)[:3]} | {
        "p3-e3": (r"\omega", "needs_review")
    }
    version = re.search(r'name="version" value="(\d+)"', screen(split))
    assert version is not None
    data = {
        "csrf_token": token(split.browser, f"/jobs/{split.job_id}/review"), "version": version[1]
    }  # fmt: skip
    split.browser.post(f"/jobs/{split.job_id}/undo", data=data)
    assert readings() == asked
    # A place that refuses the other reading (the PDF's own text has another) is asked alone.
    result = stored(split)
    next(e for e in result.elements if e.id == "p3-e1").text = "a1 = 1"
    outcome = apply_to_waiting(result, "sg-p3-e0", other=True)
    assert [(f.element_id, f.group_key) for f in outcome.left] == [("p3-e1", None)]
    # A group whose doubt is about something else has no other reading to give.
    assert post(split, GROUP, action="other_reading").status_code == 422
