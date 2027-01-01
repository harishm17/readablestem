"""T3-3: a file over the page or size limit is kept, and the person chooses which pages to
convert, in parts that each fit; heavy pictures can be shrunk first.

Nothing is converted or counted when the file is put aside; each part is cut out in a child
process, checked like an upload, held to the quota and the caps, and queued as a document of
its own. The rest of the file stays so it can be chosen later.
"""

from __future__ import annotations

import os
import re
import threading
import zlib
from html import unescape

import pymupdf
import pytest
from sqlalchemy import event, func, select
from sqlalchemy.orm import undefer

from fixtures.web.support import ALICE, BOB, WebEnv, login, make_pdf, token
from readablestem.web import pending
from readablestem.web.db import Blob, Job, PendingUpload, QuotaDay, session_scope
from readablestem.web.page_images import RenderCache
from readablestem.web.routes import parts as parts_routes
from readablestem.web.uploads import ExtractFailed, UploadGate, extract_part_isolated


def text_of(html: str) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", html)))


@pytest.fixture
def web(tmp_path):
    # A conversion takes 5 pages and 1 MB; a file up to 40 pages and 5 MB is kept.
    env = WebEnv(
        tmp_path,
        max_large_upload_mb=5,
        max_source_pages=40,
        per_user_daily_page_quota=40,
    )
    with env.running() as client:
        env.allow(ALICE)
        env.allow(BOB)
        login(client, ALICE)
        env.alice = client
        env.bob = env.client()
        login(env.bob, BOB)
        yield env
        env.bob.close()


def heavy_pdf(pages: int = 3, megabytes: float = 1.5) -> bytes:
    """A few pages, each with a picture of random noise that does not compress, and what matplotlib
    draws a plot with: a letter in a Type 3 font, and a marker that takes the page's colour, red."""
    doc = pymupdf.open()
    glyph, font, marker, label = (doc.get_new_xref() for _ in range(4))
    doc.update_object(glyph, "<<>>")
    doc.update_stream(glyph, b"600 0 0 0 500 700 d1 0 0 500 700 re f")
    doc.update_object(
        font,
        "<< /Type /Font /Subtype /Type3 /FontMatrix [.001 0 0 .001 0 0] /FontBBox [0 0 500 700]"
        " /FirstChar 97 /LastChar 97 /Widths [600] /Encoding << /Differences [97 /a] >>"
        f" /CharProcs << /a {glyph} 0 R >> >>",
    )
    doc.update_object(marker, "<< /Type /XObject /Subtype /Form /BBox [0 0 100 100] >>")
    doc.update_stream(marker, b"0 0 100 100 re f")
    doc.update_object(label, "<<>>")
    doc.update_stream(label, b"BT /T3 12 Tf 72 100 Td (a) Tj ET q 1 0 0 rg /M Do Q")
    side = int((megabytes * 1_000_000 / pages / 3) ** 0.5)
    for n in range(pages):
        page = doc.new_page()
        page.insert_text((72, 72), f"Heavy page {n + 1}")
        pix = pymupdf.Pixmap(pymupdf.csRGB, side, side, os.urandom(side * side * 3), False)
        page.insert_image(pymupdf.Rect(72, 100, 272, 300), pixmap=pix)
        resources = int(doc.xref_get_key(page.xref, "Resources")[1].split()[0])
        doc.xref_set_key(resources, "Font/T3", f"{font} 0 R")
        doc.xref_set_key(resources, "XObject/M", f"{marker} 0 R")
        contents = " ".join(f"{x} 0 R" for x in [*page.get_contents(), label])
        doc.xref_set_key(page.xref, "Contents", f"[{contents}]")
    data = doc.tobytes(deflate=True)
    doc.close()
    return data


def post_file(client, name: str, data: bytes, **fields):
    return client.post(
        "/jobs",
        data={"csrf_token": token(client)} | fields,
        files={"pdf": (name, data, "application/pdf")},
    )


