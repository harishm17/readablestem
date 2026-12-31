"""The web app with scanned and handwritten pages read from an image of the page (ADR 0007):
the upload that used to be refused, the outcome of the job, and the review screen's decisions
for the text, equation and table of such a page.

The conversion is the real pipeline's with the offline model client (`convert_pdf` on a
generated scan); the app runs on its fake converter, which returns that result.
"""

from __future__ import annotations

import io
from typing import cast

import pymupdf
import pytest
from PIL import Image

from fixtures.web.support import (
    ALICE,
    WebEnv,
    job_id_from,
    login,
    token,
    upload,
)
from image_page_support import NOTES_PAGE, scan_pdf
from readablestem.config import Settings
from readablestem.core.budget import JobBudget
from readablestem.core.types import DocumentResult, Kind, Status
from readablestem.models.base import VisionRequest
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import run
from readablestem.pipeline.assemble import CHECKER, IMAGE_PAGE_NOTE, say
from readablestem.web.db import Job, session_scope, upload_of
from readablestem.web.isolated_convert import convert_isolated
from readablestem.web.pdf_probe import ProbeRejected, inspect
from readablestem.web.worker import Worker
from steps_support import reader_client

# A page whose fourth line the reader says it could not read.
LEFT_OUT = (
    "<page_html><p>Speed is \\(v\\) over time.</p></page_html>"
    '<page_report>{"unreadable": [{"where": "box:100,300,900,340"}]}</page_report>'
)


def converted(pdf: bytes, page: str = NOTES_PAGE):
    settings = Settings(_env_file=None, feature_image_pages=True)  # type: ignore[call-arg]
    return run.convert_pdf(pdf, settings=settings, client=reader_client(page))


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path, feature_image_pages=True)
    pdf = scan_pdf()
    env.converter.output = converted(pdf)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.pdf = pdf
        env.job_id = job_id_from(upload(client, pdf))
        env.run_worker()
        yield env


def result(env) -> DocumentResult:
    return DocumentResult.model_validate(env.job(env.job_id).result_json)


def post(env, element_id: str, **fields):
    data = {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review")} | fields
    return env.browser.post(f"/jobs/{env.job_id}/review/{element_id}", data=data)


# ------------------------------------------------------------------------- the upload


def test_a_scan_is_refused_at_upload_unless_the_flag_is_on():
    pdf = scan_pdf()
    with pytest.raises(ProbeRejected) as refused:
        inspect(pdf, max_pages=10)
    assert refused.value.code == "scanned"
    assert inspect(pdf, max_pages=10, allow_image_pages=True)[0] == 1


# ------------------------------------------------------------------------ the review


def test_the_preview_has_the_notice_and_the_original_and_it_still_downloads(web):
    # Decisions are open, so the owner's preview is a draft, written for the person who
    # checks it: it says to check the page against the original.
    html = web.browser.get(f"/jobs/{web.job_id}/view").text
    assert say(IMAGE_PAGE_NOTE, CHECKER) in html
    assert "<summary>Show the original page 1</summary>" in html
    assert web.browser.get(f"/jobs/{web.job_id}/crops/p1-e0.png").status_code == 200


def test_every_decision_of_the_page_can_be_made_and_the_job_finishes(web):
    res = result(web)
    required = [f for f in res.fixes if f.review == "required" and f.pending]
    # the paragraph with a word the reader is not sure of; the equation and the table fail no check
    assert {f.kind for f in required} == {Kind.PARAGRAPH}
    for fix in required:
        assert post(web, fix.element_id, action="accept").status_code in (200, 303), fix.kind
    after = result(web)
    assert not any(f.pending for f in after.fixes)


def test_an_inline_equation_has_no_picture_so_keeping_one_is_not_offered_and_a_post_is_refused(web):
    """No picture is stored of an equation in a line of a page read whole. "Keep as picture" said
    that students see it, and left "(equation not converted)" in its place."""
    equations = [e for e in result(web).elements if e.kind is Kind.EQUATION]
    offered = {}
    for equation in equations:
        card = web.browser.get(f"/jobs/{web.job_id}/review?item={equation.id}").text
        offered[equation.display] = "Keep as picture" in card
    assert offered == {"inline": False, "block": True}
    inline = next(e for e in equations if e.display == "inline")
    refused = post(web, inline.id, action="reject")
    assert refused.status_code == 422 and "no picture of the original" in refused.text
    html = web.browser.get(f"/jobs/{web.job_id}/view").text
    assert f'<math display="inline" id="{inline.id}">' in html


def test_an_inline_equation_kept_as_a_picture_it_never_had_is_asked_about_again(web):
    """Until 0.5.42 "Keep as picture" was taken for it, and "Convert it again" carried the answer
    over: the equation stayed out of the student file."""
    inline = next(e for e in result(web).elements if e.display == "inline")
    assert post(web, inline.id, action="accept").status_code == 303
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, web.job_id)
        assert job is not None
        stored = result(web)
        fix = stored.fix_for(inline.id)
        assert fix is not None
        fix.status = Status.REJECTED  # what the button stored then
        job.result_json = stored.model_dump(mode="json") | {"pipeline_version": "0.0.1"}
    page = f"/jobs/{web.job_id}"
    web.browser.post(f"{page}/retry", data={"csrf_token": token(web.browser, page)})
    assert web.run_worker() == web.job_id
    again = result(web).fix_for(inline.id)
    assert again is not None and again.pending
    html = web.browser.get(f"{page}/view").text
    assert f'<math display="inline" id="{inline.id}">' in html


