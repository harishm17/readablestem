"""My documents as a to-do list, times in the reader's zone, the deleted-document page,
upload messages that name the file, the budget-spent page and the posting help (UX
review BW5, BW9, MF10, MF11, MF16, MF20, MF21, MF22, MF24)."""

from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    fake_output,
    job_id_from,
    login,
    make_pdf,
    upload,
)
from readablestem.core import structure_move
from readablestem.core.content_budget import PAGE_CONTENT_BUDGET_BYTES
from readablestem.core.types import Status
from readablestem.pipeline import checked
from readablestem.web import states
from readablestem.web.db import Blob, Course, Job, JobStatus, User, session_scope, utcnow
from readablestem.web.pdf_probe import ProbeRejected, inspect
from readablestem.web.routes import uploads as uploads_routes

LAYOUT = Path(__file__).resolve().parent / "fixtures" / "layout"


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


def text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def finish(env, *, filename: str = "notes.pdf", title: str | None = "Kinematics", decided=False):
    """Upload and convert one document; `decided`: every decision already made."""
    output = fake_output()
    output.result.title = title
    if decided:
        for fix in output.result.fixes:
            if fix.pending:
                fix.status = Status.REJECTED
                fix.reviewed = True
    env.converter.output = output
    job_id = job_id_from(upload(env.browser, make_pdf(1), filename=filename))
    assert env.run_worker() == job_id
    return job_id


# --------------------------------------------------------------------------- the list


def test_the_list_is_the_owners_only(web):
    job_id = finish(web)
    bob = web.client()
    login(bob, BOB)
    # The page, and the list alone as htmx asks for it. (The id is in the row's link; a short
    # name could turn up by chance in a token of Bob's page.)
    for path, headers in (("/app", {}), ("/app/documents", {"HX-Request": "true"})):
        assert job_id in web.browser.get(path, headers=headers).text
        his = bob.get(path, headers=headers)
        assert his.status_code == 200 and job_id not in his.text
    assert web.client().get("/app/documents").status_code == 303  # signed out: sign in


# --------------------------------------------------------------------------- deleted


def test_a_document_that_is_not_yours_to_open_gets_neutral_help_that_does_not_say_which_case(web):
    job_id = finish(web)
    bob = web.client()
    login(bob, BOB)
    page = text(bob.get(f"/jobs/{job_id}").text)
    missing = text(bob.get("/jobs/" + "0" * 32).text)
    # identical for a document that never existed
    assert page == missing or page.replace(job_id, "") == missing


# --------------------------------------------------------------------------- uploads


