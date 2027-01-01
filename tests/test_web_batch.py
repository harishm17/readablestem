"""The batch page (`routes/batch.py`), the answer to an upload of several files: the limits by
tier (10 for the open tier, 30 for invited people), the page with its live status and its
summary line, polling, "Download all", and who may open it."""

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
from readablestem.web import access, states
from readablestem.web.db import (
    Job,
    JobStatus,
    QuotaDay,
    User,
    session_scope,
    utcnow,
)


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


@pytest.fixture
def web(tmp_path):
    env = WebEnv(
        tmp_path,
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


def send(client, files: dict[str, bytes]):
    return client.post(
        "/jobs",
        data={"csrf_token": token(client)},
        files=[("pdf", (name, data, "application/pdf")) for name, data in files.items()],
    )


def batch_url(response) -> str:
    assert response.status_code == 303, response.status_code
    url = response.headers["location"]
    assert url.startswith("/app/batch/")
    return url


def test_a_file_sent_twice_in_one_upload_is_converted_and_counted_once(web):
    first = make_pdf(1)
    files = {"a.pdf": first, "b.pdf": make_pdf(2), "c.pdf": make_pdf(1), "a copy.pdf": first}
    url = batch_url(send(web.alice, files))
    assert [j.filename for j in jobs(web)] == ["a.pdf", "b.pdf", "c.pdf"]
    assert pages_used(web) == 4  # each document's own pages; the copy is not counted
    page = web.alice.get(url)
    assert page.status_code == 200
    text = text_of(page.text)
    assert "3 of 4 files uploaded" in text and "3 documents: 3 waiting." in text
    assert "same file as one before it" in text
    for name in files:
        assert name in text


# --------------------------------------------------------------------------- limits by tier


def make_open(env, email: str) -> None:
    with session_scope(env.ctx.factory) as session:
        user = session.scalar(select(User).where(User.email == email))
        assert user is not None
        user.access_tier = access.OPEN


def test_an_open_account_gets_the_open_tiers_number(web, monkeypatch):
    monkeypatch.setattr(access, "OPEN_FILES_PER_UPLOAD", 2)
    make_open(web, ALICE)
    refused = send(web.alice, {f"d{i}.pdf": make_pdf(1) for i in range(3)})
    assert refused.status_code == 400 and "more than 2 files" in text_of(refused.text)
    assert jobs(web) == []
    app = text_of(web.alice.get("/app").text).lower()
    assert "2 files at a time" in app


# --------------------------------------------------------------------------- the batch page


def run_all(env) -> None:
    while env.run_worker():
        pass


def test_the_poll_is_204_until_something_changes_then_a_fragment_with_the_summary_out_of_band(web):
    url = batch_url(send(web.alice, {"a.pdf": make_pdf(1), "b.pdf": make_pdf(1)}))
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


def test_the_stopped_document_is_named_first_with_its_page(web):
    """Its row can be the thirtieth: the next step names it, as text, and links to it."""
    files = {f"{name}.pdf": make_pdf(1) for name in ("a", "b <i>", "c")}
    url = batch_url(send(web.alice, files))
    ids = [job.id for job in jobs(web)]

    def set_state(job_id: str, key: str) -> str:
        with session_scope(web.ctx.factory) as session:
            _set_state(session.get(Job, job_id), key)
        found = re.search(r'<p id="batch-stopped">.*?</p>', web.alice.get(url).text)
        return found.group(0) if found else ""

    named = set_state(ids[1], "stopped_file")  # the others still wait
    assert "b &lt;i&gt; stopped." in named and f'href="/jobs/{ids[1]}"' in named
    several = set_state(ids[2], "stopped_file")
    assert "2 documents stopped. The first is b" in text_of(several)
    assert f'href="/jobs/{ids[1]}"' in several
    assert f'href="/jobs/{ids[2]}"' in set_state(ids[1], "waiting")  # tried again
    assert set_state(ids[2], "deleted") == ""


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
    url = batch_url(send(web.alice, {"a.pdf": make_pdf(1), "b.pdf": make_pdf(1)}))
    before = web.alice.get(url).text
    assert 'id="batch-download"' not in before  # no link while anything is waiting
    assert "when every document has finished converting" in text_of(before)
    run_all(web)
    after = web.alice.get(url).text
    assert "2 documents: 2 ready to download." in text_of(after)
    link = re.search(r'id="batch-download" href="([^"]+)"', after)
    assert link and "Download 2 documents" in text_of(after)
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


def test_a_zip_holds_every_ready_document_in_every_file_type(web, monkeypatch):
    """A person may keep 40 documents. Word stopped after the 10th and the others after the 25th,
    also in "Download everything", which the page that deletes the account offers."""
    import io
    import zipfile
    from types import SimpleNamespace

    from readablestem.pipeline import export_docx

    word = SimpleNamespace(data=b"word", not_word=[])
    monkeypatch.setattr(export_docx, "export_docx", lambda html, *, title: word)
    web.converter.output = ready_output()
    url = batch_url(send(web.alice, {f"n{n}.pdf": make_pdf(1, f"n{n}") for n in range(26)}))
    run_all(web)
    assert "Download 26 documents" in text_of(web.alice.get(url).text)
    for address, endings in (
        (f"{url}/download", (".html", ".csv")),
        ("/account/export", (".html", ".docx", ".epub", ".csv")),
    ):
        with zipfile.ZipFile(io.BytesIO(web.alice.get(address).content)) as archive:
            assert archive.testzip() is None
            held = [sum(n.endswith(ending) for n in archive.namelist()) for ending in endings]
            assert held == [26] * len(endings)
            assert "Not included" not in archive.read("contents.txt").decode()


def test_a_zip_says_what_was_deleted_while_it_was_made(web, monkeypatch):
    """A document deleted meanwhile is counted in the zip. With the account deleted the download
    breaks off: it ended as a whole zip of the first documents, which nobody could know."""
    import io
    import zipfile
    from types import SimpleNamespace

    from readablestem.pipeline import export_docx

    meanwhile, calls = {}, []

    def word(html, *, title):
        calls.append(title)
        if len(calls) in meanwhile:
            meanwhile[len(calls)]()
        return SimpleNamespace(data=b"word", not_word=[])

    monkeypatch.setattr(export_docx, "export_docx", word)
    web.converter.output = ready_output()
    send(web.alice, {f"n{n}.pdf": make_pdf(1, f"n{n}") for n in range(3)})
    run_all(web)
    other = web.client()  # another tab
    login(other, ALICE)

    def delete(url):
        answer = other.post(url, data={"csrf_token": token(other, "/account"), "confirm": "yes"})
        assert answer.status_code == 303

    with session_scope(web.ctx.factory) as session:
        last = session.scalars(select(Job.id).order_by(Job.created_at, Job.id)).first()
    meanwhile[1] = lambda: delete(f"/jobs/{last}/delete")
    with zipfile.ZipFile(io.BytesIO(web.alice.get("/account/export").content)) as archive:
        assert sum(name.endswith(".html") for name in archive.namelist()) == 2
        assert "Not included: 1 document deleted" in archive.read("contents.txt").decode()

    calls.clear()
    send(web.alice, {f"m{n}.pdf": make_pdf(1, f"m{n}") for n in range(2)})  # no Word files yet
    run_all(web)
    meanwhile.clear()
    meanwhile[2] = lambda: delete("/account/delete")
    begun = web.alice.get("/account/export")
    assert begun.status_code == 200
    assert not zipfile.is_zipfile(io.BytesIO(begun.content))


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
            "stopped_file": "content_too_large",
            "stopped_limit": "budget_job_usd",
            "stopped_unknown": "a_code_this_version_does_not_know",
        }[key]
        job.retries = 3 if key == "stopped_no_tries" else 0
    elif key in {
        "partly_converted",
        "ready",
        "ready_remains",
        "sample",
        "look_first",
    }:
        job.result_json = _decide_all(job.result_json or {})
        if key == "look_first":  # the file's last page is empty after a repair, and nobody answered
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
        job.opened_at = now
    elif key == "deleted":
        job.retain_until = now - timedelta(minutes=1)


