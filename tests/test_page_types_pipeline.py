"""Hidden text and kept pages through layout, the pipeline, the student file and the app.

The real layout and pipeline with the offline model client, on the synthetic fixtures of
tests/fixtures/handwriting (no real handwriting, scan or OCR output). What must hold:
hidden text never becomes content; a handwritten or scanned page is kept as its page
image, marked "Not converted", with one required decision per reason for the whole
document; a typed page keeps its typed text; a PDF of only such pages is refused at
upload before any quota is spent; nothing is ever said to be converted later.
"""

from __future__ import annotations

import copy
import re
from html import unescape
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.support import ALICE, WebEnv, job_id_from, login, upload
from readablestem.config import Settings
from readablestem.core.types import Kind, Status
from readablestem.models import OFFLINE_DEFAULTS
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import layout
from readablestem.pipeline.run import convert_pdf
from readablestem.web import states
from readablestem.web.db import Job, User, session_scope
from readablestem.web.worker import Worker, result_outcome

HANDWRITING = Path(__file__).parent / "fixtures" / "handwriting"
TEXT_KINDS = (Kind.PARAGRAPH, Kind.HEADING, Kind.LIST_ITEM, Kind.EQUATION, Kind.TABLE)
# Words of the fixtures' hidden layers and covered lines: none may reach the output.
HIDDEN = ("Hidden phrase", "render mode three", "zero opacity", "Answer key")


def data(name: str) -> bytes:
    return (HANDWRITING / name).read_bytes()


def convert(name: str):
    client = FakeVisionClient(defaults=copy.deepcopy(OFFLINE_DEFAULTS))
    return convert_pdf(data(name), settings=Settings(_env_file=None), client=client)  # type: ignore[call-arg]


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


# --------------------------------------------------------------------------- layout


def test_layout_reads_no_hidden_text_and_keeps_the_clip_mode_title():
    doc = layout.analyze(data("typed_hidden.pdf"))
    text = " ".join(e.text or "" for e in doc.elements)
    assert not any(phrase in text for phrase in HIDDEN)
    assert "Momentum and energy" in text  # render mode 7 over bands: visible, kept
    assert "Displacement is the change in position" in text
    assert [(n.code, n.page, n.count, n.review) for n in doc.notices] == [
        ("hidden_text_ignored", 0, 112, "optional")
    ]
    assert doc.kept_pages == {}


def test_text_in_the_colour_of_its_background_or_too_small_to_see_is_left_out_and_counted():
    # Painted, in a normal render mode, and still not seen: white on the white page, a
    # near-white grey, one point high, navy on a navy box, black on a black box. Light grey
    # text and white text on a dark box are read, so they stay.
    lines = [
        ("Visible black line about circuits", (0, 0, 0), 12, None),
        ("Hidden white on the page", (1, 1, 1), 12, None),
        ("Visible grey seventy five percent", (0.75, 0.75, 0.75), 12, None),
        ("Hidden near white grey", (0.98, 0.98, 0.98), 12, None),
        ("Hidden one point text", (0, 0, 0), 1, None),
        ("Hidden navy on navy", (0, 0, 0.5), 12, (0, 0, 0.5)),
        ("Hidden black on black", (0, 0, 0), 12, (0, 0, 0)),
        ("Visible white on navy", (1, 1, 1), 12, (0, 0, 0.5)),
        ("Visible black line about voltage", (0, 0, 0), 12, None),
    ]
    doc = pymupdf.open()
    page = doc.new_page()
    for i, (text, colour, size, box) in enumerate(lines):
        y = 80 + 30 * i
        if box:
            page.draw_rect(pymupdf.Rect(60, y - 14, 540, y + 5), color=None, fill=box)
        page.insert_text((72, y), text, fontsize=size, color=colour)

    out = layout.analyze(doc.tobytes())
    assert [e.text for e in out.elements] == [t for t, *_ in lines if t.startswith("Visible")]
    hidden = sum(len(t.replace(" ", "")) for t, *_ in lines if t.startswith("Hidden"))
    assert [(n.code, n.page, n.count, n.review) for n in out.notices] == [
        ("hidden_text_ignored", 0, hidden, "optional")
    ]

    # A paragraph or more of it is one to check: the page may say its words only there.
    page = doc.new_page()
    page.insert_text((72, 100), "Visible black line about circuits", fontsize=12)
    page.insert_text((72, 140), "word " * 100, fontsize=1)
    out = layout.analyze(doc.tobytes())
    assert [(n.code, n.page, n.count, n.review) for n in out.notices] == [
        ("hidden_text_ignored", 0, hidden, "optional"),
        ("hidden_text_check", 1, 400, "required"),
    ]