# ------------------------------------------------------- writing the reading left out


@pytest.fixture
def web_left_out(tmp_path):
    env = WebEnv(tmp_path, feature_image_pages=True)
    pdf = scan_pdf()
    env.converter.output = converted(pdf, LEFT_OUT)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        env.pdf = pdf
        env.job_id = job_id_from(upload(client, pdf))
        env.run_worker()
        yield env


def png_size(png: bytes) -> tuple[int, int]:
    return int.from_bytes(png[16:20], "big"), int.from_bytes(png[20:24], "big")


def left_out_fix(res: DocumentResult):
    return next(f for f in res.fixes if any(c.code == "omitted_region" for c in f.failed_checks))


def test_keeping_the_left_out_region_as_an_image_settles_it_and_says_so_in_the_student_file(
    web_left_out,
):
    fix = left_out_fix(result(web_left_out))
    base = f"/jobs/{web_left_out.job_id}"
    # The card shows the writing outlined among the lines around it, not the bare crop ...
    page = web_left_out.browser.get(f"{base}/review?item={fix.element_id}").text
    assert f"{base}/regions/{fix.element_id}.png" in page
    region = web_left_out.browser.get(f"{base}/regions/{fix.element_id}.png").content
    crop = web_left_out.browser.get(f"{base}/crops/{fix.element_id}.png").content
    assert png_size(region)[1] > png_size(crop)[1]
    # ... and the words typed for it are what students get in its place.
    saved = post(web_left_out, fix.element_id, action="edit", alt="Mass is 5 kg.")
    assert saved.status_code in (200, 303)
    html = web_left_out.browser.get(f"{base}/view").text
    assert 'alt="Mass is 5 kg."' in html and "not converted." not in html
    assert post(web_left_out, fix.element_id, action="reject", acknowledge="on").status_code in (
        200,
        303,
    )
    after = result(web_left_out).fix_for(fix.element_id)
    assert after is not None and after.status is Status.REJECTED and not after.pending
    html = web_left_out.browser.get(f"/jobs/{web_left_out.job_id}/view").text
    assert "Part of page 1, not converted." in html and "Not converted." in html


# ------------------------------------------------------------- pages that lie on their side

UPRIGHT = (612, 792)
MARK = (450, 120, 540, 210)  # a black square on each page, near its top right corner


def lying_scan(*turned: int) -> bytes:
    """A scan of a page for each entry, turned clockwise by that much when it was scanned."""
    out = pymupdf.open()
    for quarter in turned:
        with pymupdf.open() as drawn:
            sheet = drawn.new_page(width=UPRIGHT[0], height=UPRIGHT[1])
            for line in range(10):
                sheet.insert_text((72, 100 + 30 * line), f"Scanned line {line}", fontsize=14)
            sheet.draw_rect(MARK, fill=(0, 0, 0))
            sheet.set_rotation(quarter)
            picture = sheet.get_pixmap(dpi=120).tobytes("png")
            size = sheet.rect
        page = out.new_page(width=size.width, height=size.height)
        page.insert_image(page.rect, stream=picture)
    return out.tobytes(deflate=True)


