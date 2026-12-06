"""W3: the Word and EPUB downloads of a finished job (`/jobs/{id}/download.docx` and
`.epub`, web/routes/exports.py), their buttons on the job page, and what they leave in the
usage events and the review record. The files themselves are tested in test_export_docx.py and
test_export_epub.py; here the routes follow the HTML download (tests/test_web_tier1.py,
test_web_events.py, test_web_canvas_download.py): who may get them, the clock, the events."""

from __future__ import annotations

import io
import re
import zipfile
from datetime import UTC, datetime, timedelta
from html import unescape

import docx
import pytest
from sqlalchemy import func, select

from fixtures.web.support import (
    BOB,
    csrf_from,
    fetch,
    job_id_from,
    login,
    make_pdf,
    upload,
)
from readablestem.ops import retention
from readablestem.pipeline import export_docx, export_epub
from readablestem.web import events, export_store
from readablestem.web.database import as_utc
from readablestem.web.db import Blob, Job, session_scope, utcnow
from readablestem.web.security import VIEW_CSP
from test_web_canvas_download import (  # noqa: F401
    finished_job,
    folder_of,
    ready_job,
    ready_section,
    web,
)

needs_pandoc = pytest.mark.skipif(not export_docx.available(), reason="pandoc is not installed")
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PARAMS = [pytest.param("epub", "application/epub+zip")]


def formats_of(env, job_id: str) -> list[str]:
    with session_scope(env.ctx.factory) as session:
        return events.downloaded_formats(session, job_id)


