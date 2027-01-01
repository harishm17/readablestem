"""Word and EPUB downloads of a finished document: `/jobs/{id}/download.docx` and
`/jobs/{id}/download.epub`.

Both are made from the finished HTML (`pipeline/export_docx.py`, `pipeline/export_epub.py`)
the first time they are asked for and kept per version of the document (`web.export_store`),
so the next download is answered from the store. They follow the HTML download
(`routes.files.download`) in every rule: a plain GET for the owner (another person's or an
expired document is a 404, a document that has not finished is a 409), the file is brought
up to date first (`files.current_file`), the deletion clock restarts, the download is
recorded for the usage events (with the decisions that were open, and its file type, which the
review record lists), and the response carries the view CSP. The job page offers them only when
no decision is open, as it offers the HTML file; a direct request for a draft goes through the
same gate as the HTML download (`web.output.check`): the draft page first, then a file named
`-draft` that opens with the draft banner.

The Word export runs pandoc as a child process, and a second one beside it for the formulas
(`export_docx`). At most `MAX_RUNNING` exports run at once; a request that cannot get a turn
within `WAIT_S` seconds is told to try again. If pandoc is not installed the route is a 503 and
the job page does not show the button.
"""

from __future__ import annotations

import logging
import threading

from fastapi import APIRouter, Request
from fastapi.responses import Response

from readablestem.pipeline import export_docx, export_epub
from readablestem.web import bundle, documents, events, export_store, output, retention
from readablestem.web.db import Job, session_scope
from readablestem.web.deps import PageError, UserDep, get_ctx
from readablestem.web.logsafe import log_event
from readablestem.web.routes.files import (
    content_disposition,
    current_file,
    download_filename,
    export_failed_words,
    head_reply,
    served_html,
)
from readablestem.web.routes.job_access import job_access, role_of
from readablestem.web.security import VIEW_CSP
from readablestem.web.seo import is_head
from readablestem.web.shares import VIEW

logger = logging.getLogger(__name__)
router = APIRouter()

MAX_RUNNING = 2
WAIT_S = 20.0
_turns = threading.BoundedSemaphore(MAX_RUNNING)

EPUB_MEDIA_TYPE = "application/epub+zip"


def _filename(base: str, ending: str, state: output.ExportState) -> str:
    """The HTML download's file name (`base`, without its ending), with this file type's ending
    (`-draft` before it for a draft)."""
    return output.file_name(base + ending, state)


def _source(
    request: Request, job_id: str, user, file_type: str
) -> tuple[str, str, str, output.ExportState, int]:
    """(html, title, file name without its ending, export state, result version) of the
    finished document, up to date and
    through the draft gate (`output.check`; a draft's HTML carries its banner, so the file
    made from it does too); the deletion clock restarts, as for the HTML download. For a HEAD
    the html is empty and the clock stays (`routes.files.head_reply`)."""
    ctx = get_ctx(request)

    def allow(job: Job, role: str) -> output.ExportState:
        return output.check(request, job, role, file_type)

    with session_scope(ctx.factory) as session:
        if is_head(request):  # the headers need the name only, not a re-render
            job = job_access(session, job_id, user, VIEW)
            state = allow(job, role_of(session, job, user))
            title = documents.document_title(job).text
            return "", title, _base(job, title), state, 0
        job, state, html = current_file(
            ctx,
            session,
            job_id,
            user,
            allow,
            lambda job, st: served_html(ctx, session, job, st),
            draft_alone=True,
        )
        title = documents.document_title(job).text
        if job.user_id == user.id:  # only the owner's use keeps a document longer (G1)
            retention.restart_clock(job, ctx.settings)  # a download is activity (T1-8)
        return html, title, _base(job, title), state, job.result_version or 0


def _base(job, title: str) -> str:
    return download_filename(job.filename, title, job.id).removesuffix(".html")


def _sessions(request: Request) -> export_store.Opener:
    factory = get_ctx(request).factory
    return lambda: session_scope(factory)


def _recorded(request: Request, user, job_id: str, still_open: int, file_type: str) -> None:
    ctx = get_ctx(request)
    events.record_download(
        ctx.factory,
        ctx.settings,
        user_id=user.id,
        job_id=job_id,
        open_decisions=still_open,
        file_type=file_type,
    )


class Busy(Exception):
    """Every Word turn is taken and none came free within `WAIT_S`."""


def _made(file_type: str, html: str, title: str) -> export_store.Built:
    """The file of finished HTML and, for Word, how many of its equations are written as words
    (kept with the file: `export_store.NOTE_KIND`). Raises `Busy`, `export_docx.DocxExportError`
    or `export_epub.CanvasExportError`."""
    if file_type == "docx":
        if not _turns.acquire(timeout=WAIT_S):
            raise Busy
        try:
            made = export_docx.export_docx(html, title=title)
            if made.not_word:  # the count only: which equation is document content
                log_event(logger, "docx_equations_as_words", count=len(made.not_word))
            return export_store.Built(made.data, len(made.not_word))
        finally:
            _turns.release()
    return export_store.Built(export_epub.build_epub(export_epub.export_epub(html, title=title)))