def keep_big(web, pages: int = 12, name: str = "chapter2.pdf") -> str:
    response = post_file(web.alice, name, make_pdf(pages))
    assert response.status_code == 303, response.text[:300]
    location = response.headers["location"]
    assert location.startswith("/uploads/"), location
    return location.rsplit("/", 1)[-1]


def jobs_of(env) -> list[Job]:
    with session_scope(env.ctx.factory) as session:
        rows = list(session.scalars(select(Job).order_by(Job.created_at, Job.id)))
        session.expunge_all()
        return rows


def pending_rows(env) -> list[PendingUpload]:
    with session_scope(env.ctx.factory) as session:
        rows = list(session.scalars(select(PendingUpload).options(undefer(PendingUpload.content))))
        session.expunge_all()
        return rows


def pages_used(env) -> int:
    with session_scope(env.ctx.factory) as session:
        return int(session.scalar(select(func.coalesce(func.sum(QuotaDay.pages), 0))) or 0)


def choose(web, upload_id: str, parts: str, client=None, **fields):
    client = client or web.alice
    page = f"/uploads/{upload_id}"
    return client.post(page, data={"csrf_token": token(client, page), "parts": parts} | fields)


# --------------------------------------------------------------------------- keeping the file


def test_a_file_over_the_page_limit_is_kept_not_turned_away_and_costs_nothing(web):
    upload_id = keep_big(web, 12)
    assert jobs_of(web) == [] and pages_used(web) == 0
    [row] = pending_rows(web)
    assert (row.id, row.pages, row.filename) == (upload_id, 12, "chapter2.pdf")
    assert row.done_pages == [] and row.user_id and bytes(row.content).startswith(b"%PDF")


def test_a_file_over_the_hard_limits_is_still_refused_with_the_reason(web):
    too_many = post_file(web.alice, "huge.pdf", make_pdf(41))
    assert too_many.status_code == 422
    assert "huge.pdf has 41 pages; one file is up to 40 pages" in text_of(too_many.text)
    too_big = post_file(web.alice, "big.pdf", make_pdf(1) + b"\0" * 5_300_000)
    assert too_big.status_code == 413 and "larger than 5 MB" in text_of(too_big.text)
    assert pending_rows(web) == [] and jobs_of(web) == []


# --------------------------------------------------------------------------- converting parts


def test_the_suggested_parts_become_documents_that_hold_the_right_pages(web):
    upload_id = keep_big(web, 12)
    response = choose(web, upload_id, "1-4\n5-8\n9-12")
    assert response.status_code == 303 and response.headers["location"] == "/app"
    jobs = jobs_of(web)
    assert [j.part_label for j in jobs] == ["1-4", "5-8", "9-12"]
    assert [j.filename for j in jobs] == [
        "chapter2 (pages 1-4).pdf",
        "chapter2 (pages 5-8).pdf",
        "chapter2 (pages 9-12).pdf",
    ]
    assert {j.part_group for j in jobs} == {upload_id} and {j.page_count for j in jobs} == {4}
    assert pages_used(web) == 12  # the pages of the parts, once
    with session_scope(web.ctx.factory) as session:
        for job, first in zip(
            jobs, ("Kinematics page 1", "Kinematics page 5", "Kinematics page 9"), strict=True
        ):
            data = session.scalar(
                select(Blob.content).where(Blob.job_id == job.id, Blob.kind == "upload")
            )
            doc = pymupdf.open(stream=data, filetype="pdf")
            assert doc.page_count == 4 and doc[0].get_text().strip() == first
    assert pending_rows(web) == []  # every page was sent: the waiting copy is deleted
    assert "3 parts are converting" in text_of(web.alice.get("/app").text)


