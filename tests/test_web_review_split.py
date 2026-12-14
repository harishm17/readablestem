"""The review screen (routes/split.py): one decision at a time beside the page.

Uses the real-shaped document of fixtures.web.review_doc (a PDF made with PyMuPDF and the
result the pipeline would make of it) and the real validators, assembler and page
renderer. Decisions: 1 the bold omega read plain (equation p1-e2), 2 the figure p1-e6,
3 the "Teacher Support" heading group; one optional note (equation p1-e5).

The page image routes are in test_web_page_images.py; the list view (`/review/list`) in
test_web_review*.py; axe, reflow and keyboard in test_web_review_split_browser.py.
"""

from __future__ import annotations

import re
from html import unescape

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import GROUP, review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from readablestem.core.types import DocumentResult
from readablestem.web.db import Job, ReviewEdit, session_scope
from readablestem.web.review import FIGURE_KEEP_ACK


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
    return section(html, 'id="decision"', 'class="optional-area"')


def boxes(html: str) -> dict[str, str]:
    """element id -> the whole mark link."""
    return {
        m.group(1): m.group(0)
        for m in re.finditer(r'<a id="box-([\w-]+)" class="box[^"]*"[^>]*>.*?</a>', html, re.S)
    }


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
    # Text on the review screen's tinted backgrounds.
    pairs = [
        ("--pmark-required", "--tint-required"),
        ("--ink", "--desk"),
        ("--ink-muted", "--desk"),
        ("--accent", "--desk"),
        ("--mark-optional", "--surface"),
    ]
    for text, background in pairs:
        assert _contrast(colours[text], colours[background]) >= 4.5, (text, background)


# --------------------------------------------------------------------------- older results


def _make_old(env) -> None:
    """Store the result as it was before tiers and page sizes existed."""
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, env.job_id)
        assert job is not None and job.result_json is not None
        data = dict(job.result_json)
        data.pop("page_sizes", None)
        data["fixes"] = [
            {k: v for k, v in fix.items() if k not in {"review", "group_key", "group_size"}}
            for fix in data["fixes"]
        ]
        job.result_json = data


def test_results_stored_before_page_sizes_and_tiers_still_load(split):
    _make_old(split)
    page = screen(split)
    # Without group keys each waiting heading is its own decision again.
    assert "5 decisions to make." in page
    # Page sizes come from the PDF itself, so the marks are still placed.
    assert "The marks could not be placed" not in page
    css = split.browser.get(f"/jobs/{split.job_id}/review/marks.css?page=1").text
    assert "#box-p1-e2{left:" in css


def test_the_marks_of_a_page_are_listed_as_text_in_reading_order(split):
    """WS19.5: under the image, every mark of the page is a text link to the item its frame
    opens, in reading order, with the first words of the item where it has text."""
    html = screen(split, "?page=1&accepted=1")
    frames = boxes(html)
    link = {i: re.search(r'href="([^"]+)"', frame) for i, frame in frames.items()}
    in_order = sorted(frames, key=lambda i: int(i.split("-e")[1]))
    listed = section(html, 'id="mark-list-title"', "</ol>")
    assert re.findall(r'<a href="([^"]+)"', listed) == [link[i].group(1) for i in in_order]
    assert "1 Vectors" in text_of(listed)  # the first words of the heading


def test_the_reader_notes_of_a_page_are_shown_for_every_block_with_or_without_a_panel(split):
    """What the page reader told the reviewer (`reader_notes`) and its slip notes on blocks
    (one with a panel, one with none) are listed on the page view, as plain text; the
    student's page does not carry them."""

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
        job.result_json = data
    html = screen(split, "?page=1&accepted=1")
    card = section(html, 'id="page-reader-notes-title"', "</section>")
    assert "could not read the last line &lt;b&gt;x&lt;/b&gt;" in card
    assert "heading slip" in card and "paragraph slip" in card and "a look" not in card
    links = re.findall(r'<a href="[^"]*item=p1-e0[^"]*"', card)
    assert links and "p1-e4" not in card  # a link to the heading's panel, none for the paragraph
    assert "The reader's notes for page 2" not in screen(split, "?page=2")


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
    assert "Decide them one by one in the list view" not in body
    first = post(split, "p1-e7", action="reject", stay=GROUP, view="split")
    assert first.status_code == 303
    assert first.headers["location"].endswith(f"?item={GROUP}#group-members")
    assert stored(split).fix_for("p1-e7").status.value == "rejected"
    assert stored(split).fix_for("p2-e0").status.value != "rejected"
    # the group's own card now asks about the two that still wait
    assert "Decide them one by one (2)" in text_of(screen(split, f"?item={GROUP}"))