def test_handwriting_on_a_typed_page_is_cut_out_and_the_text_stays():
    doc = layout.analyze(data("typed_with_ink.pdf"))
    ink = [e for e in doc.elements if "handwriting" in e.reasons]
    assert len(ink) == 1 and ink[0].kind is Kind.FIGURE and ink[0].text is None
    paragraphs = [e for e in doc.elements if e.kind is Kind.PARAGRAPH]
    assert len(paragraphs) == 3
    assert all(p.bbox[3] <= ink[0].bbox[1] + 1 for p in paragraphs)  # the ink is below
    assert doc.kept_pages == {}


def test_drawings_that_fill_the_page_are_figures():
    doc = layout.analyze(data("big_drawings.pdf"))
    assert doc.kept_pages == {}
    figures = [e for e in doc.elements if e.kind is Kind.FIGURE]
    assert [f.page for f in figures] == [0, 1, 2]
    # Page 1: a plot inside a drawn page border; the border is not part of it.
    border, plot = (24, 24, 588, 768), figures[0].bbox
    assert plot[2] - plot[0] < 0.5 * (border[2] - border[0])
    assert figures[0].caption == "Figure 1: height of the ball against time."
    assert "Problem 3." in " ".join(e.text or "" for e in doc.elements if e.page == 0)
    # Pages 2 and 3: a full-page plot with its caption, a slide's chart under its title.
    assert figures[1].caption == "Figure 2: displacement against time (s)."
    assert [e.kind for e in doc.elements if e.page == 2] == [Kind.HEADING, Kind.FIGURE]


def test_a_picture_of_a_page_keeps_its_typed_text_and_its_image():
    # A scan cropped to its picture with a typed header, and a title slide on a photo:
    # pictures of the whole page with a little visible text and nothing hidden.
    doc = layout.analyze(data("cropped_scan.pdf"))
    assert doc.kept_pages == {0: "unread_page"}
    assert [e.text for e in doc.elements] == ["PHYS 101 Week 3 reading"]
    result = convert("title_slide.pdf").result
    assert [e.kind for e in result.elements] == [Kind.HEADING, Kind.FIGURE]
    assert "Lecture 3: Kinematics" in text_of(result.html)
    assert 'alt="Page 1: not converted to text."' in result.html
    assert "scanned" not in text_of(result.html)
    assert result.stats.required_decisions == 1


# --------------------------------------------------------------------------- pipeline


def test_an_ios_style_page_never_yields_text_and_always_yields_a_decision():
    result = convert("ios_notes.pdf").result
    assert not [e for e in result.elements if e.kind in TEXT_KINDS]
    (fix,) = result.fixes
    assert fix.kind is Kind.FIGURE and fix.status is Status.FAILED
    assert fix.reason == "handwritten_page" and fix.review == "required"
    assert fix.group_key == "pg-p1-e0" and fix.group_size == 1
    assert result.stats.required_decisions == 1 and result.stats.model_calls == 0
    assert [t.kind for t in result.page_types] == ["handwritten_ocr"]
    assert result.image_only_pages == [0]
    page_notices = [n for n in result.notices if not n.code.startswith("lang_")]
    assert [(n.code, n.page, n.count, n.review) for n in page_notices] == [
        ("ocr_text_layer_ignored", 0, 120, "none"),
        ("handwritten_page", 0, 1, "required"),
    ]
    html = result.html
    assert 'data-reason="handwritten_page"' in html
    assert 'alt="Page 1: handwritten notes, not converted to text."' in html
    assert "Page 1 is shown only as a picture of the page and was not converted." in html
    # Nothing of the hidden layer is in the file: its only text is the tool's own words.
    with pymupdf.open(HANDWRITING / "ios_notes.pdf") as doc:
        layer = [w[4] for w in doc[0].get_text("words") if len(w[4]) >= 4]
    assert len(layer) > 10 and not any(f" {word} " in f" {text_of(html)} " for word in layer)
    assert result_outcome(result) == ("failed", "handwritten")


def test_hidden_text_never_reaches_the_student_file():
    html = convert("typed_hidden.pdf").result.html
    assert not any(phrase in html for phrase in HIDDEN)
    assert "Momentum and energy" in html


SECRET_WORDS = ("Student 2291", "Jane Roe", "accommodation")


def test_fake_redactions_drawn_with_annotation_tools_never_reach_the_student_file():
    result = convert("annot_redactions.pdf").result
    text = text_of(result.html)
    # Five pages each with the line; only the yellow highlight's (page 5) shows.
    assert all(text.count(word) == 1 for word in SECRET_WORDS)
    assert text.count("state the units of every quantity") == 5
    doc = layout.analyze(data("annot_redactions.pdf"))
    shown = {e.page for e in doc.elements if "Jane Roe" in (e.text or "")}
    assert shown == {4}
    hidden = [(n.code, n.page) for n in doc.notices]
    assert hidden == [("hidden_text_ignored", page) for page in range(4)]


def test_text_under_a_clip_a_shading_or_a_thick_stroke_never_reaches_the_student_file():
    text = text_of(convert("painted_over.pdf").result.html)
    assert not any(word in text for word in SECRET_WORDS)
    assert text.count("A ball is thrown upward") == 3


