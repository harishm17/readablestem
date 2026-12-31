"""T3-4: several files in one upload (one job each), the course page listing its documents,
and "download all" (a zip of what is ready).

The launch audit's controls still hold per file: the page quota, the cap on documents waiting
and kept, the rate limits (each file after the first counts as an upload), the owner check,
the token on every POST.
"""

from __future__ import annotations

import io
import re
import threading
import time
import zipfile
from html import unescape

import pytest
from sqlalchemy import func, select

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    csrf_from,
    fake_output,
    login,
    make_pdf,
    token,
)
from readablestem.pipeline.page_type import ImagePageCount
from readablestem.web import access
from readablestem.web.db import Event, Job, QuotaDay, session_scope
from readablestem.web.uploads import CheckKilled, UploadGate, UploadRejected


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


@pytest.fixture
def web(tmp_path):
    env = WebEnv(
        tmp_path,
        max_upload_mb=1,
        max_large_upload_mb=4,
        max_pages_per_job=30,
        per_user_daily_page_quota=40,
    )
    env.ctx.uploads = UploadGate(limit=3)  # as on a machine with few processors
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.alice = client
        env.bob = env.client()
        login(env.bob, BOB)
        yield env
        env.bob.close()


def send(client, files: list[tuple[str, bytes]], **fields):
    return client.post(
        "/jobs",
        data={"csrf_token": token(client)} | fields,
        files=[("pdf", (name, data, "application/pdf")) for name, data in files],
    )


def answer(client, response):
    """The page the redirect after an upload of several files leads to."""
    assert response.status_code == 303, response.status_code
    assert response.headers["location"].startswith("/app/batch/")
    page = client.get(response.headers["location"])
    assert page.status_code == 200
    return page


def jobs_of(env) -> list[Job]:
    with session_scope(env.ctx.factory) as session:
        rows = list(session.scalars(select(Job).order_by(Job.created_at, Job.id)))
        session.expunge_all()
        return rows


def pages_used(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.coalesce(func.sum(QuotaDay.pages), 0))) or 0)


# --------------------------------------------------------------------------- several files


def test_several_files_make_one_job_each(web):
    response = send(
        web.alice,
        [("week1.pdf", make_pdf(1)), ("week2.pdf", make_pdf(2)), ("week3.pdf", make_pdf(3))],
    )
    results = answer(web.alice, response)  # a redirect to the results page
    assert [j.filename for j in jobs_of(web)] == ["week1.pdf", "week2.pdf", "week3.pdf"]
    assert pages_used(web) == 6
    page = text_of(results.text)
    assert "3 of 3 files uploaded" in page
    for job in jobs_of(web):
        assert f'href="/jobs/{job.id}"' in results.text
    assert "Not uploaded" not in page


def test_a_file_that_cannot_be_used_does_not_stop_the_others(web):
    response = send(
        web.alice,
        [("good1.pdf", make_pdf(1)), ("notes.docx", b"PK not a pdf"), ("good2.pdf", make_pdf(1))],
    )
    assert [j.filename for j in jobs_of(web)] == ["good1.pdf", "good2.pdf"]
    page = text_of(answer(web.alice, response).text)
    assert "2 of 3 files uploaded" in page
    assert "notes.docx is not a PDF" in page and "Not uploaded" in page
    assert pages_used(web) == 2  # the refused file used none


def no_check_thread(thread, _start=threading.Thread.start):
    if thread.name.startswith("check-ahead"):
        raise RuntimeError("can't start new thread")
    _start(thread)


