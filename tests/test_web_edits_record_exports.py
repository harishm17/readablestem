"""T3-5, T3-11, T3-16 with T3-4 and T3-6: every new edit is on the review record (who, when,
what)."""

from __future__ import annotations

import csv
import io
import re
from html import unescape

import pytest

from fixtures.web.review_doc import review_output, review_pdf
from fixtures.web.support import ALICE, WebEnv, job_id_from, login, token, upload
from fixtures.web.table_doc import MATHS_LATEX, table_pdf
from readablestem.models.fake import FakeVisionClient
from test_web_edit_tables import clean_output, set_cell_latex

PLAIN = "p1-e4"
REGION = {"left": "10", "top": "75", "right": "60", "bottom": "90"}  # empty on page 1
WORDS = "Discuss vectors and scalars with your own class."
ALT = "A sketch of a cart on a ramp."
EQUATION_ANSWER = {"is_equation": True, "latex": "x^2 + 1", "confidence": 0.99}


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html))).strip()


def with_model(env, answer):
    def factory(settings, budget):
        return FakeVisionClient(budget=budget, defaults={"equation": answer})

    env.ctx.client_factory = factory


@pytest.fixture
def review(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = review_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        with_model(env, EQUATION_ANSWER)
        yield env


@pytest.fixture
def tables(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = clean_output()
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, table_pdf()))
        env.run_worker()
        yield env


def version(env) -> str:
    return str(env.job(env.job_id).result_version or 0)


def post(env, path: str, **fields):
    page = f"/jobs/{env.job_id}/review"
    data = {"csrf_token": token(env.browser, page), "version": version(env), "view": "split"}
    response = env.browser.post(f"/jobs/{env.job_id}{path}", data=data | fields)
    assert response.status_code == 303, (path, response.text[:300])
    return response


def make_all_the_edits(env) -> None:
    post(env, f"/edit/{PLAIN}", action="text", text=WORDS)
    post(env, "/edit/p2-e1", action="heading", level="2")
    post(env, "/pages/1/add", kind="picture", alt=ALT, **REGION)
    post(env, "/pages/1/add", kind="equation", **REGION | {"top": "40", "bottom": "60"})
    post(env, "/review/p2-e2", action="reject")
    post(env, "/review/p2-e2", action="describe", description="v equals d over t")
    post(env, "/pages/2/omit")


# --------------------------------------------------------------------------- the record


def record_rows(env) -> list[dict[str, str]]:
    body = env.browser.get(f"/jobs/{env.job_id}/record.csv").content.decode("utf-8")
    return list(csv.DictReader(io.StringIO(body.lstrip("\ufeff"))))


def test_the_record_lists_every_new_kind_of_decision_with_who_and_when(review):
    make_all_the_edits(review)
    rows = [r for r in record_rows(review) if r["section"] == "decision"]
    by_decision = {r["decision"]: r for r in rows}
    wanted = {
        "Changed the words of the text": "Paragraph",
        "Made a heading of a paragraph": None,
        "Added a missing picture, with the person's own alt text": None,
        "Added a missing equation; it was read automatically and a person looked at it": None,
        "Described the picture in words": None,
        "Left the page out of the student file and of the review": "Page 2",
    }
    for decision, item in wanted.items():
        row = by_decision.get(decision)
        assert row is not None, (decision, sorted(by_decision))
        assert row["by"] == ALICE and re.fullmatch(
            r"20\d\d-\d\d-\d\dT\d\d:\d\d:\d\dZ", row["when_utc"]
        )
        if item:
            assert row["item"] == item or item in row["item"]
    words_row = by_decision["Changed the words of the text"]
    assert WORDS in words_row["detail"] and "before" in words_row["detail"]  # from and to
    assert by_decision["Left the page out of the student file and of the review"]["page"] == "2"
    assert (
        by_decision["Added a missing picture, with the person's own alt text"]["tool_had"]
        == "Missed by the conversion"
    )
    # What the instructor did by hand is counted, and what the tool did not check is said.
    summary = {r["item"]: r["detail"] for r in record_rows(review) if r["section"] == "summary"}
    assert summary["Pictures added by hand"] == "1" and summary["Equations marked by hand"] == "1"
    assert summary["Pictures described in words"] == "1"
    assert summary["Pages left out of the student file"] == "2"
    words = text_of(review.browser.get(f"/jobs/{review.job_id}/record").text)
    assert "Page 2 was left out by the person" in words
    assert "described in words by the person" in words
    assert "Changed the words of the text" in words


def test_a_stored_bulk_accept_is_on_the_record_and_one_undo_takes_it_back(tables):
    """Tables accepted together in one action (offered until December 2026): the stored rows of
    such a write still read as one, the review still opens, and Undo takes all of them back."""
    from sqlalchemy.orm.attributes import flag_modified

    from readablestem.core.types import DocumentResult
    from readablestem.web.db import Job, ReviewEdit, User, session_scope
    from readablestem.web.review import BULK_KEY, WRITE_KEY, apply_review

    together = ["p2-e1", "p2-e2"]
    with session_scope(tables.ctx.factory) as session:
        job = session.get(Job, tables.job_id)
        assert job is not None
        result = DocumentResult.model_validate(job.result_json)
        owner = session.query(User.id).filter(User.email == ALICE).scalar()
        job.result_version = write = (job.result_version or 0) + 1
        for eid in together:
            change = apply_review(result, eid, "accept", {})
            after = change.after | {BULK_KEY: True, WRITE_KEY: write}
            session.add(
                ReviewEdit(
                    job_id=job.id,
                    user_id=owner,
                    element_id=eid,
                    action="accept",
                    before=change.before,
                    after=after,
                )
            )
        job.result_json = result.model_dump(mode="json")
        flag_modified(job, "result_json")
    bulk = "Accepted, together with the other clean tables, in one action"
    assert [r["decision"] for r in record_rows(tables) if r["section"] == "decision"] == [bulk] * 2
    assert tables.browser.get(f"/jobs/{tables.job_id}/review?item=p2-e1").status_code == 200
    post(tables, "/undo")
    fixes = tables.job(tables.job_id).result_json["fixes"]
    assert {f["status"] for f in fixes if f["element_id"] in together} == {"needs_review"}


def test_a_cell_read_by_the_model_is_marked_on_the_record(tables):
    set_cell_latex(tables, "v = d")
    with_model(tables, {"is_equation": True, "latex": MATHS_LATEX, "confidence": 0.99})
    post(tables, "/tables/p1-e1/read-cell", row="3", col="1")
    rows = [r for r in record_rows(tables) if r["section"] == "decision"]
    decisions = [r["decision"] for r in rows]
    assert "Table cell read automatically at the person's request, then saved" in decisions
    assert all(r["by"] == ALICE for r in rows)
