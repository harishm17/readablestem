"""Courses and their notation in the web app: the pages, owner
only access, the upload form's course choice, the worker's options, the review screen's
course lines and "remember for this course", and erasure with the user."""

from __future__ import annotations

import re
import threading
import time
from html import unescape

import pytest
from sqlalchemy import select

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, BOB, WebEnv, job_id_from, login, make_pdf, token
from readablestem.pipeline.notation_memory import notation_context
from readablestem.web import shares
from readablestem.web.db import Course, CourseNotation, Job, JobStatus, User, session_scope

BOLD_D = "\U0001d41d"
BOLD_OMEGA = "\U0001d6da"


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path, feature_course_grants=True)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


@pytest.fixture
def off(tmp_path):
    env = WebEnv(tmp_path)  # the flag's default: off
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def post(client, path: str, page: str | None = None, **fields):
    data = {"csrf_token": token(client, page or "/courses")} | fields
    return client.post(path, data=data)


def new_course(client, name: str = "Physics 1") -> str:
    response = post(client, "/courses", name=name)
    assert response.status_code == 303, response.text
    return response.headers["location"].rsplit("/", 1)[-1]


def add(client, course_id: str, symbol: str, meaning: str = "vector", note: str = ""):
    path = f"/courses/{course_id}"
    return post(client, f"{path}/entries", path, symbol=symbol, meaning=meaning, note=note)


def rows(env, model) -> list:
    with session_scope(env.ctx.factory) as session:
        return list(session.scalars(select(model)))


def upload_for(client, course_id: str | None, pdf: bytes | None = None):
    fields = {"csrf_token": token(client)}
    if course_id is not None:
        fields["course"] = course_id
    files = {"pdf": ("notes.pdf", pdf or make_pdf(1), "application/pdf")}
    return client.post("/jobs", data=fields, files=files)


# --------------------------------------------------------------------------- courses


def test_a_course_is_created_listed_renamed_and_deleted(web):
    page = web.browser.get("/courses").text
    assert "<h1>Your courses</h1>" in page and 'id="add-heading"' in page
    course_id = new_course(web.browser, "Physics 1")
    (course,) = rows(web, Course)
    assert course.id == course_id and course.name == "Physics 1"
    listed = web.browser.get("/courses").text
    assert f'href="/courses/{course_id}">Physics 1</a>' in listed
    response = post(
        web.browser, f"/courses/{course_id}/rename", f"/courses/{course_id}", name="Mechanics"
    )
    assert response.status_code == 303
    assert "<h1>Mechanics</h1>" in web.browser.get(f"/courses/{course_id}").text
    # Delete asks first.
    asked = post(web.browser, f"/courses/{course_id}/delete", f"/courses/{course_id}")
    assert asked.status_code == 200 and "Delete Mechanics?" in asked.text
    assert len(rows(web, Course)) == 1
    done = post(web.browser, f"/courses/{course_id}/delete", f"/courses/{course_id}", confirm="yes")
    assert done.status_code == 303 and done.headers["location"] == "/courses"
    assert rows(web, Course) == []


def test_names_and_symbols_are_escaped(web):
    course_id = new_course(web.browser, "<script>alert(1)</script>")
    add(web.browser, course_id, "bold d", note="<b>displacement</b>")
    page = web.browser.get(f"/courses/{course_id}").text
    assert "<script>alert(1)</script>" not in page
    assert "&lt;script&gt;" in page and "&lt;b&gt;displacement" in page


def request_token(html: str) -> str:
    """The request token of the page's first form that has one (SW43, `web.forms`)."""
    found = re.search(r'name="request_token" value="([^"]+)"', html)
    assert found, "no request token in the page"
    return found.group(1)


