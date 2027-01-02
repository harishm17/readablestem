"""The "Combine parts" download (GET /jobs/{id}/combine, web/combine.py): one HTML file from the
finished parts of one source that their owner still keeps, in page order. Only the owner's
parts, never a deleted or unfinished one, and nothing is changed by asking."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, func, select, update

from fixtures.web.support import ALICE, fake_output, login, token
from readablestem.core.types import ConversionOutput, Status
from readablestem.ops import retention
from readablestem.pipeline import figure_images
from readablestem.pipeline.assemble import FIGURE_NOT_DESCRIBED_ALT
from readablestem.web import combine as combine_rules
from readablestem.web.db import Blob, Job, JobStatus, session_scope
from readablestem.web.routes import exports
from test_web_parts import choose, jobs_of, keep_big, text_of, web  # noqa: F401


def settled_output() -> ConversionOutput:
    """The fake conversion with every decision made, so the results page is the finish line."""
    output = fake_output()
    for fix in output.result.fixes:
        fix.status, fix.review = Status.ACCEPTED, "none"
    return output


def three_finished_parts(web) -> tuple[str, list[Job]]:  # noqa: F811
    web.converter.output = settled_output()
    upload_id = keep_big(web, 12)
    assert choose(web, upload_id, "1-4\n5-8\n9-12").status_code == 303
    for _ in range(3):
        web.run_worker()
    jobs = jobs_of(web)
    assert [j.status for j in jobs] == [JobStatus.DONE] * 3
    return upload_id, jobs


def combine(web, job: Job, client=None):  # noqa: F811
    return (client or web.alice).get(f"/jobs/{job.id}/combine")


def ids_of(html: str) -> list[str]:
    return re.findall(r'\bid="([^"]+)"', html)


# ----------------------------------------------------------------------------- the file


def test_the_parts_are_joined_in_page_order_with_unique_ids_and_markers_that_continue(web):  # noqa: F811
    _, jobs = three_finished_parts(web)
    response = combine(web, jobs[1])  # asked from the middle part, whichever it is
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    assert response.headers["content-disposition"].startswith("attachment; filename=")
    assert "chapter2-combined-" in response.headers["content-disposition"]
    assert "content-security-policy" in response.headers
    html = response.text
    ids = ids_of(html)
    assert len(ids) == len(set(ids))
    assert {"p1-e0", "p5-e0", "p9-e0"} <= set(ids)  # each part's first element, by source page
    assert re.findall(r'aria-label="(Page \d+)"', html) == ["Page 1", "Page 5", "Page 9"]
    assert html.count("<main>") == 1 and html.count('aria-label="Contents"') == 1
    assert "<title>chapter2</title>" in html
    assert html.count("<math") == html.count("<math ") + html.count("<math>")  # all there
    assert html.count("<figure") == 3 or html.count("<img") >= 3  # each part's figure
    assert "left out of this file" not in html
    with session_scope(web.ctx.factory) as session:  # a part stored before decorations were settled
        row = session.get(Job, jobs[2].id)
        result = dict(row.result_json)
        figure = next(e for e in result["elements"] if e["kind"] == "figure")
        fix = next(f for f in result["fixes"] if f["element_id"] == figure["id"])
        fix["figure"] = dict(fix["figure"], alt="", decorative=True)  # no evidence stored
        again = dict(figure, id="p1-e99", page=figure["page"] + 1)  # the same picture, a page on
        result["elements"] = [*result["elements"], again]
        result["fixes"] = [*result["fixes"], dict(fix, element_id="p1-e99")]
        row.result_json, row.result_version = result, (row.result_version or 0) + 1
        crop = session.scalars(
            select(Blob).where(Blob.job_id == row.id, Blob.element_id == figure["id"])
        ).one()
        session.add(Blob(job_id=row.id, kind="crop", element_id="p1-e99",
                         media_type=crop.media_type, content=crop.content))  # fmt: skip
    html = combine(web, jobs[1]).text  # settled as its own page is: a repeat is decoration
    assert FIGURE_NOT_DESCRIBED_ALT not in html and html.count('class="decorative"') == 2


# ----------------------------------------------------------------------------- ownership


def test_another_person_cannot_combine_my_parts(web):  # noqa: F811
    _, jobs = three_finished_parts(web)
    assert combine(web, jobs[0], web.bob).status_code == 404
    assert web.alice.get("/jobs/not-a-job/combine").status_code == 404
    anonymous = web.client()
    response = combine(web, jobs[0], anonymous)
    assert response.status_code in {303, 401, 403} and "p1-e0" not in response.text
    anonymous.close()


# ----------------------------------------------------------------------------- retention


def test_a_part_with_a_decision_open_is_held_back_like_in_download_all(web):  # noqa: F811
    _, jobs = three_finished_parts(web)
    with session_scope(web.ctx.factory) as session:
        row = session.get(Job, jobs[1].id)
        result = dict(row.result_json)
        result["fixes"] = [
            dict(f, status="needs_review", review="required") for f in result["fixes"]
        ]
        row.result_json = result
    html = combine(web, jobs[0]).text
    assert "p5-e0" not in ids_of(html) and {"p1-e0", "p9-e0"} <= set(ids_of(html))
    assert "Pages 5, 6, 7 and 8 of the original PDF were left out of this file." in html
    page = text_of(web.alice.get(f"/jobs/{jobs[0].id}").text)
    assert "Combine the 2 ready parts" in page  # as the combine page counts
    assert "1 part is not ready and will be left out" in page
    with session_scope(web.ctx.factory) as session:  # a second part with a decision open
        row = session.get(Job, jobs[2].id)
        result = dict(row.result_json)
        result["fixes"] = [
            dict(f, status="needs_review", review="required") for f in result["fixes"]
        ]
        row.result_json = result
    page = text_of(web.alice.get(f"/jobs/{jobs[0].id}").text)
    assert "Combining needs at least two ready parts. 1 is ready now." in page


# ------------------------------------------------------------------- Word and EPUB


def test_the_combined_file_can_be_an_epub_recorded_in_that_file_type(web):  # noqa: F811
    import io
    import zipfile

    from readablestem.web import events

    _, jobs = three_finished_parts(web)
    response = web.alice.get(f"/jobs/{jobs[0].id}/combine?format=epub")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/epub+zip"
    assert ".epub" in response.headers["content-disposition"]
    assert zipfile.ZipFile(io.BytesIO(response.content)).namelist()[0] == "mimetype"
    with session_scope(web.ctx.factory) as session:
        assert all(events.downloaded_formats(session, j.id) == ["epub"] for j in jobs)


def kept_files(web) -> int:  # noqa: F811
    with session_scope(web.ctx.factory) as session:
        return session.scalar(select(func.count()).select_from(Blob).where(Blob.kind == "export"))


def test_the_pages_are_drawn_once_for_every_file_type_and_again_after_a_change(web, monkeypatch):  # noqa: F811
    _, jobs = three_finished_parts(web)
    drawn = []
    real = combine_rules.combined_html
    monkeypatch.setattr(
        combine_rules, "combined_html", lambda *a: (drawn.append(1), real(*a))[1]
    )  # fmt: skip
    url = f"/jobs/{jobs[0].id}/combine?format="
    make = exports.make_file
    monkeypatch.setattr(  # the HTML is there for others while the EPUB is made from it
        exports, "make_file", lambda *a: (web.alice.get(url + "html"), make(*a))[1]
    )
    browsers = [web.client() for _ in range(3)]
    for browser in browsers:
        login(browser, ALICE)
    with ThreadPoolExecutor(3) as pool:  # three links pressed together
        at_once = list(pool.map(lambda b, t: b.get(url + t), browsers, ("epub", "html", "html")))
    assert [r.status_code for r in at_once] == [200] * 3 and len(drawn) == 1
    assert at_once[1].content == at_once[2].content == web.alice.get(url + "html").content
    part = f"/jobs/{jobs[2].id}"  # the last part changes, not the first
    said = {"csrf_token": token(web.alice, part), "lang": "de"}
    assert web.alice.post(f"{part}/language", data=said).status_code == 303
    assert web.alice.get(url + "epub").content != at_once[0].content and len(drawn) == 2
    with session_scope(web.ctx.factory) as session:
        retention.delete_jobs(session, [jobs[2].id])
    assert kept_files(web) == 0
    assert "p9-e0" not in ids_of(web.alice.get(url + "html").text) and len(drawn) == 3
    for browser in browsers:
        browser.close()


def test_the_joined_file_takes_its_pictures_from_the_files_of_the_parts(web, monkeypatch):  # noqa: F811
    """Encoding them again was most of the wait for a scanned book."""
    _, jobs = three_finished_parts(web)
    encoded, encode = [], figure_images._student_image
    monkeypatch.setattr(
        figure_images, "_student_image", lambda *args: encoded.append(1) or encode(*args)
    )
    figure_images.clear_cache()  # nobody has just looked at the parts
    taken = combine(web, jobs[0]).text
    assert "data:image/" in taken and encoded == []

    figure_images.clear_cache()
    with session_scope(web.ctx.factory) as session:  # as if the files had no record of them
        session.execute(delete(Blob).where(Blob.kind == "export"))
        session.execute(update(Job).values(pictures=None))
    assert combine(web, jobs[0]).text == taken and encoded


@pytest.mark.parametrize("step", [(combine_rules, "combined_html"), (exports, "make_file")])
def test_nothing_is_kept_of_a_part_deleted_while_the_file_is_made(web, monkeypatch, step):  # noqa: F811
    _, jobs = three_finished_parts(web)
    real = getattr(*step)

    def deleted_meanwhile(*args):
        with session_scope(web.ctx.factory) as session:
            retention.delete_jobs(session, [jobs[2].id])
        return real(*args)

    monkeypatch.setattr(*step, deleted_meanwhile)
    assert web.alice.get(f"/jobs/{jobs[0].id}/combine?format=epub").status_code == 409
    assert kept_files(web) == 0


def test_a_part_finished_while_the_others_are_joined_is_in_the_next_file(web, monkeypatch):  # noqa: F811
    _, jobs = three_finished_parts(web)

    def last_part(status) -> None:
        with session_scope(web.ctx.factory) as session:
            session.get(Job, jobs[2].id).status = status

    last_part(JobStatus.RUNNING)
    turn = combine_rules.drawing.turn
    monkeypatch.setattr(
        combine_rules.drawing, "turn", lambda *a, **k: (last_part(JobStatus.DONE), turn(*a, **k))[1]
    )
    asked = combine(web, jobs[0])
    assert asked.status_code == 200 and "p9-e0" not in ids_of(asked.text)
    assert "p9-e0" in ids_of(combine(web, jobs[0]).text)


# ----------------------------------------------------------------------------- the page


def test_the_combine_page_offers_the_ready_parts_and_says_what_it_leaves_out(web):  # noqa: F811
    _, jobs = three_finished_parts(web)
    with session_scope(web.ctx.factory) as session:
        row = session.get(Job, jobs[1].id)
        result = dict(row.result_json)
        result["fixes"] = [
            dict(f, status="needs_review", review="required") for f in result["fixes"]
        ]
        row.result_json = result
        row.open_decisions = len(result["fixes"])
        row = session.get(Job, jobs[2].id)  # a guessed language, in facts from before it was kept
        guessed = {"code": "lang_assumed", "message": "", "review": "none"}
        row.result_json = dict(row.result_json, notices=[guessed])
        row.state_facts = {k: v for k, v in row.state_facts.items() if k[:4] != "lang"}
    page = text_of(web.alice.get(f"/jobs/{jobs[0].id}/combine/parts").text)
    assert "Combine the 2 ready parts (leaves out 1)" in page
    asked = "The language of 1 part was assumed or could not be settled"
    assert asked in page and "Open the part for pages 9-12" in page
    with session_scope(web.ctx.factory) as session:  # stored again, so the facts say it
        row = session.get(Job, jobs[2].id)
        row.result_json = dict(row.result_json)
    assert asked in text_of(web.alice.get(f"/jobs/{jobs[0].id}/combine/parts").text)
