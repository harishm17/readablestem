"""Page images for the review screen: rendered on demand from the stored upload, in the
upload probe's child process, never stored.

- the routes (`/jobs/{id}/pages/{n}.png`, `/jobs/{id}/regions/{element_id}.png`,
  `/jobs/{id}/review/marks.css`): owner only (404 for anyone else, admins included), 404
  once the job is past its retention time or deleted, `Cache-Control: private, no-store`,
  a 503 (and a content-free log line) when the child fails, and the review screen still
  works when it does; a render slot is taken before the upload is loaded, and one user's
  burst is refused at once (429) beyond four renders in progress (MAX_RENDERS_PER_USER);
- the child (`web.pdf_probe render | sizes`): sizes, caps, the outline of a flagged
  symbol, a heading's band snapped to whole lines and words, and a clean failure on bad
  input.
"""

from __future__ import annotations

import hashlib
import re
import struct
import time

import pymupdf
import pytest
from sqlalchemy import select

from fixtures.web.review_doc import PAGE, review_output, review_pdf
from fixtures.web.support import ALICE, BOB, WebEnv, job_id_from, login, upload
from readablestem.ops import retention
from readablestem.web import ahead, page_images, pdf_probe
from readablestem.web.db import Job, User, session_scope


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    env.converter.output = review_output()
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.browser = client
        env.job_id = job_id_from(upload(client, review_pdf()))
        env.run_worker()
        yield env


def png_size(png: bytes) -> tuple[int, int]:
    assert png.startswith(pdf_probe.PNG_MAGIC)
    width, height = struct.unpack(">II", png[16:24])
    return width, height


def urls(env) -> list[str]:
    base = f"/jobs/{env.job_id}"
    return [
        f"{base}/pages/1.png",
        f"{base}/pages/2.png",
        f"{base}/regions/p1-e2.png",
        f"{base}/regions/p1-e3.png",
        f"{base}/regions/p1-e6.png",
        f"{base}/review/marks.css?page=1",
    ]


# --------------------------------------------------------------------------- routes


def test_page_and_region_images_are_rendered_for_the_owner_and_never_cached(web):
    for url in urls(web):
        response = web.browser.get(url)
        assert response.status_code == 200, url
        # The marks are asked again each time and answered 304 when nothing changed.
        control = "private, no-cache" if "marks.css" in url else "private, no-store"
        assert response.headers["cache-control"] == control, url
        if url.endswith(".png"):
            assert response.headers["content-type"] == "image/png"
    page = web.browser.get(f"/jobs/{web.job_id}/pages/1.png").content
    # 144 dpi: a Letter page is 1224 x 1584 px.
    assert png_size(page) == (round(PAGE[0] * page_images.PAGE_ZOOM),
                              round(PAGE[1] * page_images.PAGE_ZOOM))  # fmt: skip
    region = web.browser.get(f"/jobs/{web.job_id}/regions/p1-e2.png").content
    width, height = png_size(region)
    assert width > height  # the omega with the words on each side


def test_nobody_else_gets_the_images(web):
    bob = web.client()
    login(bob, BOB)
    tag = web.browser.get(urls(web)[-1]).headers["etag"]  # the owner's stylesheet tag
    for url in urls(web):
        assert bob.get(url).status_code == 404, url
        assert bob.get(url, headers={"If-None-Match": tag}).status_code == 404, url
    assert bob.get(f"/jobs/{web.job_id}/review").status_code == 404


def test_a_busy_instance_answers_503_instead_of_queueing_renders(web, monkeypatch):
    gate = page_images.RenderGate(total=1, per_user=2, wait_s=0.01)
    monkeypatch.setattr(page_images, "GATE", gate)
    with gate.slot("someone-else"):  # another render holds the only slot
        response = web.browser.get(f"/jobs/{web.job_id}/pages/1.png")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert web.browser.get(f"/jobs/{web.job_id}/pages/1.png").status_code == 200


# --------------------------------------------------------------------------- the child


def test_the_child_caps_the_image_size():
    png = pdf_probe.render(review_pdf(), page=0, zoom=50, max_side=99999)
    assert max(png_size(png)) <= pdf_probe.RENDER_MAX_SIDE_PX