def test_one_click_makes_one_course_however_often_it_is_sent(web, monkeypatch):
    """The one submit rule (SW43): a form sent again with its request token gets the first
    answer and runs nothing, also when the two arrive together; another person's token
    replays nothing; a repeat with a new token finds the course; signing out forgets."""
    from readablestem.web import notation
    from readablestem.web.db import RequestToken

    sent = request_token(web.browser.get("/courses").text)
    first = post(web.browser, "/courses", name="Physics 1", request_token=sent)
    again = post(web.browser, "/courses", name="Physics 1", request_token=sent)
    assert first.status_code == again.status_code == 303
    assert again.headers["location"] == first.headers["location"]
    assert len(rows(web, Course)) == 1
    # A second form drawn before the first click saved (a new token): the course is there.
    fresh = post(web.browser, "/courses", name="Physics 1")
    assert fresh.headers["location"] == first.headers["location"]
    assert len(rows(web, Course)) == 1

    # Two requests with one token at the same moment: one course, the same two answers.
    slow = notation.create_course

    def create_slowly(*args, **kwargs):
        time.sleep(0.4)
        return slow(*args, **kwargs)

    monkeypatch.setattr(notation, "create_course", create_slowly)
    sent = request_token(web.browser.get("/courses").text)
    csrf = token(web.browser, "/courses")
    tabs = [web.client() for _ in range(2)]
    for tab in tabs:
        tab.cookies.update(dict(web.browser.cookies))
    answers: list = [None, None]

    def send(n: int) -> None:
        data = {"csrf_token": csrf, "name": "Physics 2", "request_token": sent}
        answers[n] = tabs[n].post("/courses", data=data)

    threads = [threading.Thread(target=send, args=(n,)) for n in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert [a.status_code for a in answers] == [303, 303]
    assert answers[0].headers["location"] == answers[1].headers["location"]
    assert sorted(c.name for c in rows(web, Course)) == ["Physics 1", "Physics 2"]

    # Bob sends Alice's token: his own course is made, nothing of hers comes back.
    bob = web.client()
    login(bob, BOB)
    theirs = post(bob, "/courses", name="Chemistry", request_token=sent)
    assert theirs.status_code == 303
    assert theirs.headers["location"] not in {a.headers["location"] for a in answers}
    assert sorted(c.name for c in rows(web, Course)) == ["Chemistry", "Physics 1", "Physics 2"]

    # Signing out ends the session's tokens.
    alice = next(u.id for u in rows(web, User) if u.email == ALICE)
    assert any(r.user_id == alice for r in rows(web, RequestToken))
    post(web.browser, "/logout", "/courses")
    assert all(r.user_id != alice for r in rows(web, RequestToken))


# --------------------------------------------------------------------------- entries


def test_an_entry_is_edited_and_removed(web):
    course_id = new_course(web.browser)
    add(web.browser, course_id, "bold d")
    add(web.browser, course_id, "bold v")
    entry = next(e for e in rows(web, CourseNotation) if e.canonical == BOLD_D)
    path = f"/courses/{course_id}/entries/{entry.id}"
    form = web.browser.get(path).text
    assert "<h1>Edit bold d</h1>" in form
    saved = post(web.browser, path, path, symbol="bold d", meaning="other", note="distance")
    assert saved.status_code == 303
    changed = next(e for e in rows(web, CourseNotation) if e.id == entry.id)
    assert (changed.meaning, changed.note) == ("other", "distance")
    # Drawn before that change: a mistake in between does not hide it. It is shown, then replaced.
    was = re.compile(r'name="was" value="([^"]+)"')
    typed = {"meaning": "other", "note": "speed"}
    mark = was.search(form)[1]
    mistake = post(web.browser, path, path, symbol="??", was=mark, **typed)
    mark = was.search(mistake.text)[1]
    newer = post(web.browser, path, path, symbol="bold d", was=mark, **typed)
    assert newer.status_code == 422 and "the note “distance”" in newer.text
    mark = was.search(newer.text)[1]
    again = post(web.browser, path, path, symbol="bold d", was=mark, **typed)
    assert again.status_code == 303
    clash = post(web.browser, path, path, symbol="bold v", meaning="vector")
    assert clash.status_code == 422 and "already has bold v" in clash.text
    # "Remove" only opens the question; the symbol stays until it is answered.
    assert f'href="{path}/delete"' in web.browser.get(path).text
    question = web.browser.get(f"{path}/delete")
    assert question.status_code == 200 and "Remove bold d from" in question.text
    assert f'action="{path}/delete"' in question.text and f'href="{path}"' in question.text
    assert len(rows(web, CourseNotation)) == 2
    removed = post(web.browser, f"{path}/delete", f"/courses/{course_id}")
    assert removed.status_code == 303
    assert post(web.browser, f"{path}/delete", f"/courses/{course_id}").status_code in (303, 404)
    assert [e.canonical for e in rows(web, CourseNotation)] == ["\U0001d42f"]


# --------------------------------------------------------------------------- upload


def test_an_upload_for_someone_elses_course_is_refused(web):
    bob = web.client()
    login(bob, BOB)
    bobs = new_course(bob, "Bob's course")
    response = upload_for(web.browser, bobs)
    assert response.status_code == 400
    assert "That course was not found" in response.text and 'href="#course"' in response.text
    assert rows(web, Job) == []
    assert upload_for(web.browser, "not-a-course-id").status_code == 400


# --------------------------------------------------------------------------- what was applied

CAROL = "carol@example.org"


def read_for_course(web) -> str:
    """A finished document converted in a course that has bold v and the reals."""
    course_id = new_course(web.browser, "Physics 201")
    add(web.browser, course_id, "bold v")
    add(web.browser, course_id, "double-struck R", meaning="set")
    web.course_id = course_id
    web.job_id = job_id_from(upload_for(web.browser, course_id))
    assert web.run_worker() == web.job_id
    return web.job_id


def job_page_for(web, who: str) -> str:
    client = web.client()
    login(client, who)
    return text_of(client.get(f"/jobs/{web.job_id}").text)


def test_a_job_lists_the_symbols_it_was_read_with_for_its_owner_and_a_reviewer_not_a_reader(web):
    web.allow(CAROL)
    job_id = read_for_course(web)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        shares.share(session, job, ALICE, BOB, "review")
        shares.share(session, job, ALICE, CAROL, "view")
    add(web.browser, web.course_id, "bold F")  # added after the conversion
    for who in (ALICE, BOB):
        page = job_page_for(web, who)
        assert "bold v is a vector" in page and "double-struck R is a set" in page, who
        assert "bold F" not in page, who  # the record, not the course as it is now
    assert "Physics 201" in job_page_for(web, BOB)
    reader = job_page_for(web, CAROL)
    assert "bold v" not in reader and "Physics 201" not in reader


def test_a_list_too_long_for_the_model_says_how_many_of_its_symbols_it_gets(web):
    course_id = new_course(web.browser, "Physics 201")
    web.course_id = course_id
    with session_scope(web.ctx.factory) as session:
        for n in range(26):  # double-struck a to z
            letter = chr(0x1D552 + n)
            session.add(
                CourseNotation(
                    course_id=course_id,
                    symbol=letter,
                    canonical=letter,
                    meaning="set",
                    source="user",
                )
            )
    web.job_id = job_id_from(upload_for(web.browser, course_id))
    assert web.run_worker() == web.job_id
    handed = web.converter.calls[-1]["options"].notation
    sent = sum(f"{e.canonical} (" in notation_context(handed, None) for e in handed)
    assert 0 < sent < len(handed) == 26
    course = text_of(web.browser.get(f"/courses/{course_id}").text)
    assert f"first {sent} of these 26 symbols" in course
    assert f"its first {sent} symbols" in job_page_for(web, ALICE)


# --------------------------------------------------------------------------- review


@pytest.fixture
def reviewing(web):
    """The review document (a bold omega read as plain: decision 1) for a course."""
    web.converter.output = review_output()
    web.course_id = new_course(web.browser, "Physics 1")
    add(web.browser, web.course_id, "bold v")
    web.job_id = job_id_from(upload_for(web.browser, web.course_id, review_pdf()))
    web.run_worker()
    return web


def test_remember_checks_the_job_and_the_course(reviewing):
    bob = reviewing.client()
    login(bob, BOB)
    path = f"/courses/{reviewing.course_id}/remember"
    fields = {"job": reviewing.job_id, "item": "p1-e2", "symbol": BOLD_OMEGA, "meaning": "vector"}
    assert post(bob, path, "/courses", **fields).status_code == 404
    other = new_course(reviewing.browser, "Other")
    wrong = post(reviewing.browser, f"/courses/{other}/remember", **fields)
    assert wrong.status_code == 404
    bad = post(reviewing.browser, path, **(fields | {"symbol": "bold omega"}))
    assert bad.status_code == 400
    assert "Nothing was saved:" in bad.text and "standard form" in bad.text  # says which check
    assert not any(e.canonical == BOLD_OMEGA for e in rows(reviewing, CourseNotation))


def test_remember_never_copies_an_item_the_stored_result_does_not_have(reviewing):
    """The address is built from the owned job and from an element the stored result has:
    a crafted `item` is not reflected."""
    path = f"/courses/{reviewing.course_id}/remember"
    fields = {"job": reviewing.job_id, "symbol": BOLD_OMEGA, "meaning": "vector"}
    response = post(reviewing.browser, path, **(fields | {"item": "p9-e9999"}))
    assert response.status_code == 303
    assert response.headers["location"] == f"/jobs/{reviewing.job_id}/review"
    response = post(reviewing.browser, path, **(fields | {"item": "//evil.example/"}))
    assert response.headers["location"] == f"/jobs/{reviewing.job_id}/review"


def converted(env, client, name: str = "notes.pdf", course_id: str | None = None) -> str:
    """A finished document of the signed-in person, optionally made inside a course."""
    data = {"csrf_token": token(client)} | ({"course": course_id} if course_id else {})
    response = client.post(
        "/jobs", data=data, files={"pdf": (name, make_pdf(1), "application/pdf")}
    )
    job_id = job_id_from(response)
    assert env.run_worker() == job_id
    return job_id


def test_an_empty_course_page_offers_an_editable_starter_set_and_adds_only_the_ticked(web):
    course_id = new_course(web.browser)
    path = f"/courses/{course_id}"
    page = web.browser.get(path).text
    assert f'action="{path}/starter"' in page
    assert re.search(r'<option value="matrix" selected>A matrix</option>', page)
    # Tick the first row (changed to "bold w") and the fifth; nothing else is added.
    symbols = ["bold w", "bold a", "bold F", "bold r", "bold A", "bold B"]
    meanings = ["vector", "vector", "vector", "vector", "matrix", "matrix"]
    response = web.browser.post(
        f"{path}/starter",
        data={
            "csrf_token": token(web.browser, path),
            "symbol": symbols,
            "meaning": meanings,
            "pick": ["0", "4"],
        },
    )
    assert response.status_code == 303 and response.headers["location"] == path
    added = sorted((e.symbol, e.meaning, e.source) for e in rows(web, CourseNotation))
    assert added == [("bold A", "matrix", "user"), ("bold w", "vector", "user")]
    # Once the course has symbols the starter set is not offered again.
    assert f'action="{path}/starter"' not in web.browser.get(path).text


def test_documents_already_converted_can_be_added_to_a_course_and_the_page_says_what_that_does(web):
    course_id = new_course(web.browser)
    kept = converted(web, web.browser, "kept.pdf")
    other = new_course(web.browser, "Other")
    inside = converted(web, web.browser, "inside.pdf", course_id=other)
    path = f"/courses/{course_id}"
    page = web.browser.get(path).text
    assert "Add documents you have converted (1)" in page
    assert f'id="attach-{kept}"' in page and inside not in page.split("attach-documents")[1]
    assert "upload it again for this course" in text_of(page)

    response = web.browser.post(
        f"{path}/documents",
        data={"csrf_token": token(web.browser, path), "job": [kept, inside, "0" * 32]},
    )
    assert response.status_code == 303
    assert web.job(kept).course_id == course_id
    assert web.job(inside).course_id == other  # already in a course: left alone
    said = text_of(web.browser.get(path).text)
    assert "Added 1 document to the course. They were not converted again." in said
    assert "2 you chose could not be added: a document joins a course only when" in said
    assert "Add converted documents" not in web.browser.get(path).text


def test_only_ones_own_finished_documents_can_be_added(web):
    course_id = new_course(web.browser)
    bob = web.client()
    login(bob, BOB)
    theirs = converted(web, bob, "bobs.pdf")
    queued = job_id_from(upload_for(web.browser, None))
    path = f"/courses/{course_id}"
    web.browser.post(
        f"{path}/documents",
        data={"csrf_token": token(web.browser, path), "job": [theirs, queued]},
    )
    assert web.job(theirs).course_id is None
    assert "Nothing was added: a document joins a course only when" in text_of(
        web.browser.get(path).text
    )
    assert web.job(queued).course_id is None
    assert web.job(queued).status == JobStatus.QUEUED
    # Someone else's course is a 404.
    assert bob.post(
        f"{path}/documents", data={"csrf_token": token(bob), "job": [theirs]}
    ).status_code in {403, 404}