def set_job(env, job_id: str, **fields) -> None:
    with session_scope(env.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        for name, value in fields.items():
            setattr(job, name, value)


# --------------------------------------------------------------------------- the routes


@needs_pandoc
def test_a_finished_job_downloads_as_a_word_file(web):  # noqa: F811
    job_id = ready_job(web)
    response = fetch(web.browser, f"/jobs/{job_id}/download.docx")
    assert response.status_code == 200
    assert response.headers["content-type"] == DOCX
    assert response.headers["content-disposition"].startswith(
        f'attachment; filename="{folder_of(job_id)}.docx"'
    )
    assert response.headers["content-security-policy"] == VIEW_CSP
    document = docx.Document(io.BytesIO(response.content))
    assert "SECRET-DOC-TEXT" in " ".join(p.text for p in document.paragraphs)


def test_a_finished_job_downloads_as_an_epub(web):  # noqa: F811
    job_id = ready_job(web)
    response = fetch(web.browser, f"/jobs/{job_id}/download.epub")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/epub+zip"
    assert response.headers["content-disposition"].startswith(
        f'attachment; filename="{folder_of(job_id)}.epub"'
    )
    assert response.headers["content-security-policy"] == VIEW_CSP
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    assert archive.namelist()[0] == "mimetype"
    assert b"SECRET-DOC-TEXT" in archive.read("EPUB/content.xhtml")


@pytest.mark.parametrize(("kind", "media"), PARAMS)
def test_the_download_restarts_the_deletion_clock(web, kind, media):  # noqa: F811
    job_id = finished_job(web)
    set_job(web, job_id, retain_until=utcnow() + timedelta(hours=2))
    assert fetch(web.browser, f"/jobs/{job_id}/download.{kind}").status_code == 200
    left = as_utc(web.job(job_id).retain_until) - utcnow()
    assert timedelta(hours=23, minutes=55) < left <= timedelta(hours=24)


@pytest.mark.parametrize(
    "path",
    [
        "download",
        "download.epub",
    ],
)
def test_a_head_request_gets_the_headers_of_the_get_and_takes_nothing(web, path):  # noqa: F811
    """A link checker or a browser asking what a link is: the GET's status and content
    headers, no body, and no effect (no clock restart, no download recorded)."""
    job_id = ready_job(web)
    set_job(web, job_id, retain_until=utcnow() + timedelta(hours=2))
    kept_until = web.job(job_id).retain_until
    head = web.browser.head(f"/jobs/{job_id}/{path}")
    assert web.job(job_id).retain_until == kept_until
    assert formats_of(web, job_id) == []
    get = fetch(web.browser, f"/jobs/{job_id}/{path}")
    assert head.status_code == get.status_code == 200
    assert head.content == b""
    for name in ("content-type", "content-disposition", "content-security-policy"):
        assert head.headers[name] == get.headers[name], name


# --------------------------------------------------------------------------- built once

STORED = [("download.epub", export_epub, "export_epub")]


@pytest.mark.parametrize(("path", "module", "builder"), STORED)
def test_a_file_is_built_once_per_version_of_the_document(
    web,  # noqa: F811
    monkeypatch,
    path,
    module,
    builder,
):
    job_id = ready_job(web)
    url = f"/jobs/{job_id}/{path}"
    built = []
    real = getattr(module, builder)
    monkeypatch.setattr(module, builder, lambda *a, **k: (built.append(1), real(*a, **k))[1])

    first = fetch(web.browser, url)
    again = fetch(web.browser, url)
    assert first.status_code == again.status_code == 200
    assert first.content == again.content and len(built) == 1
    assert formats_of(web, job_id) == [path.removeprefix("download").lstrip("./")]  # still counted

    set_job(web, job_id, result_version=7)  # a decision was made
    fetch(web.browser, url)
    fetch(web.browser, url)
    assert len(built) == 2

    monkeypatch.setattr(export_store, "RENDER_VERSION", export_store.RENDER_VERSION + 1)
    fetch(web.browser, url)
    fetch(web.browser, url)
    assert len(built) == 3

    bob = web.client()
    login(bob, BOB)
    refused = bob.get(url)
    assert refused.status_code == 404 and refused.content != first.content  # not the stored file
    with session_scope(web.ctx.factory) as session:
        stored = session.scalars(select(Blob.element_id).where(Blob.kind == export_store.KIND))
        assert len(stored.all()) == 1  # the older versions went when the newer one was kept
        retention.delete_jobs(session, [job_id])
    with session_scope(web.ctx.factory) as session:
        assert session.scalar(select(func.count()).select_from(Blob)) == 0


# --------------------------------------------------------------------------- drafts

BANNER = re.compile(r"^Draft: \d+ decisions? (is|are) still open\. Not for students\.")
DRAFT_PATHS = ["download", "download.epub"]


def words(html: str) -> str:
    body = re.split(r"<body\b[^>]*>", html, maxsplit=1)[-1]
    return " ".join(re.sub(r"<[^>]+>", " ", body).split())


def opening_words(path: str, data: bytes) -> str:
    """The first words a reader meets in the downloaded file."""
    if path == "download":
        return words(data.decode())
    if path == "download.docx":
        return " ".join(p.text for p in docx.Document(io.BytesIO(data)).paragraphs if p.text)
    archive = zipfile.ZipFile(io.BytesIO(data))
    name = {"download/canvas": "index.html", "download.epub": "EPUB/content.xhtml"}.get(path)
    if name is None:  # the cartridge: its one web page
        name = next(n for n in archive.namelist() if n.endswith(".html"))
    return words(archive.read(name).decode())


@pytest.mark.parametrize("path", DRAFT_PATHS)
def test_a_draft_leaves_only_through_its_page_and_says_so_inside(web, path):  # noqa: F811
    """F-126: a document with decisions open cannot be fetched by its address alone, and the
    file it gives after the draft page is named and marked as a draft."""
    job_id = finished_job(web)
    for query in ("", "?draft=", "?draft=99999999999.forged"):
        asked = web.browser.get(f"/jobs/{job_id}/{path}{query}")
        assert asked.status_code == 303, query
        assert asked.headers["location"].startswith(f"/jobs/{job_id}/draft"), query
    response = fetch(web.browser, f"/jobs/{job_id}/{path}")
    assert response.status_code == 200
    name = re.search(r'filename="([^"]+)"', response.headers["content-disposition"])
    assert name is not None and name.group(1).rpartition(".")[0].endswith("-draft")
    assert BANNER.match(opening_words(path, response.content))
    if path == "download":
        assert '<meta name="readablestem-state" content="draft">' in response.text


def test_a_confirm_ends_with_a_change_a_student_would_get_and_not_with_other_writes(web):  # noqa: F811
    """WS20.1: the draft confirm names the output version. A new title changes the file, so
    the confirm no longer lets it through; answering the cut-off question changes no element
    the student gets, so a confirm made before it still does."""
    job_id = finished_job(web)
    with session_scope(web.ctx.factory) as session:
        job = session.get(Job, job_id)
        assert job is not None
        job.result_json = {  # a file that looks cut off, as `test_web_batch` makes one
            **(job.result_json or {}),
            "notices": [{"code": "file_cut_off", "page": 1, "count": 1, "review": "required"}],
        }
    page = f"/jobs/{job_id}"

    def confirm() -> str:
        return fetch(web.browser, f"{page}/download").request.url.params["draft"]

    def allowed(token: str) -> bool:
        return web.browser.get(f"{page}/download?draft={token}").status_code == 200

    token = confirm()
    assert allowed(token)
    answered = web.browser.post(
        f"{page}/cut-off", data={"csrf_token": csrf_from(web.browser.get(page).text)}
    )
    assert answered.status_code == 303
    assert allowed(token)  # a write that leaves the file alone
    titled = web.browser.post(
        f"{page}/title",
        data={"csrf_token": csrf_from(web.browser.get(page).text), "title": "Week 4"},
    )
    assert titled.status_code == 303
    again = web.browser.get(f"{page}/download?draft={token}")
    assert again.status_code == 303 and "/draft" in again.headers["location"]


# --------------------------------------------------------------------------- who may


@pytest.mark.parametrize(("kind", "media"), PARAMS)
def test_other_users_and_signed_out_visitors_get_nothing(web, kind, media):  # noqa: F811
    job_id = finished_job(web)
    path = f"/jobs/{job_id}/download.{kind}"
    bob = web.client()
    login(bob, BOB)
    response = bob.get(path)
    assert response.status_code == 404 and "SECRET" not in response.text
    anonymous = web.client().get(path)
    assert anonymous.status_code in (303, 401) and anonymous.headers.get("content-type") != media
    assert fetch(web.browser, f"/jobs/nonexistent/download.{kind}").status_code == 404
    assert formats_of(web, job_id) == []  # a refused request records nothing


@pytest.mark.parametrize(("kind", "media"), PARAMS)
def test_a_job_that_is_not_done_gives_no_file(web, kind, media):  # noqa: F811
    waiting = job_id_from(upload(web.browser, make_pdf(1)))
    response = fetch(web.browser, f"/jobs/{waiting}/download.{kind}")
    assert response.status_code == 409 and "Not ready yet" in response.text


@pytest.mark.parametrize(("kind", "media"), PARAMS)
def test_a_job_past_its_retention_time_gives_no_file(web, kind, media):  # noqa: F811
    job_id = finished_job(web)
    set_job(web, job_id, retain_until=datetime.now(UTC) - timedelta(minutes=1))
    assert fetch(web.browser, f"/jobs/{job_id}/download.{kind}").status_code == 404


# --------------------------------------------------------------------------- the record


def record_words(env, job_id: str) -> str:
    page = env.browser.get(f"/jobs/{job_id}/record").text
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page))