# Every key of the table that stored facts make on this branch; `waiting_reset` needs the
# day's budget spent and is checked after the others.
# `being_checked` is what a reader is told of "needs_decisions": the owner's surfaces never
# print it, and the reader page has its own test (tests/test_job_shares.py).


def test_the_owner_of_a_file_that_looks_cut_off_continues_and_is_asked_once(web):
    """WS14.5: the answer "continue with the pages before the empty ones" stops the notice
    holding the document back, and there is nothing to answer a second time."""
    send(web.alice, {"cut.pdf": make_pdf(1)})
    run_all(web)
    with session_scope(web.ctx.factory) as session:
        job = session.scalars(select(Job)).one()
        _set_state(job, "look_first")
        page = f"/jobs/{job.id}"
    asked = states.TABLE["look_first"].label.format(things="1 thing")

    def title() -> str:
        return text_of(re.search(r"<title>(.*?)</title>", web.alice.get(page).text, re.S)[1])

    assert title().startswith(asked + ":")
    answer = {"csrf_token": csrf_from(web.alice.get(page).text)}
    sent = web.alice.post(page + "/cut-off", data=answer)
    assert (sent.status_code, sent.headers["location"]) == (303, page)
    assert title().startswith(states.TABLE["ready_remains"].label + ":")
    assert web.alice.post(page + "/cut-off", data=answer).status_code == 409


def test_documents_waiting_are_capped_by_tier_too(web, monkeypatch):
    monkeypatch.setattr(access, "OPEN_FILES_PER_UPLOAD", 2)
    make_open(web, ALICE)
    for n in range(2):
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
    assert late.status_code == 429 and "You already have 2 documents waiting" in text_of(late.text)
