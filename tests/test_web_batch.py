"""A zip of documents and the batch page (`FEATURE_BATCH_ZIP`, `routes/batch.py`): the batch zip
through the upload, the limits by tier (10 for the open tier, 30 for invited people), the page
with its live status and its summary line, polling, "Download all", and who may open it."""

from __future__ import annotations

import copy
import re
from datetime import timedelta

import pytest
from sqlalchemy import select

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    csrf_from,
    login,
    make_pdf,
    token,
)
from readablestem.core import sandbox
from readablestem.source import latexml
from readablestem.web import access, states
from readablestem.web.db import (
    Job,
    JobStatus,
    QuotaDay,
    User,
    session_scope,
    utcnow,
)
from source_support import make_zip

ARTICLE = "\\documentclass{article}\n\\begin{document}\nHello $x$.\n\\end{document}\n"


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setattr(latexml, "installed", lambda: True)
    monkeypatch.setattr(sandbox, "available", lambda: True)
    env = WebEnv(
        tmp_path,
        feature_batch_zip=True,
        feature_latex_source=True,
        per_user_daily_page_quota=500,
        max_pages_per_job=5,
    )
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.alice = client
        env.bob = env.client()
        login(env.bob, BOB)
        yield env


def jobs(env) -> list[Job]:
    with session_scope(env.ctx.factory) as session:
        return sorted(session.scalars(select(Job)), key=lambda j: j.filename)


def pages_used(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return sum(row.pages for row in session.scalars(select(QuotaDay)))


def send_zip(client, data: bytes, name: str = "term.zip", **fields):
    return client.post(
        "/jobs",
        data={"csrf_token": token(client), **fields},
        files={"pdf": (name, data, "application/zip")},
    )


def batch_url(response) -> str:
    assert response.status_code == 303, response.status_code
    url = response.headers["location"]
    assert url.startswith("/app/batch/")
    return url


# --------------------------------------------------------------------------- a batch zip


def test_a_zip_of_pdfs_becomes_a_document_each_and_the_batch_page(web):
    first = make_pdf(1)
    data = make_zip(
        {"a.pdf": first, "Unit 2/b.pdf": make_pdf(2), "c.pdf": make_pdf(1), "Old/a.pdf": first}
    )
    response = send_zip(web.alice, data)
    url = batch_url(response)
    assert [j.filename for j in jobs(web)] == ["a.pdf", "b.pdf", "c.pdf"]
    assert pages_used(web) == 4  # each document's own pages; the copy of a.pdf is not counted
    page = web.alice.get(url)
    assert page.status_code == 200
    text = text_of(page.text)
    assert "3 of 4 files uploaded" in text and "3 documents: 3 waiting." in text
    assert "same file as one before it" in text
    for name in ("a.pdf", "b.pdf", "c.pdf"):
        assert name in text


@pytest.mark.parametrize(
    ("bad", "words"),
    [
        ({"bad.pdf": b"not a pdf"}, "bad.pdf is not a PDF"),
    ],
    ids=["not-a-pdf"],
)
def test_a_bad_document_in_a_zip_is_one_refusal_beside_the_others(web, bad, words):
    data = make_zip({"good.pdf": make_pdf(1), **bad})
    url = batch_url(send_zip(web.alice, data))
    text = text_of(web.alice.get(url).text)
    assert "1 of 2 files uploaded" in text and words in text
    assert [j.filename for j in jobs(web)] == ["good.pdf"]
    assert pages_used(web) == 1  # a refusal costs nothing


@pytest.mark.parametrize(
    ("data", "words"),
    [
        (make_zip({"../x.pdf": b"x"}), "path or a link"),
    ],
    ids=["traversal"],
)
def test_a_refused_zip_costs_nothing_and_says_why(web, data, words):
    response = send_zip(web.alice, data)
    text = text_of(
        response.text if response.status_code != 303 else web.alice.get(batch_url(response)).text
    )
    assert words in text and "term.zip" in text
    assert jobs(web) == [] and pages_used(web) == 0


# --------------------------------------------------------------------------- limits by tier


def make_open(env, email: str) -> None:
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == email))
        assert user is not None
        user.access_tier = access.OPEN