def _band_pdf() -> bytes:
    """A box title, a heading under it, and a paragraph of several lines after it."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 100), "Teacher Support", fontname="hebo", fontsize=14)
    page.insert_text((72, 124), "Teacher Support", fontname="hebo", fontsize=10.5)
    css = "p { font-family: serif; font-size: 11pt; margin: 0; }"
    words = " ".join(f"word{i}" for i in range(80))
    page.insert_htmlbox(pymupdf.Rect(72, 132, 540, 220), f"<p>{words}</p>", css=css)
    data = doc.tobytes()
    doc.close()
    return data


def test_a_headings_band_shows_whole_lines_and_whole_words():
    """The band round a heading used to slice the line above (the box title) and the last
    line, and to stop mid-word on the right. Snapped, every line is in or out whole, and
    every word the right edge crosses is painted over."""
    doc = pymupdf.open(stream=_band_pdf(), filetype="pdf")
    page = doc[0]
    heading = page.search_for("Teacher Support")[1]
    # band_clip's shape: 1.6 font sizes above, 3 below, about half the page wide.
    area = pymupdf.Rect(heading.x0 - 15, heading.y0 - 16.8, 72 + 0.55 * 612, heading.y1 + 31.5)
    snapped, hidden = pdf_probe.snap_band(page, area, heading)
    for rect in pdf_probe._ink_lines(page):
        inside = snapped.y0 <= rect.y0 and rect.y1 <= snapped.y1
        outside = rect.y1 <= snapped.y0 or rect.y0 >= snapped.y1
        assert inside or outside, (rect, snapped)  # no slice of a line
    title = min(pdf_probe._ink_lines(page), key=lambda r: r.y0)
    assert snapped.y0 <= title.y0 < area.y0 < title.y1  # the box title: cut before, whole now
    crossing = [
        pymupdf.Rect(w[:4])
        for w in page.get_text("words")
        if w[0] < snapped.x1 < w[2] and w[3] > snapped.y0 and w[1] < snapped.y1
    ]
    assert crossing, "the test's band should cut words on the right"
    assert len(hidden) == len(crossing)
    for word, cover in zip(
        sorted(crossing, key=lambda r: r.y0), sorted(hidden, key=lambda r: r.y0), strict=True
    ):
        assert cover.contains(pymupdf.Rect(max(word.x0, snapped.x0), word.y0, word.x1, word.y1))
    doc.close()
    # Rendered with --snap the child paints them over: the image differs from the plain one.
    clip = (area.x0, area.y0, area.x1, area.y1)
    plain = pdf_probe.render(_band_pdf(), page=0, zoom=2, max_side=1600, clip=clip)
    snapped_png = pdf_probe.render(_band_pdf(), page=0, zoom=2, max_side=1600, clip=clip, snap=True)
    assert plain != snapped_png


def _user_id(env, email: str) -> str:
    from sqlalchemy import select

    from readablestem.web.db import User

    with session_scope(env.ctx.factory) as session:
        user_id = session.scalar(select(User.id).where(User.email == email))
    assert user_id is not None
    return user_id


def test_one_user_cannot_tie_up_the_renders_and_waits_hold_no_pdf(web, monkeypatch):
    """A burst of image requests from one signed-in user: beyond two renders in
    progress each is refused at once (429), before the upload is loaded, so no thread
    waits holding a copy of the PDF. Someone else is not held up."""
    from readablestem.web.routes import split

    gate = page_images.RenderGate(total=4, per_user=2, wait_s=5.0)
    monkeypatch.setattr(page_images, "GATE", gate)
    loads = []
    real_upload = split._upload

    def counted_upload(*args, **kwargs):
        loads.append(1)
        return real_upload(*args, **kwargs)

    monkeypatch.setattr(split, "_upload", counted_upload)
    alice = _user_id(web, ALICE)
    with gate.slot(alice), gate.slot(alice):  # two of hers are rendering
        for url in urls(web)[:5]:
            response = web.browser.get(url)
            assert response.status_code == 429, url
            assert response.headers["retry-after"] == "2"
            assert response.headers["cache-control"] == "private, no-store"
        assert loads == []  # refused before loading the upload
        bob = web.client()
        login(bob, BOB)
        own = job_id_from(upload(bob, review_pdf()))
        web.run_worker()
        assert bob.get(f"/jobs/{own}/pages/1.png").status_code == 200
    assert web.browser.get(f"/jobs/{web.job_id}/pages/1.png").status_code == 200


def test_a_picture_asked_for_again_is_not_drawn_again_and_goes_with_its_job(web, monkeypatch):
    drawn = []
    real = page_images._child
    monkeypatch.setattr(page_images, "_child", lambda *a: (drawn.append(a[0]), real(*a))[1])
    empty = page_images.RenderCache(page_images.CACHE_BYTES)  # holds this test's pictures only
    monkeypatch.setattr(page_images, "CACHE", empty)
    base = f"/jobs/{web.job_id}"
    pictures = [f"{base}/pages/1.png", f"{base}/regions/p1-e2.png"]
    first = [web.browser.get(url) for url in pictures]
    again = [web.browser.get(url) for url in pictures]
    assert len(drawn) == 2
    for before, after in zip(first, again, strict=True):
        assert after.content == before.content
        assert after.headers["cache-control"] == "private, no-store"
    assert page_images.CACHE.size()[0] == 2

    bob = web.client()
    login(bob, BOB)
    assert [bob.get(url).status_code for url in pictures] == [
        404,
        404,
    ]  # the cache is behind the access check

    with session_scope(web.ctx.factory) as session:
        retention.delete_jobs(session, [web.job_id])
    assert page_images.CACHE.size() == (0, 0)
    # A render that was still running when the job went keeps nothing either.
    page_images.CACHE.put(web.job_id, "upload", ("render", "0"), first[0].content)
    assert page_images.CACHE.size() == (0, 0)


def test_the_next_question_opens_with_its_pictures_drawn_and_no_request_waits_for_them(
    web, monkeypatch
):
    drawn = []
    real = page_images._child
    monkeypatch.setattr(
        page_images, "_child", lambda *a: (time.sleep(0.2), drawn.append(a[0]), real(*a))[2]
    )
    monkeypatch.setattr(page_images, "CACHE", page_images.RenderCache(page_images.CACHE_BYTES))
    monkeypatch.setattr(ahead, "PAUSE_S", 0.05)
    ahead.forget()  # who reviewed in the tests before
    screen = f"/jobs/{web.job_id}/review?item="

    def settled() -> int:
        """How many pictures were drawn, once nothing more is wanted."""
        ends = time.monotonic() + 20
        while ahead._WANTED and time.monotonic() < ends:
            time.sleep(0.02)
        assert not ahead._WANTED
        return len(drawn)

    with page_images.render_slot("someone-else"):  # a request is drawing: nothing starts
        web.browser.get(screen + "p1-e6")  # the figure; after it, three copies of a heading
        time.sleep(0.5)
        assert drawn == []
    assert settled() == 4  # each copy, and the page
    following = web.browser.get(screen + "hg-p1-e3").text
    pictures = set(re.findall(r'<img[^>]* src="(/jobs/[^"]+/(?:pages|regions)/[^"]+)"', following))
    assert len(pictures) == 4
    assert {web.browser.get(url).status_code for url in pictures} == {200}
    before = settled()  # with those of the equation, the question after the headings

    # Asked for while it is being drawn: the request waits for that drawing.
    page_images.CACHE.drop_job(web.job_id)
    web.browser.get(screen + "p1-e6")
    ends = time.monotonic() + 20
    while len(drawn) == before and time.monotonic() < ends:
        time.sleep(0.01)
    assert web.browser.get(f"/jobs/{web.job_id}/regions/p1-e3.png").status_code == 200
    assert settled() == before + 4

    def hand_to(email):
        with session_scope(web.ctx.factory) as session:
            owner = session.scalar(select(User.id).where(User.email == email))
            session.get(Job, web.job_id).user_id = owner

    def delete():
        with session_scope(web.ctx.factory) as session:
            retention.delete_jobs(session, [web.job_id])

    # Meanwhile the document is no longer this person's, or is deleted: nothing is drawn or kept.
    # Nor is anything while a fourth person reviews.
    others = {email: web.client() for email in (BOB, "carol@example.org", "dan@example.org")}
    for email, browser in others.items():
        web.allow(email)
        login(browser, email)
    ahead.forget()
    for change in (lambda: hand_to(BOB), "a fourth person", delete):
        page_images.CACHE.drop_job(web.job_id)
        hand_to(ALICE)
        with page_images.render_slot("someone-else"):
            assert web.browser.get(screen + "p1-e6").status_code == 200
            if callable(change):
                change()
            else:
                for email, browser in others.items():
                    hand_to(email)
                    assert browser.get(screen + "p1-e6").status_code == 200
        assert settled() == before + 4
        assert page_images.CACHE.size() == (0, 0)
        ahead.forget()


def test_a_region_that_cannot_be_drawn_costs_no_other_region_its_picture(monkeypatch, tmp_path):
    """The regions of a file that a revised upload is compared by are drawn by one child: each
    is the picture `render_region` makes, and one the child dies on, or takes too long over, is
    the only one without."""
    pdf, box = review_pdf(), (72.0, 72.0, 300.0, 200.0)
    size = {"zoom": 1.5, "max_side": 2400}
    looks = page_images.region_looks(pdf, [(0, None), (99, None), (0, box), (1, None)], **size)
    first, region, second = (
        hashlib.sha256(page_images.render_region(pdf, page, clip=clip, **size)).hexdigest()
        for page, clip in ((0, None), (0, box), (1, None))
    )
    assert list(looks) == [first, None, region, second]

    child = tmp_path / "child.sh"
    child.write_text(
        "#!/bin/sh\nshift 5; cat > /dev/null\n"
        'for page; do case "$page" in 2) exit 3;; 4) exec sleep 60;; esac\n'
        'printf "%064d\\n" "$page"; done\n'
    )
    child.chmod(0o755)
    monkeypatch.setattr(page_images.sys, "executable", str(child))
    monkeypatch.setattr(page_images, "RENDER_TIMEOUT_S", 2.0)
    looks = page_images.region_looks(pdf, [(page, None) for page in range(6)], **size)
    assert list(looks) == [f"{0:064}", f"{1:064}", None, f"{3:064}", None, f"{5:064}"]