def test_the_record_does_not_vouch_for_the_other_files(web):  # noqa: F811
    words = record_words(web, finished_job(web))
    assert "Nobody has checked how they open in Word or a reading app" in words


@needs_pandoc
def test_download_everything_holds_each_file_type_the_records_and_the_settings(web):  # noqa: F811
    import json

    ready_job(web)
    response = web.browser.get("/account/export")
    assert response.status_code == 200 and response.headers["content-type"] == "application/zip"
    archive = zipfile.ZipFile(io.BytesIO(response.content))
    names = archive.namelist()
    for folder, ending in (("html", ".html"), ("word", ".docx"), ("epub", ".epub")):
        assert any(n.startswith(f"documents/{folder}/") and n.endswith(ending) for n in names)
    assert any(n.startswith("records/") and n.endswith(".csv") for n in names)
    assert json.loads(archive.read("account.json"))["email"]
    # Someone else's account holds none of it.
    bob = web.client()
    login(bob, BOB)
    other = zipfile.ZipFile(io.BytesIO(bob.get("/account/export").content)).namelist()
    assert not any(n.startswith(("documents/", "records/")) for n in other)
    bob.close()


# ------------------------------------------------------------------------------ one title


def _title_in(markup: str, tag: str) -> str:
    found = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", markup, re.S)
    assert found, tag
    return unescape(found.group(1)).strip()