@pytest.mark.parametrize(
    ("checks", "free", "shrink", "at_once"),
    [(6, 10**12, "", 5), (6, 5_000_000_000, "", 2), (3, 10**12, "", 1), (6, 10**12, "on", 1)],
)
def test_parts_are_cut_side_by_side_where_processors_and_memory_are_free(
    web, monkeypatch, checks, free, shrink, at_once
):
    """They start in order all the same, a part that failed only beside others is cut again
    alone, and nothing is cut that today's pages (40) do not cover. Parts whose pictures are
    shrunk hold a place for long, so they are cut one after another."""
    web.ctx.uploads = UploadGate(limit=3, checks=checks, free_memory=lambda: free)
    running, most, patience, cut, lock = 0, 0, 20.0, [], threading.Condition()

    def extract(data, pages, **kwargs):
        nonlocal running, most, patience
        with lock:
            cut.append(pages[0])
            running, most = running + 1, max(most, running + 1)
            lock.notify_all()
            patience = 20.0 if lock.wait_for(lambda: most >= at_once, patience) else 0.0
            beside = running > 1
        try:
            if beside and pages[0] == 5:
                raise ExtractFailed
            return extract_part_isolated(data, pages, **kwargs)
        finally:
            with lock:
                running -= 1

    monkeypatch.setattr(parts_routes, "extract_part_isolated", extract)
    for name in ("one.pdf", "two.pdf"):
        post_file(web.alice, name, make_pdf(5))
    ranges = "\n".join(f"{n}-{n + 4}" for n in range(1, 40, 5))
    response = choose(web, keep_big(web, 40), ranges, shrink=shrink)
    assert "Part 7 (pages 31-35) has 5 pages, but you have 0" in text_of(response.text)
    labels = ["1-5", "6-10", "11-15", "16-20", "21-25", "26-30"]
    assert [j.part_label for j in jobs_of(web)[2:]] == labels
    assert most == at_once and 35 not in cut


def test_a_page_cannot_be_converted_twice(web):
    upload_id = keep_big(web, 12)
    choose(web, upload_id, "1-4")
    response = choose(web, upload_id, "3-6")
    assert response.status_code == 400 and "Page 3 was already converted" in text_of(response.text)
    assert len(jobs_of(web)) == 1


def test_a_press_that_takes_too_long_starts_what_it_checked_and_keeps_the_rest(web, monkeypatch):
    """The host closes a request that is silent for five minutes."""
    monkeypatch.setattr(parts_routes, "INSPECT_BUDGET_S", 0.0)
    upload_id = keep_big(web, 12)
    response = choose(web, upload_id, "1-4\n5-8")
    assert response.status_code == 422 and "Part 2 (pages 5-8) was not started" in response.text
    assert [j.part_label for j in jobs_of(web)] == ["1-4"]
    choose(web, upload_id, "5-8")
    assert [j.part_label for j in jobs_of(web)] == ["1-4", "5-8"]


# --------------------------------------------------------------------------- shrinking