def make_file(file_type: str, html: str, title: str) -> bytes:
    """The Word (`docx`) or EPUB (`epub`) file of finished HTML, in memory. Raises `Busy`,
    `export_docx.DocxExportError` or `export_epub.CanvasExportError` (a picture the EPUB
    cannot hold); the callers say it in words. Shared by the single downloads, "Download all"
    and "Combine parts" (`routes.bundle`, `routes.files.combine_parts`), so they cannot drift
    apart."""
    return _made(file_type, html, title).data


def stored_file(
    sessions: export_store.Opener,
    job_id: str,
    result_version: int,
    file_type: str,
    html: str,
    title: str,
) -> bytes:
    """`make_file`, built once per version of the job's document and kept
    (`web.export_store`). The single downloads and "Download all" call this; "Combine parts"
    joins several jobs, has no version of its own, and calls `make_file`."""
    return export_store.get_or_build(
        sessions,
        job_id,
        result_version,
        file_type,
        html,
        title,
        lambda: _made(file_type, html, title),
    )


def media_type(file_type: str) -> str:
    return export_docx.DOCX_MEDIA_TYPE if file_type == "docx" else EPUB_MEDIA_TYPE


@router.get("/jobs/{job_id}/download.docx")
def download_docx(request: Request, job_id: str, user: UserDep) -> Response:
    """The document as a Word file with native equations (pipeline/export_docx.py)."""
    if not export_docx.available():
        raise PageError(
            503,
            "Word files are not available here",
            "This server cannot make a Word file. The HTML file is still available from the "
            "document page.",
            context={"job_id": job_id},
        )
    html, title, base, state, version = _source(request, job_id, user, "docx")
    if is_head(request):
        return head_reply(export_docx.DOCX_MEDIA_TYPE, _filename(base, ".docx", state))
    try:
        data = stored_file(_sessions(request), job_id, version, "docx", html, title)
    except Busy:
        raise PageError(
            503,
            "Busy right now",
            "Other Word files are being made. Wait a minute and try again.",
            context={"job_id": job_id},
            headers={"Retry-After": "60"},
        ) from None
    except export_docx.DocxExportError as exc:
        log_event(logger, "docx_export_failed", code=exc.code)
        raise PageError(
            409,
            "This document cannot be made as a Word file",
            "The Word version could not be made from this document. The HTML file is still "
            "available from the document page.",
            context={"job_id": job_id},
        ) from None
    _recorded(request, user, job_id, state.open_decisions, "docx")
    return Response(
        data,
        media_type=export_docx.DOCX_MEDIA_TYPE,
        headers={
            "Content-Disposition": content_disposition(_filename(base, ".docx", state)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


@router.get("/jobs/{job_id}/download.epub")
def download_epub(request: Request, job_id: str, user: UserDep) -> Response:
    """The document as an EPUB 3 publication with MathML (pipeline/export_epub.py)."""
    html, title, base, state, version = _source(request, job_id, user, "epub")
    if is_head(request):
        return head_reply(EPUB_MEDIA_TYPE, _filename(base, ".epub", state))
    try:
        data = stored_file(_sessions(request), job_id, version, "epub", html, title)
    except export_epub.CanvasExportError as exc:  # EpubExportError is one
        log_event(logger, "epub_export_failed", code=exc.code)
        raise PageError(
            409,
            "This document cannot be made as an EPUB",
            export_failed_words("EPUB", exc.code),
            context={"job_id": job_id},
        ) from None
    _recorded(request, user, job_id, state.open_decisions, "epub")
    return Response(
        data,
        media_type=EPUB_MEDIA_TYPE,
        headers={
            "Content-Disposition": content_disposition(_filename(base, ".epub", state)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def checked_format(value: str) -> str:
    """The file type of a "Download all" or "Combine parts" request: `html` (the default),
    `docx` or `epub`. Anything else is a 400 page; Word is a 503 page where pandoc is not
    installed, as on the single download."""
    if value not in bundle.FORMATS:
        raise PageError(
            400,
            "Unknown file type",
            "Choose the HTML file, Word (.docx) or EPUB from the page that offered the link.",
        )
    if value == "docx" and not export_docx.available():
        raise PageError(
            503,
            "Word files are not available here",
            "This server cannot make a Word file. The HTML file is still available from the "
            "document page.",
        )
    return value


def busy_page() -> PageError:
    return PageError(
        503,
        "Busy right now",
        "Other Word files are being made. Wait a minute and try again.",
        headers={"Retry-After": "60"},
    )