def truncated_pdf() -> bytes:
    """A PDF cut short, as by a download that did not finish: MuPDF repairs it and finds
    no pages (the reviewers' 15 truncated files were all called "no pages")."""
    real = (LAYOUT / "lecture_notes.pdf").read_bytes()
    return real[: len(real) // 10]


def test_a_damaged_pdf_is_not_called_empty():
    with pytest.raises(ProbeRejected) as refused:
        inspect(truncated_pdf(), max_pages=50)
    assert refused.value.code == "damaged"


@pytest.mark.parametrize("damage", ["cut-off", "stale-offset"])
@pytest.mark.parametrize("tagged", [False, True], ids=["untagged", "tagged"])
def test_a_download_cut_off_mid_file_keeps_the_pages_it_has(tagged, damage):
    """A six-page file cut off in the middle of its fourth page, or one whose table puts an
    object the wrong place when that object is an unterminated dictionary (MuPDF repairs it as
    the file is written), is accepted with its six listed pages, as it was before the move, and
    MuPDF never runs a page of it with its structure tree in the catalog."""
    doc = pymupdf.open()
    for number in range(6):
        doc.new_page().insert_text((72, 100), f"Notes page {number + 1}")
    [fourth] = doc[3].get_contents()
    loose = doc.get_new_xref()
    doc.update_object(loose, "<< /Note 1 /Kind (Aa) >>")
    if tagged:
        root, body = doc.get_new_xref(), doc.get_new_xref()
        doc.update_object(body, f"<< /S /Document /P {root} 0 R /K [] >>")
        doc.update_object(root, f"<< /Type /StructTreeRoot /K {body} 0 R >>")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    whole = doc.tobytes(garbage=0, clean=False)
    if damage == "cut-off":
        # Inside the fourth page's text: the file's length differs from run to run, and MuPDF
        # cannot repair a file cut at some of the places a share of the length gives.
        page = whole.index(b"\n%d 0 obj" % fourth)
        damaged = whole[: whole.index(b"stream", page) + 20]
    else:
        data = bytearray(whole)
        start = data.index(f"\n{loose} 0 obj\n".encode()) + 1
        text = data.index(b"obj\n", start) + 4
        end = data.index(b"\nendobj", text)
        data[text:end] = b"<</Note<</Kind".ljust(end - text)  # a dictionary that never closes
        table = data.index(b"\nxref\n") + 1
        entry = b"%010d 00000 n \n" % start
        assert entry in data[table:]
        data[table:] = data[table:].replace(entry, b"%010d 00000 n \n" % (start + 5), 1)
        damaged = bytes(data)
    assert inspect(damaged, max_pages=50)[0] == 6
    with pymupdf.open(stream=structure_move.for_pages(damaged), filetype="pdf") as moved:
        assert moved.page_count == 6
        assert not structure_move.has_tree(moved)
        assert "Notes page 1" in moved[0].get_text()


def page_of_content(inflated: int) -> bytes:
    """One page with a line of text whose content stream inflates to `inflated` bytes."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "A page with a long content stream.")
    xref = page.get_contents()[0]
    text = doc.xref_stream(xref)
    doc.update_stream(xref, b" " * (inflated - len(text)) + text)  # stored compressed
    return doc.tobytes()


@pytest.mark.parametrize(
    ("inflated", "refused"),
    [(PAGE_CONTENT_BUDGET_BYTES - 4096, False), (PAGE_CONTENT_BUDGET_BYTES + 4096, True)],
    ids=["just-under", "just-over"],
)
def test_a_page_whose_content_inflates_past_the_budget_is_refused(inflated, refused):
    data = page_of_content(inflated)
    assert len(data) < inflated // 100  # small in the file, large once inflated
    if not refused:
        assert inspect(data, max_pages=50)[0] == 1
        return
    with pytest.raises(ProbeRejected) as refusal:
        inspect(data, max_pages=50)
    assert refusal.value.code == "content_too_large"


def test_a_long_glyph_is_counted_where_the_list_of_fonts_is_the_font_itself():
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "A page with a letter of a long drawing.")
    glyph, font = doc.get_new_xref(), doc.get_new_xref()
    doc.update_object(glyph, "<<>>")
    doc.update_stream(glyph, b"600 0 d0 " + b" " * PAGE_CONTENT_BUDGET_BYTES)
    doc.update_object(
        font,
        "<< /Type /Font /Subtype /Type3 /FontMatrix [.001 0 0 .001 0 0] /FontBBox [0 0 500 700]"
        " /FirstChar 97 /LastChar 97 /Widths [600] /Encoding << /Differences [97 /a] >>"
        f" /CharProcs << /a {glyph} 0 R >> /T3 {font} 0 R >>",
    )
    doc.xref_set_key(page.xref, "Resources", f"<< /Font {font} 0 R >>")
    with pytest.raises(ProbeRejected) as refusal:
        inspect(doc.tobytes(), max_pages=50)
    assert refusal.value.code == "content_too_large"


# --------------------------------------------------------------------------- public pages


def test_the_privacy_notice_mentions_usage_events(web):
    flat = text(web.client().get("/privacy").text)
    assert "No cookies or scripts are used for this." in flat
    assert "deleted after 400 days" in flat


# --------------------------------------------------------------------------- list facts


def test_a_partly_converted_document_is_listed_without_counting_it_again(web, monkeypatch):
    """One page kept as a picture gives a document an outcome code. Its result is read for the
    note about that page, but every view of the list used to count every equation again."""
    job_id = finish(web, filename="part.pdf", decided=True)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.result_json = {**(job.result_json or {}), "image_only_pages": [0]}
        job.error_code = "pages_not_converted"

    def counted_again(*_args, **_kwargs):
        raise AssertionError("the list counted a stored result again")

    monkeypatch.setattr(checked, "of_result", counted_again)
    listed = text(web.browser.get("/app").text)
    assert states.TABLE["partly_converted"].label in listed


def test_a_stopped_document_is_listed_with_what_needs_you_and_offers_try_again(web):
    """F-414: a stopped document is listed with its reason in its label and "Try again"
    as its next step, unlike one still waiting."""
    finish(web, filename="decide.pdf")
    stopped = finish(web, filename="stopped.pdf")
    waiting = job_id_from(upload(web.browser, make_pdf(1), filename="waiting.pdf"))
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, stopped)
        assert job is not None
        job.status, job.error_code = JobStatus.FAILED, "timeout"
    html = web.browser.get("/app/documents", headers={"HX-Request": "true"}).text
    row = next(r for r in html.split("<tr ") if f'id="doc-{stopped}"' in r)
    assert states.TABLE["stopped_service"].label in text(row)
    assert re.search(rf'action="/jobs/{stopped}/retry".*?id="act-{stopped}"', row, re.S)
    assert f'action="/jobs/{waiting}/retry"' not in html


def test_every_listed_document_says_when_it_is_deleted_whatever_the_next_upload_keeps(
    web, monkeypatch
):
    """A document's row gives its time, or it is one of the usual kind and the list's own
    sentence stands over it: with either account default for the next upload, with the upload
    form there or not, on My documents, in its poll and on a course's page."""
    kept = {
        "day": timedelta(hours=20),
        "last": timedelta(hours=3),  # the usual kind, in its last hours
        "week": timedelta(days=6),
        "dev": timedelta(days=29),
    }
    jobs = {name: finish(web, filename=f"{name}.pdf", title=name) for name in kept}
    with session_scope(web.ctx.factory) as session:
        owner = session.scalars(select(User).where(User.email == ALICE)).one()
        course = Course(user_id=owner.id, name="Mechanics")
        session.add(course)
        session.flush()
        for name, job_id in jobs.items():
            job = session.get(Job, job_id)
            job.course_id = course.id
            job.retention_mode = "day" if name == "last" else name
        poll = "/app/documents?v=old"
        pages = ("/app", poll, f"{poll}&course={course.id}", f"/courses/{course.id}")

    pages_left = uploads_routes.pages_left
    for listed in (set(kept), {"day"}, {"last"}, {"week"}, {"dev"}, {"week", "dev"}):
        with session_scope(web.ctx.factory) as session:
            for name, job_id in jobs.items():  # past its time, a document is not listed
                left = kept[name] if name in listed else timedelta(days=-1)
                session.get(Job, job_id).retain_until = utcnow() + left
        for week_default in (False, True):
            for form in (True, False):
                with session_scope(web.ctx.factory) as session:
                    owner = session.scalars(select(User).where(User.email == ALICE)).one()
                    owner.keep_week_default = week_default
                monkeypatch.setattr(
                    uploads_routes, "pages_left", pages_left if form else lambda *a, **k: 0
                )
                for page in pages:
                    html = web.browser.get(page, headers={"HX-Request": "true"}).text
                    case = (listed, week_default, form, page)
                    for name in kept:
                        assert (f'id="doc-{jobs[name]}"' in html) == (name in listed), case
                    rows = html.split("<tr")[1:]
                    undated = {
                        name
                        for name in listed
                        for row in rows
                        if f'id="doc-{jobs[name]}"' in row and "doc-until" not in row
                    }
                    assert undated == listed & {"day"}, case
                    said = re.findall(r'<p class="hint list-note">(.*?)</p>', html)
                    assert len(said) == bool(undated), case
                    kept_for = f"{web.ctx.settings.retention_hours} hours"
                    assert all(kept_for in s.replace("&nbsp;", " ") for s in said), case


def test_only_a_document_that_was_a_pdf_is_compared_with_its_pdf(web):
    job_id = finish(web, decided=True)
    link = f'id="cmp-{job_id}"'
    assert link in web.browser.get("/app").text
    with session_scope(web.ctx.factory) as session:
        uploaded = select(Blob).where(Blob.job_id == job_id, Blob.kind == "upload")
        session.scalars(uploaded).one().media_type = "application/x-readablestem-docx"
    assert link not in web.browser.get("/app").text