def test_shrinking_pictures_makes_a_part_small_enough_and_keeps_its_text_and_colours(web):
    data = heavy_pdf(3, 3.0)  # 3 MB over a 1 MB limit: two of its pages are 2 MB
    upload_id = post_file(web.alice, "scans.pdf", data).headers["location"].rsplit("/", 1)[-1]
    plain = choose(web, upload_id, "1-2")
    assert plain.status_code == 413
    assert re.search(r"is \d\.\d MB, over the 1 MB limit", text_of(plain.text))
    assert "Shrink large pictures first" in text_of(plain.text)
    assert jobs_of(web) == [] and pages_used(web) == 0
    shrunk = choose(web, upload_id, "1-2", shrink="on")
    assert shrunk.status_code == 303, text_of(shrunk.text)[:300]
    [job] = jobs_of(web)
    with session_scope(web.ctx.factory) as session:
        stored = session.scalar(
            select(Blob.content).where(Blob.job_id == job.id, Blob.kind == "upload")
        )
    assert len(stored) < 1_000_000 < len(data)
    doc = pymupdf.open(stream=stored, filetype="pdf")
    assert [p.get_text().split() for p in doc] == [["Heavy", "page", n, "a"] for n in "12"]
    assert doc[0].get_pixmap().pixel(10, 780) == (255, 0, 0)
    # still over the limit: they are made smaller once more, not refused (well over it: the random
    # id in the file takes a few bytes more or less each time)
    again = extract_part_isolated(data, [0, 1], shrink=True, max_bytes=len(stored) // 2)
    assert len(again) < 0.8 * len(stored)


def test_shrinking_keeps_the_colours_of_a_jpeg_and_a_picture_used_as_a_mask():
    """The JPEG says that its numbers are RGB in a list beside its filters. The gray picture is
    drawn small, and is the soft mask of a large one too."""
    upper, lower = bytes([30, 200, 90] * 80_000), os.urandom(240_000)  # noise: worth shrinking
    green = pymupdf.Pixmap(pymupdf.csRGB, 400, 400, upper + lower, False)
    gray = bytes([255] * 200 + [0] * 200) * 400
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=300)
    jpeg, mask, masked, content = (doc.get_new_xref() for _ in range(4))
    picture = "/Type /XObject /Subtype /Image /Width 400 /Height 400 /BitsPerComponent 8"
    for xref, more, data in (
        (jpeg, "/ColorSpace /DeviceRGB", zlib.compress(green.tobytes("jpeg"))),
        (mask, "/ColorSpace /DeviceGray", zlib.compress(gray, 0)),
        (masked, f"/ColorSpace /DeviceGray /SMask {mask} 0 R", zlib.compress(bytes(160_000), 0)),
    ):
        doc.update_object(xref, f"<< {picture} {more} >>")
        doc.update_stream(xref, data, compress=False)
        doc.xref_set_key(xref, "Filter", "/FlateDecode")
    doc.xref_set_key(jpeg, "Filter", "[/FlateDecode /DCTDecode]")
    doc.xref_set_key(jpeg, "DecodeParms", "[null << /ColorTransform 0 >>]")
    doc.update_object(content, "<<>>")
    doc.update_stream(
        content,
        b"q 100 0 0 100 0 0 cm /J Do Q q 2 0 0 2 290 290 cm /S Do Q q 100 0 0 100 150 0 cm /B Do Q",
    )
    names = f"/J {jpeg} 0 R /S {mask} 0 R /B {masked} 0 R"
    doc.xref_set_key(page.xref, "Resources", f"<< /XObject << {names} >> >>")
    doc.xref_set_key(page.xref, "Contents", f"{content} 0 R")
    plain, shrunk = (
        pymupdf.open(stream=extract_part_isolated(doc.tobytes(), [0], shrink=shrink))[0]
        for shrink in (False, True)
    )
    assert {i[2] for i in plain.get_images()} == {400} != {i[2] for i in shrunk.get_images()}
    for x in (50, 190, 210):  # the JPEG, and both sides of the mask's edge
        before, after = (p.get_pixmap().pixel(x, 225) for p in (plain, shrunk))
        assert max(abs(a - b) for a, b in zip(before, after, strict=True)) <= 4


# --------------------------------------------------------------------------- access, retention


def test_discarding_asks_first_and_then_deletes_the_copy(web):
    upload_id = keep_big(web, 12)
    first = web.alice.post(
        f"/uploads/{upload_id}/delete",
        data={"csrf_token": token(web.alice, f"/uploads/{upload_id}")},
    )
    assert first.status_code == 200 and "Discard “chapter2.pdf”?" in first.text
    assert len(pending_rows(web)) == 1
    done = web.alice.post(
        f"/uploads/{upload_id}/delete",
        data={"csrf_token": token(web.alice, f"/uploads/{upload_id}"), "confirm": "yes"},
    )
    assert done.status_code == 303 and pending_rows(web) == []
    assert web.alice.get(f"/uploads/{upload_id}").status_code == 404