def _titles_of(env, job_id: str) -> dict[str, str]:
    """What each place calls the document: the student page, the Word and EPUB files, the
    Canvas page, the Cartridge manifest and the feedback page."""
    found = {"html": _title_in(fetch(env.browser, f"/jobs/{job_id}/download").text, "title")}
    epub = zipfile.ZipFile(io.BytesIO(fetch(env.browser, f"/jobs/{job_id}/download.epub").content))
    found["epub"] = _title_in(epub.read("EPUB/package.opf").decode(), "dc:title")
    if export_docx.available():
        word = fetch(env.browser, f"/jobs/{job_id}/download.docx").content
        found["word"] = docx.Document(io.BytesIO(word)).core_properties.title
    canvas = fetch(env.browser, f"/jobs/{job_id}/download/canvas").content
    found["canvas"] = _title_in(
        zipfile.ZipFile(io.BytesIO(canvas)).read("index.html").decode(), "title"
    )
    cartridge = fetch(env.browser, f"/jobs/{job_id}/download/cartridge").content
    manifest = zipfile.ZipFile(io.BytesIO(cartridge)).read("imsmanifest.xml").decode()
    found["cartridge"] = _title_in(manifest, "title")
    feedback = _title_in(fetch(env.browser, f"/jobs/{job_id}/feedback").text, "h1")
    found["feedback"] = feedback.removeprefix("Two questions about ")
    return found


def _version_of(env, job_id: str) -> dict[str, str]:
    """The version id and date as the job page, the student file's About block and its head say
    them (WS20.1), each asserted to say the same."""
    page = fetch(env.browser, f"/jobs/{job_id}").text
    on_page = re.search(r'id="job-version">Version (\w{6}-\d+), ([A-Z]\w+ \d+, \d{4})<', page)
    html = fetch(env.browser, f"/jobs/{job_id}/download").text
    in_about = re.search(r'class="about-version">Version (\w{6}-\d+), ([A-Z]\w+ \d+, \d{4})<', html)
    in_head = re.search(r'<meta name="readablestem-version" content="(\w{6}-\d+)">', html)
    assert on_page and in_about and in_head
    assert on_page.groups() == in_about.groups() and in_head.group(1) == on_page.group(1)
    assert on_page.group(1).startswith(job_id[:6])
    return {"id": on_page.group(1), "date": on_page.group(2)}


# --------------------------------------------------------------------------- download all


def _statements(env, url: str) -> tuple[int, list[str]]:
    from sqlalchemy import event

    engine = env.ctx.factory.kw["bind"]
    seen: list[str] = []

    def spy(conn, cursor, statement, *rest):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", spy)
    try:
        status = env.browser.get(url).status_code
    finally:
        event.remove(engine, "before_cursor_execute", spy)
    return status, seen