def test_the_files_are_checked_side_by_side_only_in_the_free_places_for_uploads(web, monkeypatch):
    """One file is checked beside the one whose turn it is while nobody else uploads, and none
    while others do; with an upload that comes meanwhile it is three at once. A
    file that was too slow beside others, or whose check the kernel killed for want of memory, is
    checked again alone: it says no more of a file than it did when they were checked one after
    another. Without a thread for the others the files are checked one after another."""
    running, most, lock = 0, 0, threading.Condition()

    def check(data, **_kwargs):
        nonlocal running, most
        with lock:
            running += 1
            most = max(most, running)
            lock.notify_all()
            before_bob = bool(while_bob_sends) and most < 3
            beside = lock.wait_for(lambda: running > 1, timeout=20 if before_bob else 0.5)
            if before_bob and data == while_bob_sends:
                bob.start()
            if before_bob:  # the two wait for Bob's, however long it takes to come
                lock.wait_for(lambda: most > 2, timeout=20)
        time.sleep(0.05)
        with lock:
            running -= 1
        if beside and data == trouble:
            raise reason
        return data.count(b"/Type/Page/"), ImagePageCount(0, 0), data

    monkeypatch.setattr("readablestem.web.routes.uploads.inspect_upload", check)
    names = [f"{n}.pdf" for n in range(1, 6)]
    files = [(name, make_pdf(n + 1)) for n, name in enumerate(names)]
    trouble, reason, while_bob_sends = files[1][1], UploadRejected("too_slow"), files[0][1]
    bobs = [("bob.pdf", make_pdf(9))]
    bob = threading.Thread(target=lambda: send(web.bob, bobs))

    page = text_of(answer(web.alice, send(web.alice, files)).text)
    bob.join()
    assert most == web.ctx.uploads.limit == 3
    assert sorted(job.filename for job in jobs_of(web)) == [*names, "bob.pdf"]
    assert [page.index(name) for name in names] == sorted(page.index(name) for name in names)

    while_bob_sends, reason = b"", CheckKilled("too_large")
    answer(web.alice, send(web.alice, files[:3]))
    assert len(jobs_of(web)) == 9

    most = 0
    with monkeypatch.context() as patch:
        patch.setattr(threading.Thread, "start", no_check_thread)
        answer(web.alice, send(web.alice, files[:2]))
    assert most == 1 and len(jobs_of(web)) == 11 and web.ctx.uploads.lend()
    web.ctx.uploads.give_back()

    most = 0
    others = ["someone-1", "someone-2"]
    for other in others:  # only one place is left, and Bob's upload takes it
        assert web.ctx.uploads.enter(other) is None and web.ctx.uploads.take_place(other)
    answer(web.bob, send(web.bob, files[:3]))
    for other in others:
        web.ctx.uploads.leave(other)
    assert most == 1 and len(jobs_of(web)) == 14


def test_one_place_stays_free_for_the_next_person(web, monkeypatch):
    """One person's files that hang are checked two at once, not three: another person's upload is
    done while they still hang."""
    ended, hanging = threading.Event(), [(f"{n}.pdf", make_pdf(n)) for n in (1, 2, 3)]
    begun, given_up = threading.Semaphore(0), []

    def check(data, *, timeout_s, **_kwargs):
        if data in dict(hanging).values():
            begun.release()
            if not ended.wait(timeout_s):
                given_up.append(data)
            raise UploadRejected("too_slow")
        return 1, ImagePageCount(0, 0), data

    monkeypatch.setattr("readablestem.web.routes.uploads.inspect_upload", check)
    alice = threading.Thread(target=lambda: send(web.alice, hanging))
    alice.start()
    try:
        assert begun.acquire(timeout=10) and begun.acquire(timeout=10)
        time.sleep(0.5)  # a third would have begun by now
        send(web.bob, [("bob.pdf", make_pdf(9))])
        still_hang = not given_up
    finally:
        ended.set()
        alice.join()
    assert still_hang and [job.filename for job in jobs_of(web)] == ["bob.pdf"]


@pytest.mark.parametrize("sent", [3, 5])  # (the parser itself stops at the fourth)
def test_more_files_than_allowed_is_refused_whole(web, monkeypatch, sent):
    monkeypatch.setattr(access, "INVITED_FILES_PER_UPLOAD", 2)
    files = [(f"f{n}.pdf", make_pdf(1)) for n in range(sent)]
    response = send(web.alice, files)
    assert response.status_code == 400
    assert "more than 2 files" in text_of(response.text)
    assert jobs_of(web) == []


def test_a_revised_version_replaces_one_document_not_several(web):
    web.converter.output = fake_output()
    first = send(web.alice, [("a.pdf", make_pdf(1))]).headers["location"].rsplit("/", 1)[-1]
    web.run_worker()
    response = send(web.alice, [("v2.pdf", make_pdf(1)), ("v3.pdf", make_pdf(1))], revises=first)
    assert response.status_code == 400 and "replaces one document" in text_of(response.text)
    assert len(jobs_of(web)) == 1