def test_the_preview_is_a_fragment_for_the_typed_text_and_only_the_owners(web):
    upload_id = keep_big(web)
    url = f"/uploads/{upload_id}/preview"
    hx = {"HX-Request": "true"}
    fragment = web.alice.get(url, params={"parts": "1-2\n3-6"}, headers=hx)
    assert fragment.status_code == 200 and "<html" not in fragment.text
    assert "All 2 parts (6 pages) start now." in text_of(fragment.text)
    assert "Part 2: pages 3 to 6 (4 pages)" in text_of(fragment.text)
    empty = web.alice.get(url, params={"parts": ""}, headers=hx)
    assert "No parts yet." in text_of(empty.text)
    # Someone else's file answers as a missing one (htmx is told to reload).
    other = web.bob.get(url, params={"parts": "1"}, headers=hx)
    assert other.status_code == 404


def test_only_what_cuts_or_reads_the_file_loads_its_bytes(web, monkeypatch):
    """The waiting file is up to 100 MB: My documents, the preview made while the person types and
    the discard question once loaded all of it to show its name and pages, and the page itself
    each time it was opened."""
    kept = RenderCache(1024 * 1024)
    monkeypatch.setattr(pending, "OUTLINES", kept)
    book = pymupdf.open("pdf", make_pdf(12))
    book.set_toc([[1, "One", 1], [1, "Two", 4], [1, "Three", 9]])
    page = post_file(web.alice, "book.pdf", book.tobytes()).headers["location"]
    form = {"csrf_token": token(web.alice)}
    loads = 0

    @event.listens_for(web.ctx.engine, "before_cursor_execute")
    def count(_conn, _cursor, statement, *_rest) -> None:
        nonlocal loads
        loads += statement.startswith("SELECT") and "pending_uploads.content" in statement

    def loaded(response, status: int = 200) -> int:
        nonlocal loads
        assert response.status_code == status, response.text[:300]
        seen, loads = loads, 0
        return seen

    hx = {"HX-Request": "true"}
    assert loaded(web.alice.get("/app")) == 0
    assert loaded(web.alice.get(f"{page}/preview", params={"parts": "1-2"}, headers=hx)) == 0
    assert loaded(web.alice.post(f"{page}/delete", data=form)) == 0
    # The page itself reads the file's outline the first time, and a part is cut out of the file.
    parts = ">1-3\n4-8\n9-12</textarea>"  # each ends where a chapter does
    monkeypatch.setattr(parts_routes, "outline_starts_isolated", lambda data: None)
    failed = web.alice.get(page)
    assert loaded(failed) == 1 and parts not in failed.text
    monkeypatch.undo()
    monkeypatch.setattr(pending, "OUTLINES", kept)
    first = web.alice.get(page)  # a reading that failed is not kept
    assert loaded(first) == 1 and parts in first.text
    again = web.alice.get(page)
    assert loaded(again) == 0 and parts in again.text
    assert loaded(web.bob.get(page), 404) == 0
    assert loaded(web.alice.post(page, data=form | {"parts": "1-4"}), 303) == 1
    assert kept.size()[0] == 1
    assert loaded(web.alice.post(f"{page}/delete", data=form | {"confirm": "yes"}), 303) == 0
    assert pending_rows(web) == [] and kept.size() == (0, 0)


def test_the_pages_of_a_small_kept_file_are_chosen_while_large_uploads_come_in(web):
    """It counted as the largest upload there may be, and was refused after twelve seconds."""
    upload_id = keep_big(web)
    uploads = web.app.state.ctx.uploads
    senders = [f"sender-{n}" for n in range(uploads.limit)]
    assert [uploads.enter(sender) for sender in senders] == [None] * uploads.limit
    try:
        assert choose(web, upload_id, "1-3").status_code == 303
    finally:
        for sender in senders:
            uploads.leave(sender)
    assert len(jobs_of(web)) == 1