# --------------------------------------------------------------------------- the app


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path, max_pages_per_job=30)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def pages_used(env) -> int:
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == ALICE))
        return sum(j.page_count for j in session.scalars(select(Job).where(Job.user_id == user.id)))


@pytest.mark.parametrize(
    ("name", "says"),
    [
        ("ios_notes.pdf", "is handwritten, so this tool cannot convert it. Its hidden text"),
        ("note_titled_layer.pdf", "is handwritten, so this tool cannot convert it."),
        ("ios_single_curves.pdf", "is handwritten, so this tool cannot convert it. Its hidden"),
        ("ink_titled_pages.pdf", "cannot convert it. It has no text this tool can use"),
        ("ink_no_layer.pdf", "cannot convert it. It has no text this tool can use"),
        ("scan_ocr.pdf", "running OCR again will not help"),
        ("scan_text_under_image.pdf", "is scanned, so this tool cannot convert it"),
    ],
)  # fmt: skip
def test_a_pdf_of_only_handwritten_or_scanned_pages_is_refused_before_any_quota(env, name, says):
    response = upload(env.browser, data(name), filename=name)
    assert response.status_code == 422
    text = text_of(response.text)
    assert says in text
    assert "no pages were taken from your daily allowance" in text
    assert "yet" not in text.split("cannot convert it")[1][:5]  # no promise of later
    # The error summary links one sentence to the field, which says the rest once.
    found = re.search(r'<div class="error-summary".*?</ul>', response.text, re.S)
    assert found and "so this tool cannot convert it." in text_of(found.group(0))
    assert "daily allowance" not in found.group(0)
    assert text.count("no pages were taken from your daily allowance") == 1
    with session_scope(env.ctx.factory) as session:
        assert session.scalar(select(Job.id)) is None
    assert pages_used(env) == 0


def _worker(env) -> Worker:
    def client(settings, budget):
        return FakeVisionClient(defaults=copy.deepcopy(OFFLINE_DEFAULTS), budget=budget)

    return Worker(env.settings, env.ctx.factory, converter=convert_pdf, client_factory=client)


def test_a_course_pdf_with_kept_pages_is_reported_and_decided_once_per_reason(env):
    job_id = job_id_from(upload(env.browser, data("mixed_course.pdf"), filename="course.pdf"))
    assert _worker(env).run_once() == job_id
    job = env.job(job_id)
    assert (job.status, job.error_code) == ("done", "pages_not_converted")

    page = text_of(env.browser.get(f"/jobs/{job_id}").text)
    # Decisions are open, so that is the state; the kept pages are its gap note.
    assert states.TABLE["needs_decisions"].label in page
    assert "Pages 2 and 3 are handwritten, so they were not converted." in page
    assert "Page 4 is a scanned image, so it was not converted." in page
    assert "Hidden text that a tablet or a text recognition (OCR) program guessed" in page
    assert "(413 characters) was not used" in page and "(413 times)" not in page
    assert "OCR on" not in page and "run text recognition" not in page

    split = text_of(env.browser.get(f"/jobs/{job_id}/review").text)
    assert "Decision 1 of 2" in split
    assert "Pages 2 and 3 are handwritten." in split
    assert "Keep as image" in split
    assert "type them up (for example in LaTeX or Word)" in split
    assert "Hidden text in the PDF" in split and "52 characters" in split

    listing = text_of(env.browser.get(f"/jobs/{job_id}/review/list").text)
    assert (
        "Handwritten pages, not converted" in listing and "Scanned page, not converted" in listing
    )
    assert "Needs your decision (2)" in listing


def test_one_click_keeps_every_page_of_the_group(env):
    job_id = job_id_from(upload(env.browser, data("mixed_course.pdf"), filename="course.pdf"))
    _worker(env).run_once()
    page = env.browser.get(f"/jobs/{job_id}/review")
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    version = re.search(r'name="version" value="(\d+)"', page.text)
    assert token and version
    response = env.browser.post(
        f"/jobs/{job_id}/review/pg-p2-e0",
        data={"csrf_token": token.group(1), "action": "reject", "view": "split",
              "version": version.group(1)},
        follow_redirects=False,
    )  # fmt: skip
    assert response.status_code == 303
    result = env.job(job_id).result_json
    assert result is not None
    statuses = {f["element_id"]: (f["status"], f["reviewed"]) for f in result["fixes"]}
    assert statuses["p2-e0"] == statuses["p3-e0"] == ("rejected", True)
    assert statuses["p4-e0"] == ("failed", False)  # the scan is its own decision
    after = text_of(env.browser.get(response.headers["location"]).text)
    assert "Handwritten pages, not converted: Kept 2 as images" in after
    assert "1 decision left" in after
    html = env.job(job_id).html or ""
    assert html.count('data-reason="handwritten_page"') == 2  # still kept, marked