def test_an_open_account_gets_ten(web):
    make_open(web, ALICE)
    data = make_zip({f"d{i:02d}.pdf": make_pdf(1) for i in range(12)})
    url = batch_url(send_zip(web.alice, data))
    assert len(jobs(web)) == 10
    text = text_of(web.alice.get(url).text)
    assert "10 of 12 files uploaded" in text and "one upload takes 10 documents at a time" in text
    assert "up to 10 files" in text_of(
        web.alice.get("/app").text
    ).lower() or "10 at a time" in text_of(web.alice.get("/app").text)


# --------------------------------------------------------------------------- the batch page


def run_all(env) -> None:
    while env.run_worker():
        pass


def test_the_poll_is_204_until_something_changes_then_a_fragment_with_the_summary_out_of_band(web):
    url = batch_url(send_zip(web.alice, make_zip({"a.pdf": make_pdf(1), "b.pdf": make_pdf(1)})))
    page = web.alice.get(url).text
    version = re.search(r'hx-get="[^"]*\?v=([0-9a-f]+)"', page)
    assert version
    hx = {"HX-Request": "true"}
    assert web.alice.get(f"{url}?v={version.group(1)}", headers=hx).status_code == 204
    web.run_worker()  # one finishes
    changed = web.alice.get(f"{url}?v={version.group(1)}", headers=hx)
    assert changed.status_code == 200
    assert 'id="batch-summary"' in changed.text and 'hx-swap-oob="innerHTML"' in changed.text
    assert "<html" not in changed.text  # a fragment, not the page
    assert 'role="status"' not in changed.text  # the live region node itself is not replaced


def ready_output():
    """The fake converter's document with nothing left to decide."""
    from fixtures.web.support import fake_output
    from readablestem.core.types import Status

    output = fake_output()
    for fix in output.result.fixes:
        fix.status, fix.review = Status.ACCEPTED, "none"
        fix.reason = None
    return output


def test_download_all_is_offered_when_nothing_is_waiting_and_gives_this_batches_ready_files(web):
    web.converter.output = ready_output()
    url = batch_url(send_zip(web.alice, make_zip({"a.pdf": make_pdf(1), "b.pdf": make_pdf(1)})))
    before = web.alice.get(url).text
    assert 'id="batch-download"' not in before  # no link while anything is waiting
    assert "when every document has finished converting" in text_of(before)
    run_all(web)
    after = web.alice.get(url).text
    assert "2 documents: 2 ready to download." in text_of(after)
    link = re.search(r'id="batch-download" href="([^"]+)"', after)
    assert link and "Download 2 ready documents as one zip" in text_of(after)
    zipped = web.alice.get(link.group(1))
    assert zipped.status_code == 200 and zipped.headers["content-type"] == "application/zip"
    import io
    import zipfile

    ids = {j.filename: j.id[:6] for j in jobs(web)}
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as archive:
        # Each file is named from the uploaded one, with its review record beside it, and
        # contents.txt says which upload each came from.
        names = [f"{stem}-{ids[f'{stem}.pdf']}" for stem in ("a", "b")]
        assert sorted(archive.namelist()) == sorted(
            [*(f"{n}.html" for n in names), *(f"records/{n}.csv" for n in names), "contents.txt"]
        )
        contents = archive.read("contents.txt").decode()
        assert f"a-{ids['a.pdf']}.html" in contents and "a.pdf" in contents
        assert archive.read(f"records/a-{ids['a.pdf']}.csv").decode().count("section") == 1


# --------------------------------------------------------------------------- who may open it


def test_only_the_owner_opens_the_batch_page_and_its_download(web):
    url = batch_url(send_zip(web.alice, make_zip({"secret-name.pdf": make_pdf(1)})))
    assert "secret-name.pdf" in web.alice.get(url).text
    missing = web.bob.get("/app/batch/" + "0" * 32)
    for path in (url, url + "/download", url + "?v=x"):
        stranger = web.bob.get(path)
        assert stranger.status_code == missing.status_code == 404
        assert "secret-name.pdf" not in stranger.text
    assert web.client().get(url).status_code in {303, 401, 403}  # signed out
    assert web.alice.get("/app/batch/not-an-id").status_code == 404


# --------------------------------------------------------------------------- one state table


def _decide_all(result: dict) -> dict:
    result = copy.deepcopy(result)
    for fix in result["fixes"]:
        fix["status"], fix["review"], fix["reason"] = "accepted", "none", None
    return result


