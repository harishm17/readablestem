"""My documents as a to-do list, times in the reader's zone, the deleted-document page,
upload messages that name the file, the budget-spent page and the posting help (UX
review BW5, BW9, MF10, MF11, MF16, MF20, MF21, MF22, MF24)."""

from __future__ import annotations

import re
from pathlib import Path

import pymupdf
import pytest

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
from readablestem.web.db import Job, JobStatus, session_scope
from readablestem.web.pdf_probe import ProbeRejected, inspect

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
    finish(web, filename="mine.pdf", title="Mine")
    bob = web.client()
    login(bob, BOB)
    assert "Mine" not in bob.get("/app").text and "Mine" not in bob.get("/app/documents").text
    assert web.client().get("/app/documents").status_code == 303  # signed out: sign in


# --------------------------------------------------------------------------- deleted


def test_a_document_that_is_not_yours_to_open_gets_neutral_help_that_does_not_say_which_case(web):
    job_id = finish(web)
    bob = web.client()
    login(bob, BOB)
    page = text(bob.get(f"/jobs/{job_id}").text)
    missing = text(bob.get("/jobs/" + "0" * 32).text)
    assert "that this account can open" in page and "Check the address and your account" in page
    assert "ask the sender" in page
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
        damaged = whole[: len(whole) // 2]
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


def test_a_list_view_does_not_overwrite_what_a_decision_stored_meanwhile(web, monkeypatch):
    """The first view after a release makes the stored facts again. A decision saved while it
    does so stores its own, which that view used to replace with those of the result before."""
    job_id = finish(web, decided=True)
    make = states.finished_facts
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.state_facts = {"by": "another release"}

    def decided_meanwhile(result):
        monkeypatch.setattr(states, "finished_facts", make)
        with session_scope(web.ctx.factory) as session:
            job = session.get(Job, job_id)
            assert job is not None
            fixes = [{**f, "status": "edited"} for f in result["fixes"]]
            job.result_json = {**result, "fixes": fixes}
            job.result_version += 1
        return make(result)

    monkeypatch.setattr(states, "finished_facts", decided_meanwhile)
    assert web.browser.get("/app").status_code == 200
    job = web.job(job_id)
    assert job.result_version == 1 and job.state_facts == make(job.result_json)


def test_a_stopped_document_is_listed_with_what_needs_you_and_offers_try_again(web):
    """F-414: a stopped document is not grouped with the ones still working: it is under
    "Needs you" with its reason in its label and "Try again" as its next step."""
    finish(web, filename="decide.pdf")
    stopped = finish(web, filename="stopped.pdf")
    waiting = job_id_from(upload(web.browser, make_pdf(1), filename="waiting.pdf"))
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, stopped)
        assert job is not None
        job.status, job.error_code = JobStatus.FAILED, "timeout"
    html = web.browser.get("/app/documents", headers={"HX-Request": "true"}).text
    needs = html[html.index(f'id="docs-{states.NEEDS}"') : html.index("</table>")]
    assert f'id="doc-{stopped}"' in needs and f'id="doc-{waiting}"' not in needs
    assert states.TABLE["stopped_service"].label in text(needs)
    assert re.search(rf'action="/jobs/{stopped}/retry".*?id="act-{stopped}"', needs, re.S)