def test_each_file_is_held_to_the_daily_page_quota(web):
    # 40 pages a day: the second file would be the 31st page onward.
    response = send(web.alice, [("big.pdf", make_pdf(30)), ("more.pdf", make_pdf(20))])
    assert [j.filename for j in jobs_of(web)] == ["big.pdf"]
    page = text_of(answer(web.alice, response).text)
    assert "1 of 2 files uploaded" in page
    assert "more.pdf has 20 pages, but you have 10 of today's 40 pages left" in page


def test_refreshing_the_results_page_does_not_upload_again(web):
    """The answer is a GET page: opening it again (a refresh, the back button, a bookmark)
    changes nothing. Before, it was the POST's own response and a refresh sent every file
    again."""
    response = send(web.alice, [("a.pdf", make_pdf(1)), ("b.pdf", make_pdf(2))])
    assert response.status_code == 303
    url = response.headers["location"]
    first = web.alice.get(url)
    jobs, used = [j.id for j in jobs_of(web)], pages_used(web)
    for _ in range(3):
        again = web.alice.get(url)
        assert again.status_code == 200 and text_of(again.text) == text_of(first.text)
    assert [j.id for j in jobs_of(web)] == jobs and pages_used(web) == used == 3
    # Following the redirect as a browser does leaves the address bar on the GET page.
    followed = web.alice.post(
        "/jobs",
        data={"csrf_token": token(web.alice)},
        files=[
            ("pdf", ("c.pdf", make_pdf(1), "application/pdf")),
            ("pdf", ("d.pdf", make_pdf(1), "application/pdf")),
        ],
        follow_redirects=True,
    )
    assert str(followed.url).split("/")[-2:-1] == ["batch"] and followed.request.method == "GET"


def test_the_results_page_is_for_its_owner_and_for_an_hour(web):
    from readablestem.web.db import UploadResult, utcnow

    response = send(web.alice, [("secret-name.pdf", make_pdf(1)), ("b.docx", b"junk")])
    url = response.headers["location"]
    with session_scope(web.ctx.factory) as session:  # stored by a version that kept more of a file
        row = session.scalar(select(UploadResult))
        row.items = [{**item, "no_longer_kept": 1} for item in row.items]
    assert "secret-name.pdf" in web.alice.get(url).text
    stranger = web.bob.get(url)
    missing = web.bob.get("/app/batch/" + "0" * 32)
    assert stranger.status_code == missing.status_code == 404
    assert "secret-name.pdf" not in stranger.text
    assert web.client().get(url).status_code in {303, 401, 403}  # signed out
    # Past its hour the page is gone (404) and the purge deletes the row, names and all.
    from datetime import timedelta

    from readablestem.ops.retention import purge_upload_results

    later = utcnow() + timedelta(hours=2)
    with session_scope(web.ctx.factory) as session:
        row = session.scalar(select(UploadResult))
        assert row is not None and row.user_id == jobs_of(web)[0].user_id
        row.retain_until = utcnow() - timedelta(minutes=1)
    assert web.alice.get(url).status_code == 404
    with session_scope(web.ctx.factory) as session:
        assert purge_upload_results(session, later) == 1
        assert session.scalar(select(func.count()).select_from(UploadResult)) == 0


# --------------------------------------------------------------------------- the course page


def make_course(env, name="Physics 1") -> str:
    made = env.alice.post(
        "/courses", data={"csrf_token": csrf_from(env.alice.get("/courses").text), "name": name}
    )
    return made.headers["location"].rsplit("/", 1)[-1]


def finish_all(env) -> None:
    while env.run_worker():
        pass


# --------------------------------------------------------------------------- download all


def open_zip(response) -> zipfile.ZipFile:
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    return zipfile.ZipFile(io.BytesIO(response.content))


