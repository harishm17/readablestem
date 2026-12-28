"""Notation suggested from a course's documents (T3-12): the course page and the job page
list the symbols the documents use, the instructor ticks what to keep and what each means,
and nothing is added without that."""

from __future__ import annotations

import base64
import logging
import re
from html import unescape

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
    token,
)
from readablestem.core.notation import canonical_symbol
from readablestem.web import notation
from readablestem.web.db import CourseNotation, session_scope
from readablestem.web.page_images import RenderCache

BOLD_D = canonical_symbol(r"\mathbf{d}")
REALS = canonical_symbol(r"\mathbb{R}")
VEC_V = canonical_symbol(r"\vec{v}")


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        yield env


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def post(client, path: str, page: str, **fields):
    data = {"csrf_token": token(client, page)} | fields
    return client.post(path, data=data)


def new_course(client, name: str = "Physics 1") -> str:
    response = post(client, "/courses", "/courses", name=name)
    return response.headers["location"].rsplit("/", 1)[-1]


def notation_output():
    """The fake document with notation in its equations: a bold d twice, a double-struck R
    and a vector arrow on v (the third equation needs review, so it counts too)."""
    output = fake_output()
    latex = {
        "p1-e2": r"\mathbf{d} = \mathbf{d}_0 + \vec{v} t",
        "p1-e3": r"x \in \mathbb{R}, \quad \mathbf{d}",
    }
    for fix in output.result.fixes:
        if fix.element_id in latex and fix.equation is not None:
            fix.equation.latex = latex[fix.element_id]
    return output


def converted(web: WebEnv, course_id: str | None) -> str:
    web.converter.output = notation_output()
    fields = {"csrf_token": token(web.browser)}
    if course_id is not None:
        fields["course"] = course_id
    files = {"pdf": ("notes.pdf", make_pdf(1), "application/pdf")}
    response = web.browser.post("/jobs", data=fields, files=files)
    job_id = job_id_from(response)
    assert web.run_worker() == job_id
    return job_id


def entries(env) -> list[CourseNotation]:
    with session_scope(env.ctx.factory) as session:
        return list(session.scalars(select(CourseNotation)))


def form_of(page: str) -> tuple[str, dict[str, list[str]]]:
    """The suggestion form's action and its fields: keys and their default meanings."""
    form = re.search(
        r'<form method="post" action="(/courses/[^"]+/suggestions)".*?</form>', page, re.S
    )
    assert form is not None, "no suggestion form"
    html = form.group(0)
    keys = [unescape(k) for k in re.findall(r'name="key" value="([^"]*)"', html)]
    meanings = []
    for select_html in re.findall(r"<select.*?</select>", html, re.S):
        chosen = re.search(r'<option value="(\w+)" selected', select_html)
        assert chosen is not None
        meanings.append(chosen.group(1))
    return form.group(1), {"key": keys, "meaning": meanings}


def submit(web: WebEnv, page_path: str, ticked: list[str], *, meaning=None, job: str | None = None):
    action, fields = form_of(web.browser.get(page_path).text)
    data: dict[str, object] = {
        "csrf_token": token(web.browser, page_path),
        "key": fields["key"],
        "meaning": [
            (meaning or {}).get(k, m) for k, m in zip(fields["key"], fields["meaning"], strict=True)
        ],
        "pick": [str(fields["key"].index(k)) for k in ticked],
    }
    if job:
        data["job"] = job
    return web.browser.post(action, data=data)


# --------------------------------------------------------------------------- confirming


def test_ticked_symbols_are_added_with_the_meaning_chosen_and_the_rest_are_not(web):
    course_id = new_course(web.browser)
    converted(web, course_id)
    path = f"/courses/{course_id}"
    response = submit(web, path, [BOLD_D, REALS], meaning={REALS: "other"})
    assert response.status_code == 303 and response.headers["location"] == path
    # the notice is in the session cookie, which carries no content: it names no symbol
    cookie = response.headers["set-cookie"].split("=", 1)[1].split(".", 1)[0]
    assert "bold d" not in base64.b64decode(cookie + "=" * (-len(cookie) % 4)).decode()
    added = {e.canonical: e for e in entries(web)}
    assert set(added) == {BOLD_D, REALS}
    assert added[BOLD_D].meaning == "vector" and added[REALS].meaning == "other"
    assert {e.source for e in added.values()} == {"document"}
    after = web.browser.get(path).text
    said = text_of(after)
    assert "Added 2 symbols to the course." in said and "From a document" in said
    _, fields = form_of(after)  # what is left to decide is still offered
    assert BOLD_D not in fields["key"] and VEC_V in fields["key"]


def test_only_the_owner_can_add_to_a_course_or_use_a_job(web):
    course_id = new_course(web.browser)
    job_id = converted(web, course_id)
    bob = web.client()
    login(bob, BOB)
    path = f"/courses/{course_id}/suggestions"
    fields = {"key": [BOLD_D], "meaning": ["vector"], "pick": ["0"]}
    assert post(bob, path, "/courses", **fields).status_code == 404
    other = new_course(web.browser, "Other")
    mismatch = post(web.browser, f"/courses/{other}/suggestions", "/courses", job=job_id, **fields)
    assert mismatch.status_code == 404  # the job belongs to another course
    assert entries(web) == []


def test_the_offer_follows_each_change_of_a_document_and_goes_with_it(web, monkeypatch):
    kept = RenderCache(1024 * 1024)
    monkeypatch.setattr(notation, "USED", kept)
    course_id = new_course(web.browser)
    job_id = converted(web, course_id)
    path = f"/courses/{course_id}"
    first = web.browser.get(path).text
    assert REALS in form_of(first)[1]["key"]
    assert form_of(web.browser.get(path).text) == form_of(first)
    assert kept.size()[0] == 1
    # kept for the owner's course page only
    bob = web.client()
    login(bob, BOB)
    assert bob.get(path).status_code == 404
    # the one equation with a double-struck R is kept as a picture: its symbol is no longer used
    review = f"/jobs/{job_id}/review"
    version = re.search(r'name="version" value="(\d+)"', web.browser.get(review).text)
    assert version is not None
    fields = {"action": "reject", "version": version.group(1)}
    assert post(web.browser, f"{review}/p1-e3", review, **fields).status_code == 303
    left = form_of(web.browser.get(path).text)[1]["key"]
    assert REALS not in left and BOLD_D in left
    assert kept.size()[0] == 1  # the version before is gone
    assert post(web.browser, f"/jobs/{job_id}/delete", review, confirm="yes").status_code == 303
    assert kept.size() == (0, 0)
    assert "/suggestions" not in web.browser.get(path).text


def test_symbols_and_course_names_never_reach_the_logs(web, caplog):
    caplog.set_level(logging.INFO)
    course_id = new_course(web.browser, "SECRET-COURSE")
    converted(web, course_id)
    submit(web, f"/courses/{course_id}", [BOLD_D])
    logged = "\n".join(r.getMessage() + str(r.__dict__) for r in caplog.records)
    assert "notation_added" in logged
    for secret in ("SECRET-COURSE", BOLD_D, "bold d"):
        assert secret not in logged