def marked_where(png: bytes) -> tuple[bool, bool]:
    """Whether a picture is that of an upright page: its shape, and the square in its place."""
    image = Image.open(io.BytesIO(png)).convert("L")
    x, y = (MARK[0] + MARK[2]) / 2 / UPRIGHT[0], (MARK[1] + MARK[3]) / 2 / UPRIGHT[1]
    dark = cast(int, image.getpixel((int(x * image.width), int(y * image.height)))) < 60
    return image.height > image.width, dark


def turning_client(tops: list[str] | None, budget: JobBudget | None = None) -> FakeVisionClient:
    """The reader sees a figure where the square of an upright page is. `tops`: which way is up on
    each page (None: that question is refused)."""

    def read(request: VisionRequest) -> str:
        width, height = Image.open(io.BytesIO(request.images[0])).size
        x, y = width / UPRIGHT[0], height / UPRIGHT[1]
        box = ",".join(f"{side * by:.0f}" for side, by in zip(MARK, (x, y, x, y), strict=True))
        return (
            f'<page_html><p>Some words.</p><figure data-role="diagram" data-src="box:{box}">'
            '<p class="summary">A black square.</p></figure></page_html>'
            "<page_report>{}</page_report>"
        )

    said = None if tops is None else [{"picture": n, "top": t} for n, t in enumerate(tops, 1)]
    return FakeVisionClient(
        defaults={"page_turn": None if said is None else {"pages": said}},
        text_responders={"page_reader": read},
        budget=budget,
    )


def test_scanned_pages_that_lie_wrong_are_turned_for_the_reader_the_crops_and_the_review(tmp_path):
    """Through the conversion's own process and the store: the picture the reader is sent, the
    figure cut from the page, the page on the review screen and the kept file are all upright,
    and the question is part of what the job cost."""
    env = WebEnv(tmp_path, feature_image_pages=True)
    clients: list[FakeVisionClient] = []

    def client_for(_settings, budget):
        clients.append(turning_client(["right", "bottom", "left", "top"], budget))
        return clients[-1]

    with env.running() as browser:
        env.allow(ALICE)
        login(browser, ALICE)
        job_id = job_id_from(upload(browser, lying_scan(90, 180, 270, 0)))
        worker = Worker(
            env.settings,
            env.ctx.factory,
            converter=convert_isolated,
            client_factory=client_for,
            free_memory=lambda: 10**12,
        )
        worker.run_once()
        job = env.job(job_id)
        assert job.status == "done"
        read = [r for r in clients[0].requests if r.step == "page_reader"]
        assert [marked_where(r.images[0]) for r in read] == [(True, True)] * 4
        stored = DocumentResult.model_validate(job.result_json)
        assert set(stored.page_sizes.values()) == {(612.0, 792.0)}
        figures = [f.element_id for f in stored.fixes if f.figure is not None]
        assert len(figures) == 4
        for figure in figures:
            crop = browser.get(f"/jobs/{job_id}/crops/{figure}.png").content
            shades = Image.open(io.BytesIO(crop)).convert("L")
            assert sum(shades.histogram()[:60]) > 0.5 * shades.width * shades.height
        for number in range(1, 5):
            shown = browser.get(f"/jobs/{job_id}/pages/{number}.png")
            assert shown.status_code == 200 and marked_where(shown.content) == (True, True)
        assert job.model_calls == len(clients[0].requests) == stored.stats.model_calls
        with session_scope(env.ctx.factory) as session:
            kept = upload_of(session, job_id)
    assert kept is not None
    with pymupdf.open(stream=kept) as doc:
        assert [page.rotation for page in doc] == [270, 180, 90, 0]


def test_a_page_nobody_can_say_the_way_up_of_is_read_as_it_lies():
    settings = Settings(_env_file=None, feature_image_pages=True)  # type: ignore[call-arg]
    pdf = lying_scan(90)
    unsure, refused = (
        run.convert_pdf(pdf, settings=settings, client=turning_client(tops))
        for tops in (["unsure"], None)
    )
    for output in (unsure, refused):
        assert output.turned_pdf is None and output.result.page_sizes == {0: (792.0, 612.0)}
        assert output.result.stopped_by is None and "Some words." in output.result.html
    assert unsure.result.notices == refused.result.notices
    assert not [n for n in unsure.result.notices if "turn" in n.code]