def test_download_all_zips_what_is_ready_and_says_what_was_left_out(web):
    send(web.alice, [("ready1.pdf", make_pdf(1)), ("ready2.pdf", make_pdf(1))])
    web.converter.output = fake_output()
    finish_all(web)
    # Both have decisions open (the fake document needs three): decide every one of the first.
    jobs = jobs_of(web)
    first = jobs[0]
    assert "Nothing to download yet" in web.alice.get("/app/download").text
    for element_id, action in (("p1-e3", "accept"), ("p1-e4", "accept"), ("p1-e5", "reject")):
        page = f"/jobs/{first.id}/review"
        web.alice.post(
            f"{page}/{element_id}",
            data={"csrf_token": token(web.alice, page), "action": action},
        )
    archive = open_zip(web.alice.get("/app/download"))
    names = archive.namelist()
    html_name = f"{first.filename.removesuffix('.pdf')}-{first.id[:6]}.html"
    record = f"records/{html_name.removesuffix('.html')}.csv"
    assert sorted(names) == sorted([html_name, record, "contents.txt"])
    assert b"<html" in archive.read(html_name)
    contents = archive.read("contents.txt").decode()
    assert f"{html_name}  from {first.filename}" in contents
    assert "Not included: 1 document with questions still to answer" in contents
    # Downloaded is recorded for the one document in the zip, and the clock restarted.
    with session_scope(web.ctx.factory) as session:
        downloads = session.scalar(
            select(func.count()).select_from(Event).where(Event.name == "downloaded")
        )
    assert downloads == 1


def test_a_course_zip_holds_only_that_courses_documents(web):
    course = make_course(web)
    send(web.alice, [("in.pdf", make_pdf(1))], course=course)
    send(web.alice, [("out.pdf", make_pdf(1))])
    web.converter.output = fake_output()
    finish_all(web)
    for job in jobs_of(web):
        for element_id, action in (("p1-e3", "accept"), ("p1-e4", "accept"), ("p1-e5", "reject")):
            page = f"/jobs/{job.id}/review"
            web.alice.post(
                f"{page}/{element_id}",
                data={"csrf_token": token(web.alice, page), "action": action},
            )
    mine = {j.filename: j.id for j in jobs_of(web)}
    everything = open_zip(web.alice.get("/app/download")).namelist()
    assert len([n for n in everything if n.endswith(".html")]) == 2
    only = open_zip(web.alice.get(f"/courses/{course}/download"))
    names = [n for n in only.namelist() if n.endswith(".html")]
    assert len(names) == 1 and names[0].endswith(f"-{mine['in.pdf'][:6]}.html")
    disposition = web.alice.get(f"/courses/{course}/download").headers["content-disposition"]
    assert "physics-1-documents.zip" in disposition


def test_the_zip_is_bounded(monkeypatch):
    from readablestem.web import bundle

    monkeypatch.setattr(bundle, "MAX_DOCUMENTS", 2)
    made = bundle.build([(f"T{n}", f"t{n}.html", "<html></html>") for n in range(5)])
    assert len(made.included) == 2 and made.left_out_size == 3
    archive = zipfile.ZipFile(io.BytesIO(made.data))
    assert archive.namelist() == ["t0.html", "t1.html", "contents.txt"]
    assert "3 more documents" in archive.read("contents.txt").decode()
    monkeypatch.setattr(bundle, "MAX_DOCUMENTS", 25)
    monkeypatch.setattr(bundle, "MAX_BYTES", 20)
    made = bundle.build([("A", "a.html", "x" * 15), ("B", "b.html", "y" * 15)])
    assert [n for _, n in made.included] == ["a.html"] and made.left_out_size == 1


def test_every_file_after_the_first_counts_for_the_rate_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(access, "INVITED_FILES_PER_UPLOAD", 2)
    monkeypatch.setattr(access, "INVITED_UPLOADS_PER_WINDOW", 3)
    env = WebEnv(tmp_path, rate_limits_enabled=True, per_user_daily_page_quota=1000)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        files = [(f"f{n}.pdf", make_pdf(1)) for n in range(2)]
        statuses = [send(client, files).status_code for _ in range(2)]
        # 2 files cost 2 of the 3 allowed uploads: the second request would need 2 more.
        assert statuses == [303, 429]
        assert len(jobs_of(env)) == 2


def test_the_cap_on_documents_waiting_holds_for_each_file(web, monkeypatch):
    monkeypatch.setattr(access, "INVITED_FILES_PER_UPLOAD", 2)
    send(web.alice, [("w1.pdf", make_pdf(1)), ("w2.pdf", make_pdf(1))])
    assert len(jobs_of(web)) == 2
    response = send(web.alice, [("late1.pdf", make_pdf(1)), ("late2.pdf", make_pdf(1))])
    assert len(jobs_of(web)) == 2
    assert "You already have 2 documents waiting" in text_of(answer(web.alice, response).text)
