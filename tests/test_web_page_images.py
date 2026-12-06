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

import struct

import pymupdf
import pytest

from fixtures.web.review_doc import PAGE, review_output, review_pdf
from fixtures.web.support import ALICE, BOB, WebEnv, job_id_from, login, upload
from readablestem.web import page_images, pdf_probe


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