def _set_state(job: Job, key: str) -> None:
    """Stored facts that make `key` (`web.states`), on a converted job with 3 decisions open."""
    now = utcnow()
    if key in {"waiting", "restarting"}:
        job.status, job.attempts, job.attempts_at_retry = JobStatus.QUEUED, 0, 0
        job.attempts = 1 if key == "restarting" else 0  # put back after a lost attempt
    elif key in {"converting", "stopping"}:
        job.status, job.lease_until, job.pages_done = JobStatus.RUNNING, now + timedelta(hours=1), 0
        job.cancel_requested_at = now if key == "stopping" else None
    elif key == "canceled":
        job.status, job.error_code = JobStatus.FAILED, "canceled"
    elif key.startswith("stopped_"):
        job.status = JobStatus.FAILED
        job.error_code = {
            "stopped_service": "timeout",
            "stopped_no_tries": "timeout",
            "stopped_file": "encrypted",
            "stopped_limit": "budget_job_usd",
            "stopped_unknown": "a_code_this_version_does_not_know",
        }[key]
        job.retries = 3 if key == "stopped_no_tries" else 0
    elif key in {
        "partly_converted",
        "ready",
        "ready_remains",
        "sample",
        "confirm_language",
        "file_cut_off",
    }:
        job.result_json = _decide_all(job.result_json or {})
        if key in {"confirm_language", "file_cut_off"}:  # a question nobody has answered yet
            asks = {"code": "lang_assumed", "review": "required"}
            if key == "file_cut_off":  # the file's last page is empty after a repair
                asks = {"code": "file_cut_off", "page": 1, "count": 1, "review": "required"}
            job.result_json = {
                **job.result_json,
                "notices": [*job.result_json.get("notices", []), asks],
            }
        if key == "ready":  # and every part converted: nothing a picture, no check failing
            result = dict(job.result_json)
            result["elements"] = [e for e in result["elements"] if e["kind"] == "heading"]
            result["fixes"], result["html_checks"] = [], []
            job.result_json = (
                result  # stored as the app stores one: assigned, never changed in place
            )
        job.error_code = "pages_not_converted" if key == "partly_converted" else None
        job.is_sample = key == "sample"
    elif key == "deleted":
        job.retain_until = now - timedelta(minutes=1)


# Every key of the table that stored facts make on this branch; `waiting_reset` needs the
# day's budget spent and is checked after the others.
# `being_checked` is what a reader is told of "needs_decisions": the owner's surfaces never
# print it, and the reader page has its own test (tests/test_job_shares.py).


def test_the_owner_of_a_file_that_looks_cut_off_continues_and_is_asked_once(web):
    """WS14.5: the answer "continue with the pages before the empty ones" stops the notice
    holding the document back, and there is nothing to answer a second time."""
    send_zip(web.alice, make_zip({"cut.pdf": make_pdf(1)}))
    run_all(web)
    with session_scope(web.ctx.factory) as session:
        job = session.scalars(select(Job)).one()
        _set_state(job, "file_cut_off")
        page = f"/jobs/{job.id}"
    asked = states.TABLE["file_cut_off"].label

    def title() -> str:
        return text_of(re.search(r"<title>(.*?)</title>", web.alice.get(page).text, re.S)[1])

    assert title().startswith(asked + ":")
    answer = {"csrf_token": csrf_from(web.alice.get(page).text)}
    sent = web.alice.post(page + "/cut-off", data=answer)
    assert (sent.status_code, sent.headers["location"]) == (303, page)
    assert title().startswith(states.TABLE["ready_remains"].label + ":")
    assert web.alice.post(page + "/cut-off", data=answer).status_code == 409


def test_documents_waiting_are_capped_by_tier_too(web):
    make_open(web, ALICE)
    for n in range(10):
        response = web.alice.post(
            "/jobs",
            data={"csrf_token": token(web.alice)},
            files={"pdf": (f"w{n}.pdf", make_pdf(1), "application/pdf")},
        )
        assert response.status_code == 303
    late = web.alice.post(
        "/jobs",
        data={"csrf_token": token(web.alice)},
        files={"pdf": ("late.pdf", make_pdf(1), "application/pdf")},
    )
    assert late.status_code == 429 and "You already have 10 documents waiting" in text_of(late.text)
