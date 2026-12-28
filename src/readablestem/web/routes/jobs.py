"""Upload, job status, results (download, sandboxed view, crops) and deletion.

Every /jobs/* route loads the job through `job_access`, which answers 404 for a job that
does not exist *or* belongs to someone it is not shared with, so job ids cannot be probed, and
checks the right the route needs: view, review or owner (`web.shares`).

The job page (`job_page`, docs/web.md "The job page") shows an honest headline, live
progress by step, the before/after card, what the file does not handle, the finish line
and the document language (`web.job_page`). Its routes: the status fragment and the list
of steps, each polled by htmx on its own; a page that asks before a draft is downloaded
while decisions are open; and the language control's POST.
"""

from __future__ import annotations

import contextlib
import hashlib
import logging
import re
import time
import unicodedata
from collections.abc import Callable, Hashable, Iterator, Mapping
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from functools import partial
from pathlib import PurePosixPath
from typing import Annotated, Any, NamedTuple
from urllib.parse import quote

import anyio
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import RedirectResponse, Response
from pydantic import ValidationError
from sqlalchemy import func, select, update
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value
from sqlalchemy.orm.exc import ObjectDeletedError

from readablestem.config import Settings
from readablestem.core import sandbox, uid
from readablestem.core.types import DocumentResult
from readablestem.pipeline import (
    assemble,
    export_canvas,
    export_cartridge,
    export_docx,
    export_epub,
    figure_images,
    text_pass,
)
from readablestem.pipeline import language as languages
from readablestem.pipeline.figure_images import student_image
from readablestem.source import envelope as source_envelope
from readablestem.source import intake as source_intake
from readablestem.source import latexml
from readablestem.source import pandoc as pandoc_step
from readablestem.source.support import SUPPORT
from readablestem.web import (
    access,
    bundle,
    documents,
    drafts,
    drawing,
    events,
    export_store,
    notation,
    office_convert,
    output,
    pending,
    poll,
    retention,
    sample,
    shares,
    states,
    upload_result,
    view_pictures,
)
from readablestem.web import combine as combine_rules
from readablestem.web import feedback as feedback_questions
from readablestem.web import job_page as page_rules
from readablestem.web import outcome as outcome_words
from readablestem.web import retry as retry_rules
from readablestem.web import storage as stored_bytes
from readablestem.web.database import as_utc, rowcount, utc_today
from readablestem.web.dates import time_tag
from readablestem.web.db import (
    SOURCE_MEDIA_PREFIX,
    Blob,
    Job,
    JobStatus,
    User,
    session_scope,
    stored_crops,
    utcnow,
)
from readablestem.web.deps import (
    CSRF_FIELD,
    ELEMENT_ID,
    JOB_ID,
    AppContext,
    CsrfFailed,
    CurrentUser,
    PageError,
    UserDep,
    conversions_closed,
    csrf_valid,
    enforce,
    flash,
    get_ctx,
    give_back,
    limited,
    pages_covered,
    picture_right,
    render,
    require_csrf,
    say_also,
    user_of,
)
from readablestem.web.forms import submit_once
from readablestem.web.health import worker_paused
from readablestem.web.intake import (  # noqa: F401  (re-exported: the caps are documented here)
    MAX_LIVE_JOBS_PER_USER,
    QuotaRefused,
    TooManyJobs,
    live_job_count,
    store_job,
)
from readablestem.web.logsafe import log_event, log_exception
from readablestem.web.page_cut import one_page, opening, places
from readablestem.web.pdf_probe import IMAGE_PAGE_REFUSALS, MAX_PAGE_SIDE_PT
from readablestem.web.pending import MAX_PENDING_PER_USER
from readablestem.web.quota import (
    give_back_pages,
    next_day_start,
    pages_left,
    part_read_today,
    retry_after,
    try_consume_pages,
)
from readablestem.web.security import PREVIEW_HEADERS, VIEW_CSP, view_csp
from readablestem.web.seo import is_head
from readablestem.web.shares import OWNER, VIEW
from readablestem.web.uploads import (
    FORM_OVERHEAD_BYTES,
    INSPECT_TIMEOUT_S,
    Checked,
    ChecksAhead,
    UploadedFile,
    UploadRejected,
    check_word_isolated,
    convert_office_isolated,
    inspect_upload,
    is_office_upload,
    looks_like_pdf,
    max_upload_bytes,
    one_file,
    read_upload_form,
    zip_limits,
)
from readablestem.web.views import JobView, combine_view, job_view, last_decision

logger = logging.getLogger(__name__)
router = APIRouter()

NOT_FOUND = (
    "Page not found",
    # The same words for a document that never existed, one that was deleted and one the
    # person may not open (an access that was removed): the page must not say which.
    "There is no document at this address that this account can open. Check the address and "
    "your account, or ask the sender.",
)


def element_ref(result: DocumentResult, ref: str) -> str:
    """The element id a route works with for `ref`, the id in its address: `ref` itself, or
    the element a stable id of any version names (`core.uid`). A stable id that names no
    element of this document is a 404, never the element nearest to it."""
    if not uid.is_uid(ref):
        return ref
    found = uid.assign(result).resolve(ref)
    if found is None:
        raise PageError(404, *NOT_FOUND)
    return found


# What the owner of a deleted document sees at its old address (UX review MF10).
DELETED = ("This document has been deleted", "This document has been deleted.")
# Opt-in reload interval for the job page without JavaScript: long enough to hear the
# status before the page starts over.
AUTO_RELOAD_S = 15
# How to save a fresh copy of a PDF: the advice for files that are damaged or cut short.
FRESH_COPY = (
    "If it opens on your computer, save a fresh copy (File > Save As, or Print to PDF) "
    "and upload that."
)
# What is offered instead of the refusals of a PDF that is only scans or handwriting
# (`pdf_probe.IMAGE_PAGE_REFUSALS`) when the deployment offers the conversion of such pages
# (ADR 0007).
# With that option offered, the refusal says the pages were not asked for (not that the tool
# cannot convert them), and what to tick. What the person had set stays on the form; the file
# has to be chosen again.
IMAGE_PAGES_ADVICE = (
    "Check “Convert scanned or handwritten pages” and choose the file again, or upload a PDF "
    "exported from the original."
)
IMAGE_PAGE_WHAT = {
    "scanned": "has only scanned pages",
    "scanned_ocr": "has only scanned pages",
    "handwritten": "has only handwritten pages",
    "handwritten_no_text": "has only handwritten pages",
}
# Uploads are turned away while the service holds as much as it will (`web.storage`).
STORAGE_FULL_TITLE = "Uploads are paused while storage catches up"
STORAGE_FULL_MESSAGE = (
    "The service holds as much uploaded material as it can for now. Documents are deleted "
    "{hours} hours after their owners last work on them, so room frees up through the day. "
    "Try again {wait}. Nothing was uploaded."
)
# What a busy conversion and a busy gate ask a person to wait: said and sent as one number
# (`quota.retry_after`; a full store's is `storage.FULL_WAIT_S`).
OFFICE_BUSY_WAIT_S = 60
UPLOAD_BUSY_WAIT_S = 10
# A refused upload costs nothing: the probe runs before the daily page count.
PDF_ADVICE = " Save a copy as a PDF first."
NOTHING_TAKEN = "Nothing was converted or counted."
# A document made from a source file (LaTeX, Word) has no revised version yet: what carries a
# decision over to a new version is the picture of the item, and a source item has none.
SOURCE_REVISE_REFUSED = (
    "A document made from a LaTeX or Word file cannot be replaced with a new version yet. "
    "Upload the new file as a new document. " + NOTHING_TAKEN
)


def upload_error_message(
    code: str,
    ctx: AppContext,
    filename: str = "",
    pages: int | None = None,
    left: int | None = None,
    *,
    office: bool = False,
    estimated: bool = False,
    tier: str = access.INVITED,
) -> str:
    """What went wrong with an upload, naming the file (and its pages) when known. The
    file name is shown to its owner only, never logged. `left`: pages left today, for
    "page_quota", which counts against `tier`'s daily pages (`web.access`). `office`: the file
    was a Word or PowerPoint file, made into a PDF first (T3-30), so the advice about pages
    is about the document and not about a PDF. `estimated`: `pages` is what a Word file read
    from the file itself, a LaTeX file or a project zip counts as, not a printed count."""
    s = ctx.settings
    name = filename or "This file"
    limit = s.source_page_limit
    too_many = f"{name} has {pages} pages" if pages else f"{name} has more than {limit} pages"
    side = MAX_PAGE_SIDE_PT / 72 * 0.0254  # the longest side a page may have, in meters
    if code == "page_quota":
        return _quota_message(
            name,
            pages,
            left,
            access.page_quota(s, tier),
            new_account=access.is_open(tier),
            estimated=estimated,
        )
    # One statement of what is taken, for the page and for this message (T3-30, D-009).
    accepted = ctx.accepted_types()
    # What to do instead, by the file's kind (ux-instructor row 20: one table for every type).
    step = accepted.step_for(filename)
    not_accepted = f"{name} is not {accepted.what}." + (f" {step}" if step else "")
    advice = "" if step else PDF_ADVICE  # a kind with no step: say how to go on
    message = {
        "missing_file": f"Choose {accepted.what} to upload.",
        "bad_form": "The upload did not arrive complete. Please try again.",
        "stalled": "The file stopped arriving, or came too slowly while others were waiting, so "
        "the upload was ended. Nothing was uploaded. Check your connection and choose it again.",
        "empty": f"{name} is empty. Choose a file that has content.",
        "not_pdf": not_accepted,
        "too_large": f"{name} is larger than {s.upload_limit_mb} MB, the most one file can be. "
        "Split it into smaller files and upload each one.",
        "duplicate_file": f"{name} is the same file as one before it in this upload, so it is "
        "converted once.",
        "too_many_files": f"You chose more than {access.files_per_upload(tier)} files. Upload "
        f"{access.files_per_upload(tier)} or fewer at a time.",
        "revise_one_file": "A revised version replaces one document: choose one file. To "
        "upload several documents, use “Convert a document” on My documents.",
        "revision_too_large": f"{name} has more pages or is larger than one conversion takes, "
        "so it cannot be a revised version. Upload it as a new document and choose which "
        "pages to convert.",
        "too_many_pending": f"You already have {MAX_PENDING_PER_USER} large files waiting for "
        f"you to choose their pages. Choose or discard one, then upload {name} again. Nothing "
        "was uploaded.",
        # No Office kind at all: `not_accepted` already says to save a PDF. Only one missing
        # (Word but no Impress): say it here.
        "office_unavailable": f"{not_accepted}{advice} {NOTHING_TAKEN}",
        "office_unsupported": not_accepted,
        "office_old_or_locked": f"{name} is in an older Word or PowerPoint format (.doc or "
        ".ppt), or it is protected with a password. "
        # .doc or .ppt: its row says what this installation takes instead; a locked .docx or
        # .pptx (a kind it takes, so no row): a copy without the password.
        + (step or "Save a copy without a password, or save it as a PDF, and upload that."),
        "office_unsafe": f"{name} has content that cannot be opened safely: macros, content "
        "linked from another file or web address, or far more data inside it than a "
        "document needs. Save a copy without them (put pictures in the file instead of "
        "linking them), or save it as a PDF, and upload that.",
        "office_failed": f"{name} could not be turned into a PDF. It may be damaged or too "
        "complicated. Open it in Word or PowerPoint, save it as a PDF, and upload that.",
        "office_slow": f"{name} was not converted: turning it into a PDF took too long. Open it "
        "in Word or PowerPoint, save it as a PDF, and upload that.",
        "office_busy": "Another Word or PowerPoint file is being converted at the moment. "
        f"Try again {retry_after(OFFICE_BUSY_WAIT_S).words}: upload {name} again. Nothing was "
        "uploaded.",
        "office_budget": f"{name} was not converted: Word and PowerPoint files take a while, "
        "and this upload had used up its time. Upload it again on its own. Nothing was "
        "uploaded.",
        "encrypted": f"{name} is password-protected. Save a copy without a password (for "
        "example with Print to PDF) and upload that.",
        "unreadable": f"{name} could not be opened. It may be damaged. {FRESH_COPY}",
        "too_slow": f"{name} was not converted: checking it took too long. It may be "
        "very long or detailed, or the site may be busy. Upload it again on its own, or split it "
        "into smaller files.",
        "damaged": f"{name} looks damaged or incomplete: it may not have finished "
        f"downloading. {FRESH_COPY}",
        "no_pages": f"{name} has no pages. Check that you chose the right file.",
        "too_many_pages": f"{too_many} once it is made into a PDF (the count can differ from "
        f"Word's or PowerPoint's); one file is up to {one_file(s)}. Split it into parts of "
        f"up to {s.max_pages_per_job} pages and upload each part."
        if office
        else f"{too_many}; one file is up to {one_file(s)}. Split it into parts "
        f"of up to {s.max_pages_per_job} pages (in Acrobat: Organize Pages, then Split) and "
        "upload each part.",
        "page_too_large": f"{name} has a page larger than {side:.2f} meters on a side, which "
        "is too large to convert. Course documents are usually Letter or A4 size.",
        "image_too_large": f"{name} has a picture that is too large to read. Export the PDF "
        "again with its pictures at a normal size (300 dpi is plenty) and upload that.",
        "content_too_large": f"{name} is too large to read: a page of it, or the file as a "
        "whole, holds far more drawing instructions than a course document does. Save it as a "
        "PDF again (Print to PDF makes a simpler file), or split it into parts, and upload that.",
        "too_many_links": f"{name} has far more link annotations than a course document "
        "does, too many to read safely. Save it as a PDF again (Print to PDF makes a simpler "
        "file), or split it into parts, and upload that.",
        # Every page handwritten or scanned (pipeline.page_type.refusal_code). Never "run
        # OCR first": that makes exactly the files refused here. One sentence for what
        # happened (the error summary's link), then why and what to do (the field's
        # message, `upload_error_summary`).
        "scanned": f"{name} is scanned and has no text to convert. "
        f"{NOTHING_TAKEN} If you have the original file (LaTeX, Word or "
        "PowerPoint), export a PDF from it and upload that instead.",
        "scanned_ocr": f"{name} is scanned. Text added by OCR is often wrong in math, so it "
        f"is not used, and running OCR again will not help. {NOTHING_TAKEN} If "
        "you have the original file (LaTeX, Word or PowerPoint), export a PDF from it and "
        "upload that instead.",
        "handwritten": f"{name} is handwritten. Text recognized from handwriting is "
        f"often wrong in math, so it is not used. {NOTHING_TAKEN} If you have a typed version "
        "(LaTeX, Word or PowerPoint), export a PDF from it and upload that instead.",
        "handwritten_no_text": f"{name} is handwritten and has no text to convert. "
        f"{NOTHING_TAKEN} If you have a typed version "
        "(LaTeX, Word or PowerPoint), export a PDF from it and upload that instead.",
        "no_content": f"Every page of {filename or 'this file'} is blank. Check that you "
        "chose the right file.",
        "unknown_revision": "The document you wanted to replace with a new version was not "
        f"found. It may have been deleted. Upload {name} as a new document, or choose "
        "another document to revise.",
        "revise_source": SOURCE_REVISE_REFUSED,
        "too_many_active": f"You already have {access.files_per_upload(tier)} documents waiting or "
        f"still being converted. Wait for one to finish, then upload {name} again. Nothing was "
        "uploaded.",
        **source_messages(name, s.max_pages_per_job),
        "too_many_stored": f"You are keeping {MAX_LIVE_JOBS_PER_USER} documents, the most "
        f"allowed. Delete one you no longer need, then upload {name} again. Nothing was "
        "uploaded.",
        # `pages` is the megabytes used and `left` the person's limit (see `Placed`).
        "storage_user": f"You are storing {pages or 0} MB of the {left or 0} MB you can keep, "
        f"and {name} would go over it. Delete documents you no longer need (My documents, "
        f"then Delete), then upload {name} again. Nothing was uploaded.",
        "storage_full": STORAGE_FULL_MESSAGE.format(
            hours=s.retention_hours, wait=retry_after(stored_bytes.FULL_WAIT_S).words
        ),
    }.get(code, f"{name} cannot be converted.")
    if code in IMAGE_PAGE_REFUSALS and s.feature_image_pages:
        # Not "cannot convert it": the pages are read when asked for, and this upload did not.
        return (
            f"{name} {IMAGE_PAGE_WHAT[code]}, which are converted only when you choose it. "
            f"{NOTHING_TAKEN} {IMAGE_PAGES_ADVICE}"
        )
    return message


def source_messages(name: str, max_pages: int) -> dict[str, str]:
    """What went wrong with a LaTeX source upload (`source.intake`, `_place_source`). Every
    refusal says what to do next, and nothing was converted or counted."""
    pdf = "upload the PDF instead."
    return {
        "source_unavailable": f"LaTeX source is not available on this server right now, so {name} "
        f"was not converted. Compile it to a PDF and choose that here instead. {NOTHING_TAKEN}",
        "source_revises": "A revised version takes a PDF. Upload the LaTeX source as a new "
        "document.",
        "source_bad_zip": f"{name} could not be opened as a zip file. It may be damaged or "
        f"protected with a password. Zip the project again without a password, or {pdf}",
        "source_zip_limits": f"{name} is too big or has too many files. A project zip may be up "
        f"to {zip_limits()}. Remove what the document "
        f"does not use, or {pdf}",
        "source_unsafe_zip": f"{name} has a file with an unsafe path or link. "
        f"Zip the project again with plain files only, or {pdf}",
        "source_unsupported_file": f"{name} has an unsupported kind of file (such as "
        "an .eps picture or another zip). Convert pictures to PNG, JPEG or PDF and zip the "
        f"project again, or {pdf}",
        "source_unsafe": f"{name} uses something that is not allowed: a command that starts "
        "a program or writes a file, or a path that leaves the project. Remove it, or "
        f"{pdf}",
        "source_no_main": f"No main file was found in {name}. It needs a .tex file with a "
        f"document class and a document body. Check the project, or {pdf}",
        "source_many_mains": f"{name} has more than one main file. Type the name of the one to "
        "convert in “Main file” and upload it again.",
        "source_beamer": f"{name} is a Beamer slide deck, which cannot be converted from "
        "source yet. Upload the compiled PDF.",
        # Refused by name (`source.support`): the list is named, so the sentence stays true
        # as it grows.
        "source_unsupported_class": f"{name} uses a document class that is not supported "
        f"yet ({', '.join(sorted(SUPPORT.classes.refused))}). Compile the version "
        f"students should see to a PDF and upload that. {NOTHING_TAKEN}",
        "source_unsupported_package": f"{name} loads a package that is not supported yet "
        f"({', '.join(sorted(SUPPORT.packages.refused))}). Compile it to a PDF and upload "
        f"that. {NOTHING_TAKEN}",
        "source_too_many_pages": f"{name} is longer than one conversion takes (about "
        f"{max_pages} pages). Split the project into parts, or {pdf}",
    }


def upload_error_summary(message: str) -> str:
    """The error summary's link for an upload error: its first sentence, when the message
    has more (the whole message is shown under the file field)."""
    first, dot, rest = message.partition(". ")
    return first + "." if dot and rest else message


def _quota_message(
    name: str,
    pages: int | None,
    left: int | None,
    quota: int | None,
    *,
    new_account: bool = False,
    estimated: bool = False,
) -> str:
    """The daily page limit refused an upload (UX review MF20, MF21): the file, its
    pages, what is left, and when the count starts again (the page under it says when
    in the reader's own time). A new account (open tier) is told the number is the limit
    for new accounts, not a fault."""
    has = (
        f"{name} {'counts as' if estimated else 'has'} {pages} {'page' if pages == 1 else 'pages'}"
    )
    whose = "a new account can convert" if new_account else "you can convert"
    again = retry_after().words  # the same time the refusal's `Retry-After` counts down to
    if not left:
        return (
            f"{has}, and you have used all {quota} pages {whose} today. Upload it "
            f"again after the count starts again {again}. Nothing was uploaded."
        )
    limit = f"the {quota} pages {whose} today" if new_account else f"today's {quota} pages"
    return (
        f"{has}, but you have {left} of {limit} left. Upload a part of up "
        f"to {left} {'page' if left == 1 else 'pages'} now, or the whole file after the "
        f"count starts again {again}. Nothing was uploaded."
    )


def job_access(
    session: Session,
    job_id: str,
    user: CurrentUser,
    need: str = shares.VIEW,
    *,
    lock: bool = False,
    again: bool = False,
) -> Job:
    """The one check of who may use a document (G1). Returns the job, or raises a page.

    `need` is what the request does: `"view"` reads the result (the job page, the student
    preview, downloads, the review record), `"review"` makes review decisions and edits, and
    `"owner"` is everything else (delete, retry, settings, sharing, a revision, combining
    parts). The owner has every right. Someone the owner shared the document with by email
    has the right they were given (`web.shares`), read from the database on every request,
    so a share that was removed stops working at once; with `FEATURE_COURSE_GRANTS` on, so
    does a right the owner of the document's course gave them for the whole course
    (`shares.role_of` is the one place that reads either). Anyone else gets the **same** 404 as
    for an id that does not exist, so job ids cannot be probed. A shared person asking for
    more than they have gets a 403 page that says what they can do.

    A job past its `retain_until` counts as deleted even before the hourly purge removes it,
    so the retention promise does not depend on the scheduler running on time; that holds for
    every right, and the shares go with the job.

    `again`: read the row as it is now, also when the session has read this job before."""
    if need not in shares.RANK:
        raise ValueError(f"unknown access {need!r}")
    if not JOB_ID.match(job_id):
        raise PageError(404, *NOT_FOUND)
    job = session.get(Job, job_id, with_for_update=lock or None, populate_existing=again)
    if job is None:
        raise _missing(session, job_id, user, job)
    if expired(job):  # before any share or course grant is read
        raise _missing(session, job_id, user, job)
    role = shares.role_of(session, job, user)
    if role is None and shares.names_unproved(session, job, user):
        raise PageError(403, *SIGN_IN_AGAIN)
    if role is None:
        raise _missing(session, job_id, user, job)
    if shares.RANK[role] < shares.RANK[need]:
        raise PageError(403, *_TOO_LITTLE[need], context={"job_id": job.id})
    return job


SIGN_IN_AGAIN = (
    "Sign in again to open this document",
    "This document was shared with your email address, but this sign-in did not confirm the "
    "address. Sign out, then sign in again using that address.",
)

_TOO_LITTLE = {
    shares.REVIEW: (
        "You can view this document",
        "The owner shared it with you to read. Only people given the Review right can make "
        "decisions or edits.",
    ),
    shares.OWNER: (
        "Only the owner can do this",
        "This document was shared with you. Its owner is the only one who can delete it, "
        "change its settings, upload a new version or share it.",
    ),
}


def is_owner(job: Job, user: CurrentUser) -> bool:
    return job.user_id == user.id


def role_of(session: Session, job: Job, user: CurrentUser) -> str:
    """This person's right to a job `job_access` already let them see (`shares.role_of`)."""
    return shares.role_of(session, job, user) or VIEW


def restart_owner_clock(
    job: Job, user: CurrentUser, settings, request: Request | None = None
) -> None:
    """Restart the deletion clock (`retention.restart_clock`) when the owner acted. What a
    person the document was shared with does never keeps it longer (G1): retention is the
    owner's choice. With the request, the notice that follows the action says the new time."""
    if is_owner(job, user):
        note = retention.restart_clock_and_say(job, settings)
        if request is not None:
            say_also(request, note)


def restart_clocks(session: Session, jobs: list[Job], settings) -> list[Job]:
    """Those of `jobs` that are still there, read again, with their deletion clocks restarted: a
    file of several documents takes long enough to make for one of them to be deleted."""
    there = set()
    for job in sorted(jobs, key=lambda job: job.id):  # one order, so two requests cannot block
        if session.get(Job, job.id, with_for_update=True, populate_existing=True) is None:
            continue
        if not expired(job):
            retention.restart_clock(job, settings)
            there.add(job)
    return [job for job in jobs if job in there]


def _missing(session: Session, job_id: str, user: CurrentUser, job: Job | None) -> PageError:
    """The 404 for a job that cannot be shown. Its owner learns that it was deleted and
    why (an expired row still waiting for the purge, or the upload in their own usage
    events); anyone else learns nothing, not even that the id exists."""
    if job is not None and job.user_id == user.id:
        deleted_on, created = as_utc(job.retain_until), as_utc(job.created_at)
        kept = retention.span_words(deleted_on - created) if deleted_on and created else ""
        said = retention.deleted_line(deleted_on, created, kept)
        return PageError(404, *DELETED, template="job_deleted.html", context={"deleted_line": said})
    uploaded = events.uploaded_at(session, user.id, job_id) if job is None else None
    if uploaded is not None:
        said = retention.deleted_line(None, uploaded, "")
        return PageError(404, *DELETED, template="job_deleted.html", context={"deleted_line": said})
    return PageError(404, *NOT_FOUND)


def expired(job: Job, now: datetime | None = None) -> bool:
    retain_until = as_utc(job.retain_until)
    return retain_until is not None and retain_until <= (now or utcnow())


def require_done(job: Job) -> None:
    if job.status != JobStatus.DONE or not (job.html_stale or job.has_html):
        raise PageError(
            409,
            "Not ready yet",
            "This document has not finished converting, so there is nothing to show yet.",
            context={"job_id": job.id},
        )


def _out_of_date(job: Job) -> bool:
    """A review write marked the file out of date, or an older renderer made it."""
    if job.html_stale:
        return True
    return job.has_html and (job.html_version or 0) < assemble.RENDER_VERSION


# A render that finds the document changed under it (a review write, a new title, a new
# conversion came meanwhile) is made again from what is stored now, at most this many times in
# all; the last one holds the row, so nothing can change under it.
RENDER_TRIES = 3


def _moves(job: Job) -> tuple[str, int, int, int]:
    """What changes whenever anything a file is made from does: the job's status, the claims
    (a conversion replaces the result and the crops), the review writes, and the output's own
    count, which the title, the contact line and the language raise too."""
    return job.status, job.attempts or 0, job.result_version or 0, job.output_version or 1


def _unchanged(session: Session, job: Job) -> bool:
    """Is the row still as `job` was read?"""
    now = session.execute(
        select(Job.status, Job.attempts, Job.result_version, Job.output_version).where(
            Job.id == job.id
        )
    ).first()
    return now is not None and tuple(now) == _moves(job)


def _drawn(
    session: Session, job: Job, checked_on: date | None, audience: str = "student"
) -> tuple[str, DocumentResult]:
    """`job`'s page made from its stored result, and that result as the render left it: the one
    place where a request for a file draws it, with no connection held (`web.drawing`). Nothing is
    stored here: the callers ask for the row again before they store or serve."""
    from readablestem.web.review import rerender_job_html

    def stored_page() -> str | None:
        html = job.html  # read in the drawing, only when a picture is not in memory
        drawing.give_back(session)
        return html

    with drawing.turn(session, short=drawing.is_short(session, job)):
        crops, stored, _ = _crops(session, job.id), job.result_json or {}, job.pictures
        drawing.give_back(session)
        result = DocumentResult.model_validate(stored)
        with drafts.cleaned_equations(job.id):
            html = rerender_job_html(
                job, result, crops, checked_on=checked_on, audience=audience, page=stored_page
            )
    return html, result


def _remade(
    ctx: AppContext,
    session: Session,
    job: Job,
    asked: Callable[[], tuple[Job, output.ExportState]],
) -> bool:
    """Make `job`'s HTML file again (`_made_again`), unless another request has just done so. False
    when the caller is to read the job again.

    One request at a time makes a document's file. After its wait each reads the row again
    (`asked`), and finds the file made, or makes it of what is stored by then. After a release with
    a newer renderer, thirty people who opened the same 100 pages together each made them. When too
    many wait already, such a page is served as it is stored: only a file that a review write left
    out of date is refused. Who keeps the row does not wait: the request it would wait for may need
    the row to store the file."""
    if session.info.get(drawing.KEEPS_ROW):
        return _made_again(ctx, session, job)
    try:
        with drafts.alone(session, job.id):
            job, _ = asked()
            if job.status != JobStatus.DONE or not _out_of_date(job):
                return True
            made = _made_again(ctx, session, job)
            session.commit()  # before the next one looks
            return made
    except drawing.NoTurn:
        if job.html_stale:
            raise
        return True


def _made_again(ctx: AppContext, session: Session, job: Job) -> bool:
    """Make `job`'s HTML file from its stored result and store it. False when the row changed
    meanwhile: nothing is stored then.

    The store is one conditional UPDATE, only while the row still says everything the render
    was made from (`_moves`). What the list and the draft gate read of a result
    (`documents.list_facts`, `states.finished_facts`) is stored with it, as the render can open
    a decision (`decoration.settle`): the gate then answers for this file, not the one before."""
    status, attempts, result_version, output_version = _moves(job)  # before the render
    try:
        with (
            notation.in_force(ctx.factory, ctx.settings, job.id, session),
            figure_images.recorded() as pictures,
        ):
            html, result = _drawn(session, job, last_decision(session, job))
    except (SATimeoutError, ObjectDeletedError):
        raise  # the server is busy, or the document is gone: nothing is wrong with this page
    except Exception as exc:
        if job.html is None or not job.file_current:
            raise  # a review write changed the result: no stored page says what it says
        # Only the renderer is newer (or older: a rollback), or the file has no version line
        # yet. The stored page is still this result's page, so it is served as it was before
        # pages were made again; the failure is ours to read.
        log_exception(logger, "older_page_not_remade", exc, job_id=job.id)
        # The conversion's own page, stored when none could be made, only names its pictures.
        whole = figure_images.filled(job.html, lambda: _crops(session, job.id).values())
        set_committed_value(job, "html", whole)
        return True
    stored = result.model_dump(mode="json", exclude={"html"})
    still_open, title = documents.list_facts(stored, job.filename)
    made = {
        "html": html,
        "html_version": assemble.render_version(html),
        "pictures": pictures,
        "result_json": stored,
        "html_stale": False,
        "open_decisions": still_open,
        "result_title": title,
        "state_facts": None if still_open else states.finished_facts(stored),
    }
    if not rowcount(
        session.execute(
            update(Job)
            .where(
                Job.id == job.id,
                Job.status == status,
                Job.attempts == attempts,
                Job.result_version == result_version,
                Job.output_version == output_version,
            )
            .values(**made)
            .execution_options(synchronize_session=False)
        )
    ):
        return False
    for name, value in made.items():  # the row object says it without being written again
        set_committed_value(job, name, value)
    return True


class CurrentFile[T](NamedTuple):
    """What `current_file` read of a job: the row, its state, and `read`'s answer."""

    job: Job
    state: output.ExportState
    taken: T


def current_file[T](
    ctx: AppContext,
    session: Session,
    job_id: str,
    user: CurrentUser,
    allow: Callable[[Job, str], output.ExportState],
    read: Callable[[Job, output.ExportState], T],
) -> CurrentFile[T]:
    """The one way a route takes a finished document: brought up to date, allowed, and read,
    all from one version of it.

    `allow(job, role)` is the route's gate (`output.check`, `output.shown`, ...): it returns the
    state or raises the refusal. It is asked before anything is made, so a refusal costs no
    render, and again of the file that was made, so what leaves is what the gate allowed: the
    draft banner, the file's name, the open count, the confirm token and the person's right are
    all of the version served. `read(job, state)` takes what the route needs of it; it may
    render (`served_html`) but not write.

    A review write changes the stored result and only marks the file out of date
    (`Job.html_stale`): a run of clicks costs one render, made here when somebody asks for the
    file or for the checks of it. The student note's date is the day of the last decision, not
    of the render.

    A render holds no lock on the row and no connection (`_drawn`): a dense 100-page document
    takes seconds, a scanned one twenty, and every write to the job would wait that long, and
    every other page of the site once there are ten such renders. A write that comes meanwhile
    wins: the job is read, asked for and made again, and the last of `RENDER_TRIES` holds the
    row, so it always ends with the document as it is. No file of an earlier version is ever
    served. The session's work so far is committed before a render and after it, so call this
    before any write of the route's own.

    A page made by an older renderer is out of date too (`assemble.RENDER_VERSION`, written
    in the page's head): it is made again once from the stored result, so a fix to the
    sheet, the markup or the student words reaches documents converted before it. The
    stored elements and decisions are not touched; the stored checks become those of the
    new page. If that fails, the stored page is served as it is and the failure is logged
    (`older_page_not_remade`): a release must not turn a document that opened into an error."""

    def allowed(job: Job) -> output.ExportState:
        return allow(job, role_of(session, job, user))

    def asked(*, lock: bool = False) -> tuple[Job, output.ExportState]:
        job = job_access(session, job_id, user, VIEW, lock=lock, again=True)
        return job, allowed(job)

    for tries_left in range(RENDER_TRIES, 0, -1):
        last = tries_left == 1
        session.info[drawing.KEEPS_ROW] = last
        job, state = asked(lock=last)
        try:
            if job.status == JobStatus.DONE and _out_of_date(job):
                if not _remade(ctx, session, job, asked):
                    continue
                state = allowed(job)
            taken = read(job, state)
        except ObjectDeletedError:  # deleted while it waited to be drawn: `job_access` says so
            continue
        if last or _unchanged(session, job):
            # A share can be removed, or the document's time end, while the page waits or is drawn.
            job_access(session, job_id, user, VIEW)
            return CurrentFile(job, allowed(job), taken)
    raise RuntimeError("the job's row changed under a lock")


def served_html(ctx: AppContext, session: Session, job: Job, state: output.ExportState) -> str:
    """The HTML as it leaves, for a `job` whose file is up to date (what a route's `read` gives
    `current_file`).

    A finished file is the stored student file as it is. A draft is made again from the stored
    result in the checker's words (`assemble.CHECKER`: "Check it against the original." and
    the like), marked as a draft, and not stored: those sentences are written to the person
    who checks the file, so no stored page, student file or export of one holds them. If the
    page cannot be made again the stored one is served, marked, which has fewer notes and
    no other difference.

    A draft is made once for each version and kept in memory for a few minutes (`web.drafts`),
    by all it is made from: the row's versions (`_moves`), the renderer's, the count in its
    banner, the day of the last decision, and the job's run options, whose notation is the
    course's and changes with no write to the job."""
    if not state.draft:
        return job.html or ""
    kept = partial(drafts.page_of, session, job.id)
    return _draft(ctx, session, job, state, kept, lambda html: html)


def served_page(
    ctx: AppContext, session: Session, job: Job, state: output.ExportState, page: int
) -> bytes:
    """`served_html` with only what stands on the 0-based `page` of the PDF, as UTF-8. The review
    screen asks for one after the other, so the whole page is kept (`web.drafts`), a finished one
    too, with the places of the PDF's pages in it. The row's large columns are read only when it is
    not. A finished file is kept by the row's versions, its renderer's and `html_stale`: whatever
    writes another one changes one of them (`output.output_changed`, a claim, `_remade`, which after
    a failure stores the right file under the versions of the wrong one)."""

    def find(html: str) -> bytes:
        stored = job.result_json or {}
        drawing.give_back(session)  # a long page takes a moment to read
        first = min((e["page"] for e in stored.get("elements", [])), default=None)
        return places(html, stored.get("source_pages") or [], first)

    def kept(made_from: Hashable, make: Callable[[], str]) -> bytes:
        return one_page(*drafts.page_and_places(session, job.id, made_from, make, find), page)

    def cut(html: str) -> bytes:
        return one_page(html.encode("utf-8"), find(html), page)

    if state.draft:
        return _draft(ctx, session, job, state, kept, cut)
    if session.info.get(drawing.KEEPS_ROW):
        return cut(job.html or "")
    made_from = ("finished", *_moves(job), job.html_version, job.html_stale)
    return kept(made_from, lambda: job.html or "")


def _draft[T](
    ctx: AppContext,
    session: Session,
    job: Job,
    state: output.ExportState,
    kept: Callable[[Hashable, Callable[[], str]], T],
    whole: Callable[[str], T],
) -> T:
    """The draft `served_html` describes: `kept` takes it from the memory, by all it is made from,
    or has it made; `whole` is given one that is not to be kept."""
    from readablestem.pipeline.assemble import CHECKER

    try:
        checked_on = last_decision(session, job)

        def make() -> str:
            return output.marked(_drawn(session, job, checked_on, CHECKER)[0], state)

        with notation.in_force(ctx.factory, ctx.settings, job.id, session) as options:
            made_from = (
                *_moves(job),
                assemble.RENDER_VERSION,
                state.open_decisions,
                checked_on,
                None if options is None else options.model_dump_json(),
            )
            # Another request may be drawing it. Who keeps the row does not wait for that: the
            # other may need a connection to end.
            if session.info.get(drawing.KEEPS_ROW):
                return whole(make())
            return kept(made_from, make)
    except (SATimeoutError, ObjectDeletedError):
        raise
    except Exception as exc:
        log_exception(logger, "draft_page_not_remade", exc, job_id=job.id)
    return whole(output.marked(job.html or "", state))


# --------------------------------------------------------------------------- /app


def _pending_rows(
    ctx: AppContext, session: Session, user: CurrentUser, now: datetime
) -> list[dict[str, Any]]:
    """Files waiting for a choice: of their pages (too large, T3-3), or about their scanned
    pages (WS7.8, and a file of only such pages, `_hold_only_images`)."""
    return [
        {
            "id": row.id,
            "filename": row.filename,
            "pages": row.pages,
            "size_text": pending.size_text(row.size_bytes),
            "retain_until": as_utc(row.retain_until),
            "scans": pending.waits_for_scans(ctx.settings, row.pages, row.scans_json),
        }
        for row in pending.live(session, user.id, now)
    ]


def app_context(ctx: AppContext, user: CurrentUser) -> dict[str, Any]:
    closed = conversions_closed(ctx, user)
    spend_closed = closed is not None
    quota = access.page_quota(ctx.settings, user.access_tier)
    now = utcnow()
    with session_scope(ctx.factory) as session:
        # My documents as a to-do list (web/documents.py); expired jobs count as deleted.
        listing = documents.documents(session, user.id, now=now, budget_closed=spend_closed)
        left = pages_left(session, user.id, quota=quota, day=utc_today())
        covered = pages_covered(ctx, session, user)
        ready = documents.ready_newest_first(listing.rows)
        # The upload form's course choice (notation memory).
        courses = notation.list_courses(session, user.id)
        # The recorded sample document the person already has, if any (T3-9).
        sample_job = sample.live_sample(session, user.id, now)
        # "Keep my documents for 7 days by default" (Account): the 7-day box starts ticked.
        account = session.get(User, user.id)
        keep_default = bool(account is not None and account.keep_week_default)
        # Documents other people shared with this person's address (G1).
        shared = [
            {
                "id": item.id,
                "title": documents.display_title(
                    item.result_title, item.filename, item.title_override
                ),
                "role": shares.ROLE_WORDS.get(item.role, item.role),
                "owner": item.owner,
                "course": item.course,
            }
            for item in shares.shared_with(session, user, now)
        ]
        # Those reached through a course grant are listed under the course (and its owner, so
        # two courses with one name stay apart); the rest are listed as before.
        shared_courses: dict[tuple[str, str], list[dict]] = {}
        for row in shared:
            if row["course"]:
                shared_courses.setdefault((row["course"], row["owner"]), []).append(row)
        shared = [row for row in shared if not row["course"]]
        listing.pending = _pending_rows(ctx, session, user, now)
    kinds = office_convert.input_kinds(ctx.settings)
    return {
        "documents": listing,
        "shared_documents": shared,
        "shared_courses": [
            {"name": name, "owner": owner, "items": items}
            for (name, owner), items in shared_courses.items()
        ],
        "pages_left": left,
        "page_quota": quota,
        "pages_covered": covered,
        # A new account (open tier) is told its limits are the ones for new accounts.
        "new_account": access.is_open(user.access_tier),
        "spend_closed": spend_closed,
        # Only the pool for new accounts is used up: the notice says so (invited people
        # are unaffected, and never see it).
        "open_pool_closed": closed == "open",
        "own_share_closed": closed == "person",
        # Daily limits and today's budget start again then (shown in local time by app.js).
        "next_reset": next_day_start(now),
        "courses": courses,
        "sample_available": sample.available(),
        "sample_job": sample_job,
        "own_documents": any(not row.is_sample for row in listing.rows),
        "max_files": access.files_per_upload(user.access_tier),
        # The per-person upload rule, said once with the file types (`access`, `abuse`).
        "uploads_per_window": access.uploads_per_window(user.access_tier),
        "upload_window_minutes": access.upload_window_minutes(),
        "upload_limit_mb": ctx.settings.upload_limit_mb,
        "ready_documents": len(ready),
        # What "Download all" holds: the newest `bundle.limit` ready documents (routes/bundle.py
        # takes them in this order); the others are named on the page.
        "zip_rest": ready[bundle.limit("html") :],
        "zip_held_back": sum(
            1 for row in listing.rows if row.status == JobStatus.DONE and row.open_decisions
        ),
        "word_export": export_docx.available(),  # "Download all as Word" needs pandoc
        # Word (.docx) and PowerPoint (.pptx) files are made into a PDF (T3-30): the kinds
        # installed, named only when converted (ux-instructor row 21).
        **office_convert.office_context(kinds, ctx.word_source_on),
        # "Convert scanned or handwritten pages" is offered (ADR 0007, FEATURE_IMAGE_PAGES).
        "image_pages_offered": ctx.settings.feature_image_pages,
        # `.tex` files and zips of a LaTeX project are taken (FEATURE_LATEX_SOURCE).
        "latex_source": ctx.latex_source_on,
        "word_source": ctx.word_source_on,
        "keep_default": keep_default,
    }


@router.get("/app")
def app_home(request: Request, user: UserDep, revises: str = "") -> Response:
    ctx = get_ctx(request)
    if revises and _users_revision(ctx, user, revises) and _is_source_job(ctx, revises):
        return _upload_error_page(request, user, "revise_source", 400)
    context = app_context(ctx, user)
    if revises:
        context |= revision_context(ctx, user, revises)
    return render(request, "app.html", context)


def revision_context(ctx: AppContext, user: CurrentUser, job_id: str) -> dict[str, Any]:
    """The upload form for a revised version of one of the person's finished documents
    (T3-2): its title, and its course and exam choice as the form's starting values.
    Nothing when the document is not theirs, is gone or is not finished (a plain upload
    form, as without the link)."""
    if not JOB_ID.match(job_id):
        return {}
    with session_scope(ctx.factory) as session:
        job = session.get(Job, job_id)
        if (
            job is None
            or job.user_id != user.id
            or expired(job)
            or job.status != JobStatus.DONE
            or job.is_sample
        ):
            return {}
        title = documents.document_title(job).text
        return {
            "revises": {"id": job.id, "title": title, "filename": job.filename},
            "chosen_course": job.course_id or "",
            "exam_default": bool(job.exam_mode),
            "language_default": job.language or "",
            "image_pages_default": bool(job.image_pages),
        }


def _list_page(ctx: AppContext, user: CurrentUser, course_id: str | None) -> str:
    """The page that holds a documents list: the person's own course's, else "My documents".
    A course's address is built from the stored row's id, not from the address asked for."""
    if course_id:
        with session_scope(ctx.factory) as session:
            owned = notation.owned_course(session, course_id, user.id)
            if owned is not None:
                return f"/courses/{owned.id}"
    return "/app"


@router.get("/app/documents")
def app_documents(request: Request, user: UserDep, v: str = "", course: str = "") -> Response:
    """The documents list alone, polled by htmx while a document is waiting or
    converting. 204 (no swap) while nothing changed, so an open tab costs one small
    query every few seconds; when something did, the whole list, with a `<title>` that
    htmx moves into the tab title ("My documents (4 of 6 finished)")."""
    course_id = course if JOB_ID.match(course) else None
    ctx = get_ctx(request)
    if not poll.is_htmx(request):  # opened as a page: the page that holds the list
        return RedirectResponse(_list_page(ctx, user, course_id), status_code=303)
    spend_closed = conversions_closed(ctx, user) is not None
    now = utcnow()
    # The list of one course's documents (the course page, T3-4) polls with its own id.
    with session_scope(ctx.factory) as session:
        if v and v == documents.list_version(
            session, user.id, now=now, budget_closed=spend_closed, course_id=course_id
        ):
            return Response(status_code=204)
        listing = documents.documents(
            session, user.id, now=now, budget_closed=spend_closed, course_id=course_id
        )
        if not course_id:  # these belong to no course yet
            listing.pending = _pending_rows(ctx, session, user, now)
    context: dict[str, Any] = {
        "documents": listing,
        "list_url": f"/app/documents?course={course_id}" if course_id else "/app/documents",
    }
    context["page_title"] = listing.page_title  # htmx moves it into the tab title
    return render(request, "_documents.html", context)


def _upload_error_page(
    request: Request,
    user: CurrentUser,
    code: str,
    status: int,
    filename: str = "",
    pages: int | None = None,
    left: int | None = None,
    headers: dict[str, str] | None = None,
    course: str = "",
    revises: str = "",
    office: bool = False,
    estimated: bool = False,
    fields: Mapping[str, str] | None = None,
) -> Response:
    ctx = get_ctx(request)
    log_event(logger, "upload_rejected", code=code, office=office)
    message = upload_error_message(
        code, ctx, filename, pages, left, office=office, estimated=estimated, tier=user.access_tier
    )
    context = app_context(ctx, user)
    # The course chosen stays chosen (the form marks it only among the user's courses),
    # so the file chosen again is read with the course's notation.
    context["chosen_course"] = course
    # Everything else the person set stays set too: only the file has to be chosen again
    # (a browser cannot keep a chosen file across a refused form).
    if fields is not None:
        context["form_values"] = form_values(fields)
    if revises:  # the form stays the revised version's
        context |= revision_context(ctx, user, revises) | {"chosen_course": course}
    # With no pages left the form is replaced by a notice (app.html): the summary's link
    # goes there instead of to a file field that is not on the page.
    field_id = "upload-closed" if context["pages_left"] == 0 else "pdf"
    # The summary links to the field with a short line; the field says all of it.
    summary = message if field_id == "upload-closed" else upload_error_summary(message)
    if code in IMAGE_PAGE_REFUSALS and ctx.settings.feature_image_pages and field_id == "pdf":
        # The summary says what to do, and links to the box to tick (the file has to be
        # chosen again: a browser cannot keep a chosen file across a refused form).
        summary = (
            f"{filename or 'This file'} has only scanned or handwritten pages. Check “Convert "
            "scanned or handwritten pages” and choose the file again."
        )
        summary_field = "image_pages"
        context["open_convert"] = True  # the box to tick is in this group
    else:
        summary_field = field_id
    errors = [{"field_id": summary_field, "message": summary}]
    # A refused LaTeX upload links to the page that says what each of its messages means.
    help_link = "/help/latex" if code.startswith("source_") else ""
    context |= {
        "errors": errors,
        "field_errors": {"pdf": {"field_id": field_id, "message": message, "help": help_link}},
    }
    return render(request, "app.html", context, status_code=status, headers=headers)


def chosen_language(fields: Mapping[str, str]) -> str:
    """The upload form's "Language of the document": a tag the job page's control offers
    (`pipeline.language.LANGUAGE_NAMES`), or "" for "Detect it" and for anything else."""
    value = (fields.get("language") or "").strip()
    return value if value in languages.LANGUAGE_NAMES else ""


def form_values(fields: Mapping[str, str]) -> dict[str, Any]:
    """The upload form's options as the person sent them, to show the form again as it was."""
    return {
        "exam": fields.get("exam") == "on",
        "language": chosen_language(fields),
        "image_pages": fields.get("image_pages") == "on",
        "keep": fields.get("keep") == "on",
        "share": fields.get("share") == "on",
        "main_file": (fields.get("main_file") or "").strip()[:200],
    }


@router.post("/jobs", dependencies=[limited("upload")])
@submit_once("upload.create", from_form=False)
async def create_job(request: Request, user: UserDep) -> Response:
    ctx = get_ctx(request)
    if (closed := await run_in_threadpool(conversions_closed, ctx, user)) is not None:
        log_event(logger, "upload_rejected", code=CLOSED_CODES[closed])
        raise conversions_paused(closed, kept=False)
    if await run_in_threadpool(_storage_full, ctx):  # before the body is read
        log_event(logger, "upload_rejected", code="storage_full")
        wait = retry_after(stored_bytes.FULL_WAIT_S)
        raise PageError(
            503,
            STORAGE_FULL_TITLE,
            STORAGE_FULL_MESSAGE.format(hours=ctx.settings.retention_hours, wait=wait.words),
            headers={"Retry-After": wait.header},
        )
    declared = request.headers.get("content-length", "")
    size = int(declared) if declared.isdecimal() else None
    if (refused := await ctx.uploads.admit(user.id, size)) is not None:
        log_event(logger, "upload_rejected", code=f"upload_{refused}")
        raise upload_busy(refused)
    try:
        enforce(
            request, "upload_user", user.id, limit=access.uploads_per_window(user.access_tier)
        )  # before anything is read or any process starts
        request.state.upload_counted, request.state.upload_accepted = 1, 0
        return await _take_upload(request, ctx, user)
    finally:
        ctx.uploads.leave(user.id)
        # The per-person rule counts accepted files only: a refusal gives its count back.
        counted = getattr(request.state, "upload_counted", 0)
        accepted = getattr(request.state, "upload_accepted", 0)
        give_back(request, "upload_user", user.id, counted - accepted)


def _storage_full(ctx: AppContext) -> bool:
    with session_scope(ctx.factory) as session:
        return stored_bytes.global_full(session, ctx.settings)


# `deps.conversions_closed` as `upload_rejected` logs it.
CLOSED_CODES = {"daily": "spend_cap", "open": "open_pool", "person": "open_person"}


def conversions_paused(closed: str, *, kept: bool) -> PageError:
    """The page for an upload turned away because no model spend is left today
    (`deps.conversions_closed`): the day's cap, the pool for new accounts or this
    account's share. `kept`: the
    file is still waiting for its pages to be chosen. Both reset at the day's start, so the
    words and `Retry-After` are the time left to it."""
    nothing = "Nothing was started; this file is kept." if kept else "Nothing was uploaded."
    wait = retry_after()
    headers = {"Retry-After": wait.header}
    if closed == "open":
        return PageError(
            503,
            "Conversions for new accounts are paused for today",
            "New accounts have reached today's limit. Uploads from new accounts open again "
            f"{wait.words}. {nothing} "
            "Accounts that were invited are not affected.",
            headers=headers,
        )
    if closed == "person":
        return PageError(
            503,
            "You have reached today's limit for a new account",
            f"Your uploads open again {wait.words}. {nothing}",
            headers=headers,
        )
    return PageError(
        503,
        "Conversions are paused for today",
        f"The service has reached its daily limit. New uploads open again {wait.words}. {nothing}",
        headers=headers,
    )


def upload_busy(refused: str) -> PageError:
    """The page when the upload gate (web/uploads.py) turns someone away: `"busy"` (the
    server is taking as many as it will) or `"own_upload"` (one of theirs is still being
    checked)."""
    wait = retry_after(UPLOAD_BUSY_WAIT_S)
    headers = {"Retry-After": wait.header}
    if refused == "own_upload":
        return PageError(
            429,
            "Another upload of yours is still being checked",
            "A document you uploaded a moment ago, perhaps in another tab, is still being "
            f"checked. Try again {wait.words}: go back and upload this one again. Nothing was "
            "uploaded this time.",
            headers=headers,
        )
    return PageError(
        503,
        "Too many uploads right now",
        "Several documents are being uploaded at this moment. Try again "
        f"{wait.words}: go back and upload again. Nothing was uploaded.",
        headers=headers,
    )


@dataclass
class Placed:
    """What became of one file of an upload: queued as a job (`job_id`), kept for the
    person to choose its pages (`pending_id`), or refused (`code`, with the `status` and
    the page counts its message needs)."""

    filename: str
    pages: int = 0
    job_id: str = ""
    pending_id: str = ""
    code: str = ""
    status: int = 0
    # For "page_quota": the pages left today. For "storage_user": `pages` is the megabytes the
    # person stores and `left` their limit in MB (both saved with the answer, `upload_result`).
    left: int | None = None
    retry_after: str = ""
    office: bool = False  # the file was Word or PowerPoint, made into a PDF first (T3-30)
    estimated: bool = False  # `pages` is what the file counts as (a source), not a page count
    # Scanned and handwritten pages the box was not checked for (`page_type.ImagePageCount`
    # as a dict): kept as pictures, with the price of reading them said beside the document.
    scans: dict[str, int | str] | None = None


def _storage_placed(
    filename: str, exc: stored_bytes.StorageRefused | stored_bytes.StorageFull, office: bool = False
) -> Placed:
    """The answer for a file that did not fit what the person (or the service) may store,
    whatever kind of file it is: PDF, Word, PowerPoint or LaTeX source."""
    if isinstance(exc, stored_bytes.StorageFull):
        log_event(logger, "upload_rejected", code="storage_full")
        return Placed(
            filename,
            code="storage_full",
            status=503,
            retry_after=retry_after(stored_bytes.FULL_WAIT_S).header,
            office=office,
        )
    log_event(logger, "upload_rejected", code="storage_user")
    return Placed(
        filename, exc.used_mb, code="storage_user", status=413, left=exc.limit_mb, office=office
    )


# How long the probes of one upload may take in all: each file has its own 30 s, but ten
# files that hang must not hold the person's upload slot for five minutes, after which Railway
# closes a request that sends nothing (docs/deploy-railway.md, "Request size"). Long enough for
# thirty files of 10 s checked two at once. The time of a check that was run again
# (`ChecksAhead.lost_s`, about 30 s, once an upload) comes on top.
INSPECT_BUDGET_S = 180.0
# Word and PowerPoint files of one upload are made into PDFs one after another, each in the
# time `OFFICE_TIMEOUT_S` allows; together they get this long, so ten slow files cannot hold
# the request for fifteen minutes. A file the time ran out for is refused, not queued.
OFFICE_BUDGET_S = 180.0
# How long an upload that needs the sandbox waits for the start-up probe, which ends about 8 s
# after a start. With `uploads.PLACE_WAIT_S` and `INSPECT_BUDGET_S` it stays under the 5 minutes.
PROBE_WAIT_S = 30.0


async def _take_upload(request: Request, ctx: AppContext, user: CurrentUser) -> Response:
    """Read, check and store an upload of one or several files (inside the upload gate)."""
    s = ctx.settings
    declared = request.headers.get("content-length", "")
    if declared.isdecimal():  # a body that cannot fit what the person may still store is not read
        refused = await run_in_threadpool(
            _storage_refusal, request, ctx, user, int(declared) - FORM_OVERHEAD_BYTES
        )
        if refused is not None:
            return refused
    try:
        form = await read_upload_form(
            request,
            max_bytes=s.upload_limit_bytes,
            max_total_bytes=s.upload_limit_bytes,
            max_files=access.files_per_upload(user.access_tier),
            body=ctx.uploads.bodies[user.id],
        )
    except UploadRejected as exc:
        return await run_in_threadpool(_upload_error_page, request, user, exc.code, exc.status_code)
    if not csrf_valid(request, form.fields.get(CSRF_FIELD)):
        raise CsrfFailed()
    # Course choice (notation memory): one of the user's own courses, or none.
    course_id = form.fields.get("course") or None
    chosen = course_id or ""
    # A revised version of one of the person's documents (T3-2): its decisions are carried
    # over when this one has been converted. Checked now, before the file is opened.
    revises = form.fields.get("revises") or None

    def refuse(code: str, status: int = 400, filename: str = "") -> Any:
        return run_in_threadpool(
            partial(
                _upload_error_page,
                request,
                user,
                code,
                status,
                filename,
                course=chosen,
                revises="" if code == "revise_source" else revises or "",  # no revise form
                fields=form.fields,
            )
        )

    if revises is not None and not await run_in_threadpool(_users_revision, ctx, user, revises):
        return await refuse("unknown_revision", 400, form.filename)
    if revises is not None and await run_in_threadpool(_is_source_job, ctx, revises):
        return await refuse("revise_source", 400, form.filename)
    if revises is not None and len(form.files) > 1:
        return await refuse("revise_one_file")
    if not form.files:
        return await refuse("missing_file")
    if course_id is not None and not await run_in_threadpool(_users_course, ctx, user, course_id):
        return await run_in_threadpool(_course_error_page, request, user, form.fields)
    for _ in form.files[1:]:  # every file after the first is an upload for the rate limits
        enforce(request, "upload_user", user.id, limit=access.uploads_per_window(user.access_tier))
        request.state.upload_counted += 1
    mode = retention.mode_for_upload(
        keep=form.fields.get("keep") == "on", share=form.fields.get("share") == "on"
    )
    # "Exam or quiz": figures are described without giving answers (T1-14).
    exam = form.fields.get("exam") == "on"
    language = chosen_language(form.fields) or None
    # "Convert scanned or handwritten pages" (ADR 0007): offered by FEATURE_IMAGE_PAGES, used
    # only for a file whose probe finds such pages.
    image_pages = s.image_pages_for(form.fields.get("image_pages") == "on")
    main_file = (form.fields.get("main_file") or "").strip()[:200] or None
    # Before it takes a place: those that wait here keep nobody else's file from being checked.
    if revises is None and any(_needs_sandbox(s, file) for file in form.files):
        await ctx.sandbox.answered(PROBE_WAIT_S)
    if not await ctx.uploads.place(user.id):
        log_event(logger, "upload_rejected", code="upload_busy")
        raise upload_busy("busy")
    placed = await run_in_threadpool(
        _place_files,
        ctx,
        user,
        form.files,
        mode,
        course_id,
        exam,
        revises,
        image_pages,
        main_file,
        language,
    )
    request.state.upload_accepted = sum(1 for item in placed if item.job_id or item.pending_id)
    if len(placed) == 1:
        return await _answer_one(request, user, placed[0], chosen, revises or "", form.fields)
    return await run_in_threadpool(_results_redirect, ctx, user, placed)


def _needs_sandbox(s: Settings, file: UploadedFile) -> bool:
    """Whether `_place_source` or `_place_word` would take the file once the sandbox has passed."""
    if s.feature_latex_source and source_intake.kind_of(file.filename, file.data):
        return True
    return s.feature_word_source and file.data.startswith(b"PK\x03\x04")


def _storage_refusal(
    request: Request, ctx: AppContext, user: CurrentUser, incoming: int
) -> Response | None:
    """The page for an upload whose body is more than the person may still store (their limit,
    or the service's: `storage.check_room`), or None. `incoming` is what the body's declared
    length leaves for the files once the form's own fields are taken off, so a file that would
    have fitted is never turned away; the words are those of a file refused after being read."""
    try:
        with session_scope(ctx.factory) as session:
            stored_bytes.check_room(session, ctx.settings, user.id, max(incoming, 0))
    except stored_bytes.StorageRefused as exc:
        log_event(logger, "upload_rejected", code="storage_user")
        return _upload_error_page(
            request, user, "storage_user", 413, pages=exc.used_mb or None, left=exc.limit_mb
        )
    except stored_bytes.StorageFull:
        log_event(logger, "upload_rejected", code="storage_full")
        return _upload_error_page(
            request,
            user,
            "storage_full",
            503,
            headers={"Retry-After": retry_after(stored_bytes.FULL_WAIT_S).header},
        )
    return None


def _place_files(
    ctx: AppContext,
    user: CurrentUser,
    files: list[UploadedFile],
    mode: str,
    course_id: str | None,
    exam: bool,
    revises: str | None,
    image_pages: bool = False,
    main_file: str | None = None,
    language: str | None = None,
) -> list[Placed]:
    """Check each file and queue it, or keep it for choosing its pages, or say why not.
    A refusal of one file does not stop the others: each is its own document. The files are
    placed in order; the checks of an upload of PDFs alone run a few at once (`ChecksAhead`)."""
    s = ctx.settings

    # With the offer on, the probe counts the scanned and handwritten pages
    # (`page_type.ImagePageCount`): they are read when asked, and said when not.
    def check(data: bytes, timeout_s: float) -> Checked:
        return inspect_upload(
            data,
            max_pages=s.source_page_limit,
            timeout_s=timeout_s,
            allow_image_pages=bool(s.feature_image_pages and image_pages),
            count_image_pages=s.feature_image_pages,
            max_bytes=s.upload_limit_bytes,
        )

    # A Word, PowerPoint or LaTeX file has steps with their own clocks before (or instead of)
    # the check; checks beside those would take their time, so such an upload has none.
    pdfs = [file.data for file in files if looks_like_pdf(file.data)]
    with ChecksAhead(ctx.uploads, pdfs if len(pdfs) == len(files) else [], check) as checks:
        return _place_each(
            ctx,
            user,
            files,
            mode,
            course_id,
            exam,
            revises,
            image_pages,
            main_file,
            language,
            checks,
        )


def _place_each(
    ctx: AppContext,
    user: CurrentUser,
    files: list[UploadedFile],
    mode: str,
    course_id: str | None,
    exam: bool,
    revises: str | None,
    image_pages: bool,
    main_file: str | None,
    language: str | None,
    checks: ChecksAhead,
) -> list[Placed]:
    """`_place_files`, one file after the other, each with its answer from `checks`."""
    s = ctx.settings
    deadline = time.monotonic() + INSPECT_BUDGET_S
    office_left = OFFICE_BUDGET_S
    placed: list[Placed] = []
    for file in _without_repeats(files, placed):
        # A LaTeX source (a .tex file or a zip of a project) is converted by LaTeXML in a
        # sandbox (`readablestem.source`); it has its own checks and never becomes a PDF.
        if s.feature_latex_source and source_intake.kind_of(file.filename, file.data):
            placed.append(
                _place_source(
                    ctx, user, file, mode, course_id, exam, revises, main_file, len(files), language
                )
            )
            continue
        # A Word file the reader takes (`FEATURE_WORD_SOURCE`) is read from the file itself:
        # no PDF is made. Anything it will not take goes on as below.
        if s.feature_word_source:
            word = _place_word(
                ctx, user, file, mode, course_id, exam, revises, len(files), language
            )
            if word is not None:
                placed.append(word)
                continue
        # A Word or PowerPoint file is made into a tagged PDF first (T3-30); from here on the
        # PDF is what is probed, stored, split into parts and converted, as for any upload.
        data, office, census = file.data, False, None
        try:
            if is_office_upload(file.data) and office_convert.input_kinds(s):
                office = True
                if office_left < 5.0:
                    raise UploadRejected("office_budget")
                started = time.monotonic()
                try:
                    data, census = _office_to_pdf(
                        ctx, file.data, timeout_s=min(s.office_timeout_s, office_left)
                    )
                finally:
                    spent = time.monotonic() - started
                    office_left -= spent
                    deadline += spent  # the probes keep their own time
            remaining = deadline + checks.lost_s - time.monotonic()
            if remaining < 1.0:
                raise UploadRejected("too_slow")  # the files before it took the upload's time
            limit_s = min(INSPECT_TIMEOUT_S, remaining)
            # what was sent: the size the person's limit is judged by (the moved bytes that are
            # stored are about as large, and at most `structure_move.moved_cap`)
            uploaded_size = len(data)
            if uploaded_size > s.upload_limit_bytes:  # the PDF made from a Word file can be big
                raise UploadRejected("too_large")
            # The PDF is moved first (`core.structure_move`: its structure tree to a private key,
            # so MuPDF never runs a page of it with a tree to walk) and the moved bytes are what
            # is stored.
            pages, found, data = checks.take(data, limit_s)
            may_have = bool(s.feature_image_pages and image_pages and found.possible)
            convert_images = image_pages and may_have
        except UploadRejected as exc:
            held = None
            if exc.code in IMAGE_PAGE_REFUSALS and s.feature_image_pages and revises is None:
                held = _hold_only_images(
                    ctx,
                    user,
                    file.filename,
                    data,
                    exc.code,
                    deadline + checks.lost_s,
                    checks,
                    mode,
                    course_id,
                    exam,
                    office=census.to_json() if census else None,
                    language=language,
                )
            if held is not None:
                held.office = office
                placed.append(held)
                continue
            placed.append(
                Placed(
                    file.filename,
                    exc.pages or 0,
                    code=exc.code,
                    status=exc.status_code,
                    retry_after=retry_after(OFFICE_BUSY_WAIT_S).header
                    if exc.code == "office_busy"
                    else "",
                    office=office,
                )
            )
            continue
        too_big = uploaded_size > max_upload_bytes(s.max_upload_mb)
        # Scanned and handwritten pages the box was not checked for (`scans_note` says them).
        scans = asdict(found) if found.possible and not convert_images else None
        if pages > s.max_pages_per_job or too_big:
            placed.append(
                _keep_for_parts(
                    ctx,
                    user,
                    UploadedFile(file.filename, data),
                    pages,
                    mode,
                    course_id,
                    exam,
                    revises,
                    convert_images,
                    office=census.to_json() if census else None,
                    scans=scans,
                    language=language,
                )
            )
            placed[-1].office = office
            continue
        if scans and found.mostly(pages) and revises is None:
            # More than half the pages are scans or handwriting: the file waits for the
            # person's choice before anything is converted or counted (WS7.8). When it cannot
            # wait (the room for waiting files is full), it is converted as for any file.
            held = _keep_for_parts(
                ctx,
                user,
                UploadedFile(file.filename, data),
                pages,
                mode,
                course_id,
                exam,
                revises,
                convert_images,
                office=census.to_json() if census else None,
                scans=scans,
                language=language,
            )
            if held.pending_id:
                held.office = office
                placed.append(held)
                continue
        try:
            job_id = store_job(
                ctx.factory,
                s,
                user.id,
                file.filename,
                data,
                pages,
                mode,
                course_id=course_id,
                exam=exam,
                language=language,
                image_pages=convert_images,
                revises=revises,
                now=utcnow(),
                office=census.to_json() if census else None,
                moved=True,  # `data` is what `inspect_upload` gave: the move's bytes
            )
        except TooManyJobs as exc:
            placed.append(
                Placed(file.filename, code=exc.code, status=429, retry_after="60", office=office)
            )
            continue
        except (stored_bytes.StorageRefused, stored_bytes.StorageFull) as exc:
            placed.append(_storage_placed(file.filename, exc, office))
            continue
        except QuotaRefused as exc:
            placed.append(
                Placed(
                    file.filename,
                    exc.pages,
                    code="page_quota",
                    status=429,
                    left=exc.left,
                    retry_after=retry_after().header,
                    office=office,
                )
            )
            continue
        ctx.wake_worker()
        log_event(
            logger,
            "job_created",
            job_id=job_id,
            pages=pages,
            opt_in=mode == "dev",
            retention=mode,
            files=len(files),
        )
        events.record_upload(
            ctx.factory, s, user_id=user.id, job_id=job_id, data=file.data, pages=pages
        )
        # Pages kept as pictures for want of the box are said at once (`scans_note`).
        placed.append(Placed(file.filename, pages, job_id=job_id, office=office, scans=scans))
    return placed


def _without_repeats(files: list[UploadedFile], placed: list[Placed]) -> Iterator[UploadedFile]:
    """The files in order. A file whose bytes are those of one before it in the same upload is
    converted once: the repeat is a refusal, so its pages are not counted again."""
    seen: set[bytes] = set()
    for file in files:
        digest = hashlib.sha256(file.data).digest()
        if digest in seen:
            placed.append(Placed(file.filename, code="duplicate_file", status=400))
            continue
        seen.add(digest)
        yield file


# The upload route's status for each refusal of a LaTeX source (`source.intake`).
SOURCE_STATUS = {"source_zip_limits": 413, "source_unavailable": 503}


def _place_source(
    ctx: AppContext,
    user: CurrentUser,
    file: UploadedFile,
    mode: str,
    course_id: str | None,
    exam: bool,
    revises: str | None,
    main_file: str | None,
    files: int,
    language: str | None = None,
) -> Placed:
    """Check a `.tex` or `.zip` and queue it as a job, or say why not. The pages counted
    against the day's quota are an estimate made from the source (`source.intake`)."""
    s = ctx.settings
    if revises is not None:
        return Placed(file.filename, code="source_revises", status=400)
    if not (latexml.installed() and sandbox.available() and ctx.sandbox.allows_source()):
        return Placed(file.filename, code="source_unavailable", status=503, retry_after="3600")
    try:
        info = source_intake.inspect(
            file.filename,
            file.data,
            main=main_file,
            max_pages=s.max_pages_per_job,
        )
    except source_intake.SourceRefused as exc:
        return Placed(file.filename, code=exc.code, status=SOURCE_STATUS.get(exc.code, 422))
    blob = source_envelope.wrap(info.kind, file.filename, info.main, file.data)
    try:
        job_id = store_job(
            ctx.factory,
            s,
            user.id,
            file.filename,
            blob,
            info.pages,
            mode,
            course_id=course_id,
            exam=exam,
            language=language,
            now=utcnow(),
            media_type=SOURCE_MEDIA_TYPES[info.kind],
        )
    except TooManyJobs as exc:
        return Placed(file.filename, code=exc.code, status=429, retry_after="60")
    except (stored_bytes.StorageRefused, stored_bytes.StorageFull) as exc:
        return _storage_placed(file.filename, exc)
    except QuotaRefused as exc:
        return Placed(
            file.filename, exc.pages, code="page_quota", status=429, left=exc.left,
            retry_after=retry_after().header, estimated=True,
        )  # fmt: skip
    ctx.wake_worker()
    log_event(
        logger, "job_created", job_id=job_id, pages=info.pages, source=info.kind,
        opt_in=mode == "dev", retention=mode, files=files,
    )  # fmt: skip
    return Placed(file.filename, info.pages, job_id=job_id)


def _place_word(
    ctx: AppContext,
    user: CurrentUser,
    file: UploadedFile,
    mode: str,
    course_id: str | None,
    exam: bool,
    revises: str | None,
    files: int,
    language: str | None = None,
) -> Placed | None:
    """A `.docx` the Word reader takes, queued as a source job (`source.docx_reader`), or None:
    the file goes the PDF route instead (a revision, a file that is not a Word file, no sandbox
    or pandoc here, one the reader's gate cannot read, or one longer than a job takes; the PDF route
    has its own gate and says why when it refuses too). A file the gate calls unsafe is refused
    here and does not go on to LibreOffice. Pages are counted from the file's
    characters and pictures (`docx_package.Facts.pages`)."""
    s = ctx.settings
    if (
        revises is not None
        or not file.data.startswith(b"PK\x03\x04")
        or not (pandoc_step.installed() and sandbox.available() and ctx.sandbox.allows_source())
    ):
        return None
    try:
        census, pages = check_word_isolated(file.data)
    except UploadRejected as exc:
        if exc.code == "office_unsafe":  # unsafe for the reader is unsafe for LibreOffice too
            return Placed(file.filename, code=exc.code, status=exc.status_code, office=True)
        return None
    if census.kind != "docx" or pages > s.max_pages_per_job:
        return None  # a long file is split into parts by pages, which only the PDF route can do
    blob = source_envelope.wrap("docx", file.filename, None, file.data)
    try:
        job_id = store_job(
            ctx.factory,
            s,
            user.id,
            file.filename,
            blob,
            pages,
            mode,
            course_id=course_id,
            exam=exam,
            language=language,
            now=utcnow(),
            media_type=SOURCE_MEDIA_TYPES["docx"],
            office=replace(census, read_from_file=True).to_json(),
        )
    except TooManyJobs as exc:
        return Placed(file.filename, code=exc.code, status=429, retry_after="60")
    except (stored_bytes.StorageRefused, stored_bytes.StorageFull) as exc:
        return _storage_placed(file.filename, exc)
    except QuotaRefused as exc:
        return Placed(
            file.filename, exc.pages, code="page_quota", status=429, left=exc.left,
            retry_after="3600", estimated=True,
        )  # fmt: skip
    ctx.wake_worker()
    log_event(
        logger, "job_created", job_id=job_id, pages=pages, source="docx",
        opt_in=mode == "dev", retention=mode, files=files,
    )  # fmt: skip
    return Placed(file.filename, pages, job_id=job_id)


SOURCE_MEDIA_TYPES = {
    "tex": SOURCE_MEDIA_PREFIX + "tex",
    "zip": SOURCE_MEDIA_PREFIX + "zip",
    "docx": SOURCE_MEDIA_PREFIX + "docx",
}


def _hold_only_images(
    ctx: AppContext,
    user: CurrentUser,
    filename: str,
    data: bytes,
    code: str,
    deadline: float,
    checks: ChecksAhead,
    mode: str,
    course_id: str | None,
    exam: bool,
    *,
    office: dict | None,
    language: str | None,
) -> Placed | None:
    """A file of only scanned or handwritten pages sent without the box checked (`code`, one of
    `pdf_probe.IMAGE_PAGE_REFUSALS`) is held, as a file over the limits is (`web.pending`), and
    its page asks for the pages to be read with one button: the file is not asked for again
    (ux-instructor row 7). Nothing is converted or counted until then. The probe is run again
    accepting such pages, for the count and the moved bytes that are stored. None where it
    cannot be held (over the limits for one document, the room for waiting files full, the time
    used up): the refusal stands, and it says what to check."""
    s = ctx.settings
    remaining = deadline - time.monotonic()
    if remaining < 1.0:
        return None

    def accepting(data: bytes, timeout_s: float) -> Checked:
        return inspect_upload(
            data,
            max_pages=s.source_page_limit,
            timeout_s=timeout_s,
            allow_image_pages=True,
            count_image_pages=True,
            max_bytes=s.upload_limit_bytes,
        )

    try:
        pages, found, moved = checks.take(data, min(INSPECT_TIMEOUT_S, remaining), accepting)
    except UploadRejected:
        return None
    if pages > s.max_pages_per_job or len(data) > max_upload_bytes(s.max_upload_mb):
        return None
    scans = asdict(found) | {pending.ONLY_IMAGES: code}
    held = _keep_for_parts(
        ctx,
        user,
        UploadedFile(filename, moved),
        pages,
        mode,
        course_id,
        exam,
        None,
        office=office,
        scans=scans,
        language=language,
    )
    return held if held.pending_id else None


def _keep_for_parts(
    ctx: AppContext,
    user: CurrentUser,
    file: UploadedFile,
    pages: int,
    mode: str,
    course_id: str | None,
    exam: bool,
    revises: str | None,
    image_pages: bool = False,
    office: dict | None = None,
    scans: dict[str, int | str] | None = None,
    language: str | None = None,
) -> Placed:
    """A file over the page or size limit is kept for the person to choose its pages
    (T3-3, `web.pending`); nothing is converted or counted until they do. `scans`: the count of
    scanned and handwritten pages, kept with it so the page it waits on says them (WS7.8)."""
    if revises is not None:
        return Placed(file.filename, pages, code="revision_too_large", status=422)
    try:
        with session_scope(ctx.factory) as session:
            row = pending.create(
                session,
                ctx.settings,
                user_id=user.id,
                filename=file.filename,
                data=file.data,
                pages=pages,
                mode=mode,
                course_id=course_id,
                exam=exam,
                language=language,
                image_pages=image_pages,
                office=office,
                scans=scans,
            )
            pending_id = row.id
    except pending.TooManyPending:
        return Placed(file.filename, pages, code="too_many_pending", status=429, retry_after="60")
    except stored_bytes.StorageRefused as exc:
        log_event(logger, "upload_rejected", code="storage_user")
        return Placed(
            file.filename, exc.used_mb, code="storage_user", status=413, left=exc.limit_mb
        )
    except stored_bytes.StorageFull:
        log_event(logger, "upload_rejected", code="storage_full")
        return Placed(
            file.filename,
            code="storage_full",
            status=503,
            retry_after=retry_after(stored_bytes.FULL_WAIT_S).header,
        )
    log_event(logger, "upload_kept_for_parts", pending_id=pending_id, pages=pages)
    return Placed(file.filename, pages, pending_id=pending_id, scans=scans)


async def _answer_one(
    request: Request,
    user: CurrentUser,
    item: Placed,
    chosen: str,
    revises: str,
    fields: Mapping[str, str] | None = None,
) -> Response:
    """The answer to an upload of one file: its job page, the page for choosing its pages,
    or the upload form again with the reason."""
    if item.job_id:
        if note := scans_note(get_ctx(request).settings, item):
            flash(request, note, undo=False)
        return RedirectResponse(f"/jobs/{item.job_id}", status_code=303)
    if item.pending_id:
        return RedirectResponse(f"/uploads/{item.pending_id}", status_code=303)
    headers = {"Retry-After": item.retry_after} if item.retry_after else None
    return await run_in_threadpool(
        partial(
            _upload_error_page,
            request,
            user,
            item.code,
            item.status,
            item.filename,
            item.pages or None,
            left=item.left,
            headers=headers,
            course=chosen,
            revises=revises,
            office=item.office,
            estimated=item.estimated,
            fields=fields,
        )
    )


def scans_note(settings: Settings, item: Placed) -> str:
    """What is said of a document's scanned and handwritten pages when the box was not
    checked: how many, that they stay pictures, and the limit when they are over it ("" when it
    has none). The upload's answer and the batch page's row both say it, from the stored counts."""
    if not item.scans or not settings.feature_image_pages:
        return ""
    return outcome_words.image_pages_offer(pending.image_count(item.scans), settings)


def _results_redirect(ctx: AppContext, user: CurrentUser, placed: list[Placed]) -> Response:
    """The answer to an upload of several files: the outcome of each is stored for a short
    time (`web.upload_result`) and the person is sent to the page that shows it. A redirect
    and not the page itself, so refreshing the page cannot upload the files again."""
    for item in placed:
        if item.code:
            log_event(logger, "upload_rejected", code=item.code)
    with session_scope(ctx.factory) as session:
        result_id = upload_result.store(session, user.id, [asdict(item) for item in placed])
    return RedirectResponse(f"/app/batch/{result_id}", status_code=303)


@router.get("/app/upload/{result_id}")
def upload_results_page(request: Request, result_id: str, user: UserDep) -> Response:
    """The old address of the answer to an upload of several files (before the batch page):
    the same page, now `/app/batch/{id}` (`routes/batch.py`). Someone else's, a stale and a
    malformed id answer the same 404 as there."""
    known = JOB_ID.match(result_id) is not None
    with session_scope(get_ctx(request).factory) as session:
        # The redirect is built from the stored row's id, not from the address asked for.
        found = upload_result.stored_id(session, user.id, result_id) if known else None
    if found is None:
        raise PageError(404, *UPLOAD_RESULT_GONE)
    return RedirectResponse(f"/app/batch/{found}", status_code=303)


UPLOAD_RESULT_GONE = (
    "This answer is no longer kept",
    "The answer to an upload is kept for an hour. Your documents are on My documents.",
)


def _office_to_pdf(
    ctx: AppContext, data: bytes, *, timeout_s: float | None = None
) -> tuple[bytes, office_convert.Census]:
    """A Word or PowerPoint upload as PDF bytes with its census (`web.office_convert`);
    `UploadRejected` when this server cannot take it."""
    s = ctx.settings
    soffice = office_convert.soffice_command(s.soffice_path)
    if not office_convert.input_kinds(s):
        raise UploadRejected("office_unavailable")
    return convert_office_isolated(
        data, soffice=soffice, timeout_s=s.office_timeout_s if timeout_s is None else timeout_s
    )


def _job_course(
    request: Request, job_id: str, user: CurrentUser, job: JobView
) -> dict[str, Any] | None:
    """The course the job is read for, for the job page: its id and name, and `applied`, the
    symbols the conversion was handed ("bold d is a vector"; None where no record was kept).
    Only its owner and a person who reviews it get it (`views.audience_of`);
    the owner alone gets the link to the course (`id`)."""
    ctx = get_ctx(request)
    if job.audience == "reader":
        return None
    with session_scope(ctx.factory) as session:
        stored = job_access(session, job_id, user, VIEW)
        course = notation.job_course(session, stored)
    if course is None and job.notation_applied is None:
        return None
    return {
        "id": course.id if course is not None and job.is_owner else None,
        "name": course.name if course is not None else None,
        "applied": job.notation_applied,
    }


def _job_suggestions(request: Request, job_id: str, user: CurrentUser) -> dict[str, Any]:
    """The notation this finished document uses that its course does not have (T3-12),
    for the job page's suggestion form; empty without a course or when there is
    nothing to add."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, VIEW)
        course = notation.job_course(session, job) if is_owner(job, user) else None
        if course is None:
            return {}
        rows = notation.course_suggestions(session, course, job)
        if not rows:
            return {}
        return {
            "suggestions": rows,
            "suggest_job": job.id,
            "meanings": notation.MEANINGS,
        }


def _users_course(ctx: AppContext, user: CurrentUser, course_id: str) -> bool:
    if not JOB_ID.match(course_id):
        return False
    with session_scope(ctx.factory) as session:
        return notation.owned_course(session, course_id, user.id) is not None


def _is_source_job(ctx: AppContext, job_id: str) -> bool:
    """The finished document was read from a source file (`DocumentResult.origin`)."""
    with session_scope(ctx.factory) as session:
        job = session.get(Job, job_id)
        origin = ((job.result_json if job is not None else None) or {}).get("origin", "pdf")
        return origin != "pdf"


def _users_revision(ctx: AppContext, user: CurrentUser, job_id: str) -> bool:
    """The id is one of the person's finished documents that is still kept."""
    if not JOB_ID.match(job_id):
        return False
    with session_scope(ctx.factory) as session:
        job = session.get(Job, job_id)
        return (
            job is not None
            and job.user_id == user.id
            and not expired(job)
            and job.status == JobStatus.DONE
            and not job.is_sample
        )


def _course_error_page(
    request: Request, user: CurrentUser, fields: Mapping[str, str] | None = None
) -> Response:
    """The upload form again when its course is not one of the user's (deleted meanwhile
    in another tab, or a changed form). Nothing was uploaded."""
    ctx = get_ctx(request)
    log_event(logger, "upload_rejected", code="unknown_course")
    message = "That course was not found. Choose one of your courses, or \u201cNo course\u201d."
    errors = [{"field_id": "course", "message": message}]
    context = app_context(ctx, user) | {"errors": errors, "field_errors": {"course": errors[0]}}
    if fields is not None:
        context["form_values"] = form_values(fields)
    return render(request, "app.html", context, status_code=400)


# --------------------------------------------------------------------------- status


def load_job_status(request: Request, job_id: str, user: CurrentUser) -> JobView:
    """The job's view model with the job page's data and its state (`web.states`), from one
    version of the job (`current_file`), whatever state it is in."""
    ctx = get_ctx(request)

    def viewed(job: Job, _state: output.ExportState) -> JobView:
        # Today's budget matters to a waiting job and to the parts listed beside one.
        waits = job.status == JobStatus.QUEUED or bool(job.part_group)
        closed = waits and conversions_closed(ctx, user, session) is not None
        return job_view(
            session,
            job,
            with_page=True,
            role=shares.role_of(session, job, user) or VIEW,
            context=states.Context(budget_closed=closed, settings=ctx.settings),
            at_once=ctx.settings.conversions_at_once,
        )

    with session_scope(ctx.factory) as session:
        try:
            return current_file(
                ctx, session, job_id, user, lambda job, _role: output.export_state(job), viewed
            ).taken
        except ValidationError:  # a newer version's result, with a change its file does not have
            job = job_access(session, job_id, user, VIEW)
            return viewed(job, output.export_state(job))


def status_context(request: Request, job: JobView) -> dict[str, Any]:
    """What `_job_status.html` needs. `status_version` changes whenever the fragment
    would look different, the state included (htmx polling answers 204 until then)."""
    state = job.state
    assert state is not None  # `load_job_status` always works it out
    version = f"{job.version}-{state.key}"
    # The model provider is not answering right now (T3-1, `web.provider_health`): said on a
    # document that is waiting or converting, and beside "Try again". The status version
    # changes with it, so a page left open hears when it starts and stops.
    down = get_ctx(request).provider_health().is_down()
    if down:
        version += "-down"
    # The worker is stuck or stopped (`health.worker_paused`): said beside a waiting or
    # converting document's state, and heard when it starts and stops, as the provider is.
    paused = not job.finished and worker_paused(get_ctx(request))
    if paused:
        version += "-paused"
    return {
        "job": job,
        "state": state,
        "status_version": version,
        "provider_down": down,
        "paused_sentence": outcome_words.CONVERSIONS_PAUSED if paused else "",
    }


def job_page_context(
    request: Request, job_id: str, user: CurrentUser, job: JobView
) -> dict[str, Any]:
    """Everything the job page prints beyond the status box: the page itself, and the body a
    finished job sends in place of the waiting one (`job_status`)."""
    context = status_context(request, job)
    context["course"] = _job_course(request, job_id, user, job)  # notation memory
    context |= _job_suggestions(request, job_id, user)  # notation found in the document
    context["after_download"] = after_download_state(request, job_id, user)  # ux-a
    context["word_export"] = export_docx.available()  # the Word button needs pandoc
    # How many equations the Word file written for this version has as words, not as Word
    # equations: known once the file was made (`export_store.NOTE_KIND`), said beside its link.
    # None until then; a page opened before that cannot show the number and says so.
    context["word_as_words"] = 0
    context["word_as_words_known"] = True
    if context["word_export"]:
        with session_scope(get_ctx(request).factory) as session:
            counted = export_store.note_of(session, job_id, job.result_version, "docx")
        context["word_as_words"] = counted or 0
        context["word_as_words_known"] = counted is not None
    # A new account's money does not cover the pages: said while the document waits for its first
    # reading (after that, pages are read that cost nothing more, and their number is not known).
    context["part_read"] = ""
    if job.is_owner and job.status == JobStatus.QUEUED and not job.model_calls:
        with session_scope(get_ctx(request).factory) as session:
            covered = pages_covered(get_ctx(request), session, user)
        again = time_tag(next_day_start(utcnow()))
        context["part_read"] = part_read_today(job.page_count, covered, again)
    # When "Keep for 7 days" would delete it (None: the button is not offered). Only a state
    # with something to keep offers it (F-316).
    keeps = job.state is not None and job.state.keeps
    keep_until = retention.keep_offer(job.retention_mode, job.retain_until) if keeps else None
    context["keep_until"] = keep_until
    context["keep_hint"] = retention.keep_hint(keep_until) if keep_until else ""
    context["keep_label"] = retention.keep_label()
    context["retention_soon"] = retention.soon(job.retain_until)
    context["retention_line"] = retention.kept_line(
        get_ctx(request).settings, job.retention_mode, job.retain_until
    )
    return context


@router.get("/jobs/{job_id}")
def job_page(request: Request, job_id: str, user: UserDep, auto: str = "") -> Response:
    """Status page. Without JavaScript it reloads itself only if the user opted in
    (`?auto=1`, offered in a <noscript> link); htmx polls otherwise.

    `state` (`web.states`) is in the context: the status box, the tab title and the next
    steps all print it.
    """
    job = load_job_status(request, job_id, user)
    context = job_page_context(request, job_id, user, job) | {"auto_reload": auto == "1"}
    # A person the document was shared with to read gets their own page, not the owner's
    # (SW16); a reviewer gets the owner's page without the owner's blocks.
    template = "job_reader.html" if job.audience == "reader" else "job.html"
    return render(request, template, context | {"auto_reload_s": AUTO_RELOAD_S})


@router.get("/jobs/{job_id}/status")
def job_status(request: Request, job_id: str, user: UserDep, v: str = "") -> Response:
    """Status fragment polled by htmx (SW8). 204 (no swap) while nothing changed.

    When the job has finished, the answer is the status box and, out of band, the heading
    and `#job-body` of the finished page, so the waiting page becomes the finished one where
    the person is reading: no reload, the focus stays where it was, and the live region
    says the new state once. Without scripts the page's "Refresh the status" link reloads it.
    """
    job = load_job_status(request, job_id, user)
    if redirect := poll.fragment_or_redirect(request, f"/jobs/{job.id}"):  # the stored id
        return redirect
    context = status_context(request, job)
    if v and v == context["status_version"]:
        return Response(status_code=204)
    # htmx sets document.title from a top-level <title> in the fragment.
    context["page_title"] = f"{context['state'].label}: {job.title}"
    if job.finished:
        context = job_page_context(request, job_id, user, job) | {
            "page_title": context["page_title"],
            "oob": True,
            "finished_swap": True,
        }
    return render(request, "_job_status.html", context)


@router.get("/jobs/{job_id}/progress")
def job_progress(request: Request, job_id: str, user: UserDep, v: str = "") -> Response:
    """The list of steps with their counts, polled by htmx outside the status box's live
    region (so a screen reader is not told every element). 204 while unchanged; once the
    job has finished, an empty fragment that stops polling."""
    # The steps need the job's status and progress only: no state, summary or page, so a
    # poll (even of a job that has finished) reads neither the result nor the file.
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        row = job_access(session, job_id, user, VIEW)
        role = shares.role_of(session, row, user) or VIEW
        job = job_view(session, row, role=role, at_once=ctx.settings.conversions_at_once)
    if redirect := poll.fragment_or_redirect(request, f"/jobs/{job.id}"):  # the stored id
        return redirect
    if v and v == job.progress_version:
        return Response(status_code=204)
    return render(request, "_job_progress.html", {"job": job})


# --------------------------------------------------------------------------- draft


def _draft_target(format: str, course: str) -> tuple[str, str]:
    """The file type and Canvas course number a draft confirm leads on to; anything else is
    the HTML file, without a course."""
    file_type = format if format in events.FORMATS else "html"
    number = course.strip() if file_type == "canvas" else ""
    return file_type, number if number and export_canvas.valid_course_number(number) else ""


@router.get("/jobs/{job_id}/draft")
def draft(
    request: Request, job_id: str, user: UserDep, format: str = "html", course: str = ""
) -> Response:
    """Asked before a draft leaves (MF9, SW21): what students would get, with the review as
    the main way on. Every download of a draft without this page's confirm is sent here
    (`output.check`), with the file type it asked for. With no decision open, the job page's
    finish line. A person who can only view is never offered a draft."""
    job = load_job_status(request, job_id, user)
    if job.state is not None and job.state.key == "newer_version":
        raise PageError(409, job.state.label, outcome_words.NEWER_VERSION,
                        context={"job_id": job_id})  # fmt: skip
    if job.status != JobStatus.DONE or job.page is None:
        raise PageError(409, "Not ready yet", "This document has not finished converting.",
                        context={"job_id": job_id})  # fmt: skip
    decisions = job.page.counts.decisions
    if not decisions:
        return RedirectResponse(f"/jobs/{job.id}#ready", status_code=303)
    if not job.can_review:
        raise PageError(403, *output.DRAFT_NOT_FOR_VIEWERS, context={"job_id": job_id})
    file_type, number = _draft_target(format, course)
    item = f"?item={job.page.first_open}" if job.page.first_open else ""
    context = {
        "job": job,
        "decisions": decisions,
        "draft": job.page.draft,
        "banner": assemble.draft_banner(decisions),
        "review_url": f"/jobs/{job_id}/review{item}",
        "file_type": file_type,
        "course": number,
    }
    return render(request, "job_draft.html", context)


@router.post("/jobs/{job_id}/draft", dependencies=[Depends(require_csrf)])
def confirm_draft(
    request: Request,
    job_id: str,
    user: UserDep,
    format: Annotated[str, Form()] = "html",
    course: Annotated[str, Form()] = "",
) -> Response:
    """ "Download the draft anyway": the one place a confirm token is made (`output`). The
    browser is sent on to the download with it; the token holds for this session, this
    job and its current version, for `output.TOKEN_S` seconds."""
    file_type, number = _draft_target(format, course)
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, VIEW)
        state = output.export_state(job)
        if state.key == output.NOT_AVAILABLE:
            raise PageError(409, *output.NOT_FINISHED, context={"job_id": job_id})
        token = ""
        if state.draft:
            if not output.may_take_draft(role_of(session, job, user)):
                raise PageError(403, *output.DRAFT_NOT_FOR_VIEWERS, context={"job_id": job_id})
            token = output.mint_token(request, job)
        owned_id = job.id  # the redirect is built from the owned row, not the request
    target = output.download_url(owned_id, file_type, token, course=number)
    return RedirectResponse(target, status_code=303)


# --------------------------------------------------------------------------- language


@router.post("/jobs/{job_id}/language", dependencies=[Depends(require_csrf)])
@submit_once("job.language")
def set_language(
    request: Request, job_id: str, user: UserDep, lang: Annotated[str, Form()] = ""
) -> Response:
    """The instructor confirms or changes the document language (lang_source "user"):
    the stored result changes, the notices that asked for it are answered, and the HTML
    file is made again with the new language. Only a language the control offers, or the
    one the document already has, is taken."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        refused = PageError(
            400,
            "Language not changed",
            "Choose the language from the list on the document's page.",
            context={"job_id": job_id},
        )
        if lang not in languages.LANGUAGE_NAMES and lang != result.lang:
            raise refused
        try:
            # The text work's rule: notices answered, passages worked out again.
            result = text_pass.set_document_language(result, lang)
        except ValueError:
            raise refused from None
        crops = _crops(session, job.id)
        from readablestem.web.review import (
            bump_result_version,
            rerender_job_html,
            take_back_reading,
        )

        output.output_changed(job, output.LANGUAGE)  # counted first: the file says its version
        take_back_reading(request, result)  # `store_change`'s rule, before the file is made
        with figure_images.recorded() as pictures, drafts.cleaned_equations(job.id):
            job.html = rerender_job_html(
                job,
                result,
                crops,
                checked_on=last_decision(session, job),
            )
        job.pictures = pictures
        job.result_json = result.model_dump(mode="json", exclude={"html"})
        job.html_stale = False  # made from the stored result, review writes included
        bump_result_version(job)  # review forms open in other tabs are now stale
        say_also(request, retention.restart_clock_and_say(job, get_ctx(request).settings))
    log_event(logger, "language_set", job_id=job_id)
    flash(
        request,
        f"The language is now {page_rules.language_label(result.lang)}. "
        "The HTML file was made again with it.",
        kind="success",
    )
    # No fragment: the confirmation (the flash at the top) takes focus on load, as after
    # any other change; a fragment would scroll past it and keep focus on the page.
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


@router.post("/jobs/{job_id}/cut-off", dependencies=[Depends(require_csrf)])
@submit_once("job.cut_off")
def continue_cut_off(request: Request, job_id: str, user: UserDep) -> Response:
    """The owner of a PDF that looks cut off (`file_cut_off`) continues with the pages before the
    empty ones: the notice stops holding the document back and stays, so the job page and the
    student file still say those pages are not in the file. The student file does not change."""
    from readablestem.pipeline import notices as notice_rules

    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        if not notice_rules.cut_off_pages(result.notices, open_only=True):
            raise PageError(
                409,
                "Nothing to continue",
                "This document is not waiting for an answer about empty pages. It may have been "
                "answered in another tab or window, so there is nothing more to do here.",
                context={"job_id": job_id},
            )
        result = notice_rules.continue_cut_off(result)
        job.result_json = result.model_dump(mode="json", exclude={"html"})
        from readablestem.web.review import bump_result_version

        bump_result_version(job)  # review forms open in other tabs are now stale
        say_also(request, retention.restart_clock_and_say(job, get_ctx(request).settings))
    log_event(logger, "cut_off_continued", job_id=job_id)
    flash(request, "You chose to continue with the pages before the empty ones.", kind="success")
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


# --------------------------------------------------------------------------- try again

RETRY_ALREADY = "This document is already waiting or being converted. Nothing was changed."
RETRY_REFUSED = {
    "not_stopped": (
        409,
        "Nothing to try again",
        "This document is not stopped: it has finished completely, so it can be used as it is. "
        "Nothing was changed.",
    ),
    "too_many_active": (
        429,
        "Too many documents in progress",
        "You already have as many documents waiting or being converted as one person may. "
        "Wait for one to finish, then try again. Nothing was changed.",
    ),
    "over_quota": (
        429,
        "Not enough pages left today",
        "This document's pages no longer fit in what is left of today's pages. Try again after "
        "the limit starts again. Nothing was changed.",
    ),
}


@router.post("/jobs/{job_id}/retry", dependencies=[limited("retry"), Depends(require_csrf)])
@submit_once("job.retry")
def retry_job(request: Request, job_id: str, user: UserDep) -> Response:
    """ "Try again" on a stopped or partly converted document (T3-1, `web.retry`): the same
    job goes back in the queue. "Convert it again" on a finished document made by an older
    converter (WS10.15) is the same route, with a spend limit of its own. Nothing is counted
    against the daily pages (this is not an
    upload), the finished steps and the decisions made are kept, and every limit holds: the
    daily budget (a queued job waits for it), the job's own spend caps, the documents
    waiting or converting at once, the tries per job and the rate limit."""
    ctx = get_ctx(request)
    enforce(request, "retry_user", user.id)
    refused = ""
    started = "retry"
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        others = _active_others(session, user, job)
        # A document canceled before any worker began it had its pages given back: converting
        # it counts them again (a canceled one that had begun kept them counted).
        recount = job.error_code == states.CANCELED and not job.attempts
        try:
            started = retry_rules.start(
                job, active_others=others, max_active=access.files_per_upload(user.access_tier)
            )
        except retry_rules.RetryRefused as exc:
            refused, tries = exc.code, job.retries or 0
            if refused == "not_stopped" and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                refused = "already_queued"
        else:
            quota = access.page_quota(ctx.settings, user.access_tier)
            if recount and not try_consume_pages(
                session, user.id, job.page_count, quota=quota, day=utc_today()
            ):
                session.rollback()  # it stays canceled, and nothing was counted
                refused = "over_quota"
            else:
                say_also(request, retention.restart_clock_and_say(job, ctx.settings))
            tries = job.retries or 0
    if refused == "no_tries_left":
        raise PageError(
            409,
            "No more tries",
            f"You have already tried this document {tries} times. Upload the file again as a "
            "new document. Nothing was changed.",
            context={"job_id": job_id},
        )
    if refused == "already_queued":
        # Waiting or converting is what Try again asks for (often a second click): the
        # job page, as the first click got (SW43, "already in that state").
        flash(request, RETRY_ALREADY, undo=False)
        return RedirectResponse(f"/jobs/{owned_id}", status_code=303)
    if refused:
        status, title, message = RETRY_REFUSED[refused]
        raise PageError(status, title, message, context={"job_id": job_id})
    log_event(
        logger, "job_rerun" if started == "rerun" else "job_retried", job_id=job_id, tries=tries
    )
    flash(
        request,
        "Your document is queued again. What was already converted is kept, and nothing "
        "was counted against your daily pages."
        if started == "retry"
        else "Your document is queued to be converted again with the current version. Your "
        "decisions are kept, and nothing was counted against your daily pages.",
        undo=False,
        kind="success",
    )
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


def _active_others(session: Session, user: CurrentUser, job: Job) -> int:
    """The person's other documents waiting or converting (`access.files_per_upload` caps them)."""
    return int(
        session.scalar(
            select(func.count())
            .select_from(Job)
            .where(
                Job.user_id == user.id,
                Job.id != job.id,
                Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
            )
        )
        or 0
    )


READ_PAGES_REFUSED = {
    "not_offered": (
        409,
        "Nothing to read",
        "This document has no pages kept as pictures that can be read now, or they are being "
        "read already. Nothing was changed.",
    ),
    "too_many_active": RETRY_REFUSED["too_many_active"],
    "over_quota": RETRY_REFUSED["over_quota"],
}


@router.post("/jobs/{job_id}/read-pages", dependencies=[limited("retry"), Depends(require_csrf)])
@submit_once("job.retry")
def read_pages_job(request: Request, job_id: str, user: UserDep) -> Response:
    """ "Convert the remaining pages" on a finished document whose box "Convert scanned or
    handwritten pages" was not checked, and "Read the pages" on one that stopped because every
    page is scanned or handwritten (ux-instructor row 8, `web.retry.read_pages`): the same job,
    with the file it was uploaded with, goes back in the queue with the box checked. A finished
    document counts no page (it is not an upload: the pages were counted when the file was); a
    stopped one gave its pages back, so they count again, as "Convert it" after a cancel
    (`web.quota`). The decisions are kept, and every limit holds: the job's own spend caps
    (counted from what it had spent, with the larger cap of a job that reads such pages), the
    daily budget, the documents waiting or converting at once and the rate limit. Offered once:
    after it the job has the box checked."""
    ctx = get_ctx(request)
    enforce(request, "retry_user", user.id)
    refused = ""
    recounted = False
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id  # the redirect is built from the owned row, not the request
        recount = states.stopped_for_scans(states.Facts.of(job))
        try:
            retry_rules.read_pages(
                job,
                ctx.settings,
                active_others=_active_others(session, user, job),
                max_active=access.files_per_upload(user.access_tier),
            )
        except retry_rules.RetryRefused as exc:
            refused = exc.code
            if refused == "not_offered" and job.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                refused = "already_queued"
        else:
            quota = access.page_quota(ctx.settings, user.access_tier)
            if recount and not try_consume_pages(
                session, user.id, job.page_count, quota=quota, day=utc_today()
            ):
                session.rollback()  # it stays stopped, and nothing was counted
                refused = "over_quota"
            else:
                recounted = recount
                say_also(request, retention.restart_clock_and_say(job, ctx.settings))
    if refused == "already_queued":
        flash(request, RETRY_ALREADY, undo=False)  # a second click: already what was asked
        return RedirectResponse(f"/jobs/{owned_id}", status_code=303)
    if refused:
        status, title, message = READ_PAGES_REFUSED[refused]
        raise PageError(status, title, message, context={"job_id": job_id})
    ctx.wake_worker()
    log_event(logger, "job_read_pages", job_id=job_id)
    flash(
        request,
        "Your document is queued to be converted with its scanned and handwritten pages read. "
        "Its pages were counted against today's pages."
        if recounted
        else "Your document is queued to be converted again with its scanned and handwritten "
        "pages read. Your decisions are kept, and nothing was counted against your daily pages.",
        undo=False,
        kind="success",
    )
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


@router.post("/jobs/{job_id}/cancel", dependencies=[limited("retry"), Depends(require_csrf)])
@submit_once("job.cancel")
def cancel_job(request: Request, job_id: str, user: UserDep) -> Response:
    """Cancel a document that is waiting or converting (WS11.3a). A document no worker has
    begun stops at once and its pages come back (when they were counted today); one a worker
    has begun is asked to stop, and the worker ends it at its next beat (`web.worker`) with
    nothing returned. Either way the upload is kept: "Convert it" starts it again, or it can be
    deleted. A finished document that was being converted again is finished again, with the file
    it had (`web.retry.stop`)."""
    ctx = get_ctx(request)
    enforce(request, "retry_user", user.id)
    now = utcnow()
    gave_back = False
    at_once = False
    kept_file = False
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER, lock=True)
        owned_id = job.id
        if job.status == JobStatus.QUEUED:
            at_once = True
            kept_file = not retry_rules.stop(job, states.CANCELED, now)
            if not job.attempts and utc_today(as_utc(job.created_at)) == utc_today(now):
                gave_back = give_back_pages(session, user.id, job.page_count, day=utc_today(now))
            stopped = True
        elif job.status == JobStatus.RUNNING:
            job.cancel_requested_at = job.cancel_requested_at or now
            stopped = True
        else:
            stopped = False
    if not stopped:
        raise PageError(
            409,
            "Nothing to cancel",
            "This document is not waiting or converting, so there is nothing to stop. It may "
            "have finished or been canceled in another tab or window. Nothing was changed.",
            context={"job_id": job_id},
        )
    log_event(logger, "job_cancel_requested", job_id=owned_id, pages_given_back=gave_back)
    # A converting document stops at its next step, not now: the notice says what is
    # happening (neutral), so it agrees with the status box ("Stopping") until it has.
    if at_once:
        flash(
            request,
            "Canceled. The file from before the new conversion is still here."
            if kept_file
            else "Canceled. Your file is kept; you can convert it later or delete it.",
            undo=False,
            kind="success",
        )
    else:
        flash(request, "Stopping. Your file is kept.", undo=False, kind="info")
    return RedirectResponse(f"/jobs/{owned_id}", status_code=303)


def _crops(session: Session, job_id: str) -> dict[str, bytes]:
    return dict(stored_crops(session, job_id))


# --------------------------------------------------------------------------- results


# Longest title part of a download's file name: long enough to recognise, short enough
# for a course's file list.
MAX_SLUG = 60


def slug(text: str) -> str:
    """'Problem Set 2: Kinematics' -> 'problem-set-2-kinematics'. Letters and digits of
    any script are kept (the download header carries UTF-8); everything else is a hyphen."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    words = re.sub(r"[\W_]+", "-", folded).strip("-")
    if len(words) > MAX_SLUG:
        words = words[:MAX_SLUG].rsplit("-", 1)[0] if "-" in words[:MAX_SLUG] else words[:MAX_SLUG]
    return words


def file_stem(filename: str) -> str:
    """The uploaded file's name without its ending, as a file name can carry it on any system:
    letters and digits of any script, "-" and "_" kept as they are (case too), any other run
    of characters one hyphen. "Lab 3_kinematics.pdf" -> "Lab-3_kinematics"."""
    stem = PurePosixPath(filename or "").stem
    words = re.sub(r"[^\w-]+", "-", unicodedata.normalize("NFKC", stem)).strip("-_")
    if len(words) > MAX_SLUG:
        cut = words[:MAX_SLUG]
        words = cut.rsplit("-", 1)[0] if "-" in cut else cut
    return words


def download_filename(filename: str, title: str, job_id: str, *, extra: str = "") -> str:
    """The uploaded file's name (`file_stem`), so an office files the converted copy next to
    the original, or the title's slug when that name holds no letter or digit, plus the start
    of the id, so two versions of a handout (or two uploads called "source.pdf") never
    overwrite each other in a Downloads folder or a course's files (UX review MF24). Every file
    made from a document is named from this: HTML, Word, EPUB, Canvas, Cartridge, the record
    and the entries of a zip. `extra` follows the name ("-combined")."""
    return f"{file_stem(filename) or slug(title) or 'document'}{extra}-{job_id[:6]}.html"


def content_disposition(filename: str) -> str:
    """attachment with an ASCII fallback plus the RFC 5987 UTF-8 name."""
    ascii_name = "".join(ch if 32 <= ord(ch) < 127 and ch not in '"\\;' else "_" for ch in filename)
    return f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(filename, safe='')}"


def head_reply(media_type: str, disposition_name: str) -> Response:
    """The answer to a HEAD request for a download: the status and content headers the GET
    would send and no body (the middleware, `web.seo`, removes it), without a Content-Length,
    which only the built file knows. Nothing is built, the deletion clock is not restarted and
    no download is recorded: a link checker asking what a link is does not take the file. It
    comes after the same access and draft checks as the GET, so those answer as they do for
    a GET (a missing document is a 404, one still converting a 409)."""
    response = Response(
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition(disposition_name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )
    del response.headers["content-length"]
    return response


@router.get("/jobs/{job_id}/download")
def download(request: Request, job_id: str, user: UserDep) -> Response:
    ctx = get_ctx(request)

    def allow(job: Job, role: str) -> output.ExportState:
        return output.check(request, job, role, "html")

    with session_scope(ctx.factory) as session:
        if is_head(request):  # the headers need the name only, not a re-render
            job = job_access(session, job_id, user, VIEW)
            state = allow(job, role_of(session, job, user))
            title = documents.document_title(job).text
            name = output.file_name(download_filename(job.filename, title, job.id), state)
            return head_reply("text/html; charset=utf-8", name)
        job, state, html = current_file(
            ctx, session, job_id, user, allow, lambda job, st: served_html(ctx, session, job, st)
        )
        title = documents.document_title(job).text
        name = output.file_name(download_filename(job.filename, title, job.id), state)
        still_open = state.open_decisions
        if is_owner(job, user):  # only the owner's use keeps a document longer (G1)
            retention.restart_clock(job, ctx.settings)  # a download is activity (T1-8)
    events.record_download(
        ctx.factory, ctx.settings, user_id=user.id, job_id=job_id, open_decisions=still_open
    )
    return Response(
        html,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": content_disposition(name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def canvas_filename(base: str) -> str:
    """The Canvas zip's name: the HTML file's name (`base`, without its ending), as a zip."""
    return f"canvas-{base}.zip"


@router.get("/jobs/{job_id}/download/canvas")
def download_canvas(request: Request, job_id: str, user: UserDep, course: str = "") -> Response:
    """The same document for Canvas (pipeline/export_canvas.py): a zip with index.html, its
    pictures as files, and a README; with `course` (the Canvas course number) also a page to
    paste. A GET like the HTML download, for the owner only; no script is needed."""
    number = course.strip() or None
    if number is not None and not export_canvas.valid_course_number(number):
        raise PageError(
            400,
            "Check the course number",
            "A Canvas course number is digits only: it is the number after /courses/ in the "
            "address of your course. Go back and try again, or leave it empty.",
            context={"job_id": job_id},
        )
    ctx = get_ctx(request)
    html, title, job_ref, base, state, version = _canvas_source(
        request, user, job_id, "canvas", number
    )
    name = canvas_filename(base)
    if is_head(request):
        return head_reply("application/zip", output.file_name(name, state))
    data = export_store.get_or_build(
        lambda: session_scope(ctx.factory),
        job_ref,
        version,
        "canvas",
        html,
        title,
        lambda: export_canvas.build_zip(_canvas_export(html, title, job_ref, base, number)),
        options=f"course={number or ''}",
    )
    events.record_download(
        ctx.factory,
        ctx.settings,
        user_id=user.id,
        job_id=job_id,
        open_decisions=state.open_decisions,
        file_type="canvas",
    )
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(output.file_name(name, state)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def cartridge_filename(base: str) -> str:
    """The Common Cartridge's name: the HTML file's name (`base`), with the cartridge ending."""
    return f"{base}.imscc"


@router.get("/jobs/{job_id}/download/cartridge")
def download_cartridge(request: Request, job_id: str, user: UserDep) -> Response:
    """The same document as an IMS Common Cartridge 1.3 package (pipeline/export_cartridge.py),
    which Canvas, Blackboard, Moodle and D2L import. A GET like the other downloads, for the
    owner only."""
    ctx = get_ctx(request)
    html, title, job_ref, base, state, version = _canvas_source(
        request, user, job_id, "cartridge", None
    )
    name = cartridge_filename(base)
    if is_head(request):
        return head_reply("application/zip", output.file_name(name, state))
    data = export_store.get_or_build(
        lambda: session_scope(ctx.factory),
        job_ref,
        version,
        "cartridge",
        html,
        title,
        lambda: export_cartridge.build_cartridge(_canvas_export(html, title, job_ref, base, None)),
    )
    events.record_download(
        ctx.factory,
        ctx.settings,
        user_id=user.id,
        job_id=job_id,
        open_decisions=state.open_decisions,
        file_type="cartridge",
    )
    return Response(
        data,
        media_type="application/zip",
        headers={
            "Content-Disposition": content_disposition(output.file_name(name, state)),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def _combine_page(request: Request, session: Session, job: Job) -> Response:
    """The combine page for `job`'s source: a row per part with its state and what it still
    needs, and the button to join the ready ones when there are two or more."""
    if not job.part_group:
        raise PageError(
            404,
            "This document is not a part of a larger file",
            "Only the parts of a file converted in parts can be combined.",
            context={"job_id": job.id},
        )
    view = combine_view(session, job)
    first = combine_rules.kept_parts(session, job)
    return render(
        request,
        "combine.html",
        {
            "job_id": job.id,
            "name": combine_rules.title_of(first[0].job if first else job),
            "view": view,
            "word_export": export_docx.available(),
        },
    )


@router.get("/jobs/{job_id}/combine/parts")
def combine_page(request: Request, job_id: str, user: UserDep) -> Response:
    """The parts of this document's source and what each needs before they can be joined.
    Always answers for the owner of a part, even with nothing ready: it is where "Combine
    parts" starts, and where a part with decisions open is sent for them."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        return _combine_page(request, session, job)


def combined_filename(first: Job, ref: str) -> str:
    """The joined file's name: the source file's, with "-combined" (`download_filename`)."""
    title = combine_rules.title_of(first)
    return download_filename(combine_rules.source_filename(first), title, ref, extra="-combined")


@router.get("/jobs/{job_id}/combine")
def combine_parts(request: Request, job_id: str, user: UserDep, format: str = "html") -> Response:
    """One HTML file from the finished parts of this document's source that the owner still
    keeps (`web.combine`, `pipeline.combine`). A GET like the other downloads, for the owner
    only, so it needs no CSRF token. It follows "Download all" (`web.routes.bundle`): a part
    with a decision still open is held back, each part that is in the file restarts its
    deletion clock and counts as downloaded. A part the person deleted (or that expired) is
    not in it either, and the file names the pages that are missing. `?format=docx` or
    `?format=epub` gives the same file as Word or EPUB (`routes.exports.make_file`), recorded
    in that file type."""
    from readablestem.web.routes import exports  # exports imports this module

    file_type = exports.checked_format(format)
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, OWNER)
        require_done(job)
        kept = combine_rules.kept_parts(session, job, to_join=True)
        if len(kept) < 2:  # nothing to join yet: the page says what each part still needs
            return _combine_page(request, session, job)
        if is_head(request):  # the name and type only: nothing joined, no clock restarted
            head_name = combined_filename(kept[0].job, job.part_group or job.id)
            if file_type == "html":
                return head_reply("text/html; charset=utf-8", head_name)
            return head_reply(
                exports.media_type(file_type), head_name.removesuffix(".html") + "." + file_type
            )
        name = combined_filename(kept[0].job, job.part_group or job.id)
        media = "text/html; charset=utf-8"
        if file_type != "html":
            name = name.removesuffix(".html") + "." + file_type
            media = exports.media_type(file_type)
        as_read = [_moves(k.job) for k in kept]
        try:
            body = combine_rules.combined_file(
                session,
                kept,
                file_type,
                make=lambda html, title: exports.make_file(file_type, html, title),
            )
        except combine_rules.combine.CombineError as exc:
            log_event(logger, "combine_failed", code=exc.code)
            raise PageError(
                409,
                "These parts cannot be joined",
                "The parts of this file could not be put together. Each part is still its own "
                "document, and you can download them one by one.",
                context={"job_id": job.id},
            ) from None
        except exports.Busy:
            raise exports.busy_page() from None
        except (export_docx.DocxExportError, export_epub.CanvasExportError) as exc:
            log_event(
                logger,
                "combine_export_failed",
                file_type=file_type,
                code=getattr(exc, "code", "image_type"),
            )
            raise PageError(
                409,
                "These parts cannot be made as that file type",
                "The joined file could not be made as Word or EPUB. The HTML file is still "
                "available, and each part is its own document.",
                context={"job_id": job.id},
            ) from None
        # Joined from the parts as they were read: one deleted or changed since is not joined.
        there = restart_clocks(session, [k.job for k in kept], ctx.settings)
        if [_moves(job) for job in there] != as_read:
            raise PageError(
                409,
                "The parts changed while they were joined",
                "A part was deleted or changed meanwhile. Nothing was downloaded. Try again to "
                "join the parts as they are now.",
                context={"job_id": job_id},
            )
    for part_id in [k.job.id for k in kept]:
        events.record_download(
            ctx.factory,
            ctx.settings,
            user_id=user.id,
            job_id=part_id,
            open_decisions=0,
            file_type=file_type,
        )
    return Response(
        body,
        media_type=media,
        headers={
            "Content-Disposition": content_disposition(name),
            "Content-Security-Policy": VIEW_CSP,
        },
    )


def export_failed_words(version: str, code: str) -> str:
    """Why a Canvas or EPUB version cannot be made, in words: a picture it cannot hold, or
    (`unreadable_character`) a character that is not text in the built file, which the
    page never holds, so the version is not offered as finished."""
    if code == export_canvas.NOT_TEXT:
        return (
            f"The {version} could not be made from this document. The HTML file is still "
            "available from the document page."
        )
    return (
        f"It has a picture in a form the {version} cannot hold. The HTML file is still "
        "available from the document page."
    )


def _canvas_source(
    request: Request, user: CurrentUser, job_id: str, file_type: str, number: str | None
) -> tuple[str, str, str, str, output.ExportState, int]:
    """(html, title, job id, file name without its ending, state, result version) of the
    finished document for a Canvas
    download: done, up to date, through the draft gate `output.check` (a draft carries its
    banner). The deletion clock restarts, except for a HEAD, which only asks (`head_reply`)."""
    ctx = get_ctx(request)

    def allow(job: Job, role: str) -> output.ExportState:
        return output.check(request, job, role, file_type, course=number or "")

    with session_scope(ctx.factory) as session:
        if is_head(request):  # the headers need the name only, not a re-render
            job = job_access(session, job_id, user, VIEW)
            state = allow(job, role_of(session, job, user))
            title = documents.document_title(job).text
            base = download_filename(job.filename, title, job.id).removesuffix(".html")
            return "", title, job.id, base, state, 0
        job, state, html = current_file(
            ctx, session, job_id, user, allow, lambda job, st: served_html(ctx, session, job, st)
        )
        title = documents.document_title(job).text
        base = download_filename(job.filename, title, job.id).removesuffix(".html")
        job_ref, version = job.id, job.result_version or 0
        if is_owner(job, user):  # only the owner's use keeps a document longer (G1)
            retention.restart_clock(job, ctx.settings)  # a download is activity, as for the HTML
    return html, title, job_ref, base, state, version


def _canvas_export(
    html: str, title: str, job_ref: str, base: str, number: str | None
) -> export_canvas.CanvasExport:
    """The document's HTML exported for Canvas, in a Files folder named like the zip (`base`,
    the uploaded file's name), or from the title when that name has no ASCII letter or digit.
    A picture the export cannot hold is a 409 page, and the HTML file stays available."""
    folder = export_canvas.folder_name(base.removesuffix(f"-{job_ref[:6]}"), job_ref)
    if folder == export_canvas.folder_name("", job_ref):
        folder = export_canvas.folder_name(title, job_ref)
    try:
        return export_canvas.export_canvas(
            html,
            title=title,
            folder=folder,
            course_number=number,
        )
    except export_canvas.CanvasExportError as exc:
        log_event(logger, "canvas_export_failed", code=exc.code)
        raise PageError(
            409,
            "This document cannot be made for Canvas",
            export_failed_words("Canvas version", exc.code),
            context={"job_id": job_ref},
        ) from None


@router.get("/jobs/{job_id}/view")
def view(request: Request, job_id: str, user: UserDep) -> Response:
    """The student page to read. A long one comes with its words first: its large pictures have
    addresses of their own (`web.view_pictures`), good for this person and this document."""
    ctx = get_ctx(request)
    right = picture_right(request, job_id, user)
    where = view_pictures.address(ctx.settings, request.headers.get("host"), job_id, right)
    with session_scope(ctx.factory) as session:
        # The preview can be saved as it is, so a draft says so here as in its download; a
        # reader is never shown one (`output.shown`).
        job, _, page = current_file(
            ctx,
            session,
            job_id,
            user,
            output.shown,
            lambda job, state: (_page_apart if where else served_html)(ctx, session, job, state),
        )
        if output.may_take_draft(role_of(session, job, user) or VIEW):
            job.seen()
    events.record(
        ctx.factory, ctx.settings, user.id, events.HTML_VIEWED, job_ref=job_id, once_per_visit=True
    )
    # The bare HTML under the sandboxing policy: no script, no form, no access to the app.
    policy = VIEW_CSP
    if where is not None and isinstance(page, bytes):
        page, policy = view_pictures.words(page, where), view_csp(where)
    return Response(
        page,
        media_type="text/html; charset=utf-8",
        headers={"Content-Security-Policy": policy},
    )


def _page_apart(
    ctx: AppContext, session: Session, job: Job, state: output.ExportState
) -> bytes | str:
    """`served_html` with its pictures cut out (`view_pictures.words`), or as it is. The stored
    file is read only when no cut of this version is kept."""
    names = ctx.picture_rights.names
    if state.draft:
        page = served_html(ctx, session, job, state)
        drawing.give_back(session)
        made_from = hashlib.blake2b(page.encode("utf-8"), digest_size=16).hexdigest()
        return view_pictures.page_of(
            session, job.id, view_pictures.DRAFT, made_from, lambda: page, names
        )
    if _out_of_date(job):  # it could not be made again: served as `_remade` left it, not stored
        return served_html(ctx, session, job, state)
    return view_pictures.page_of(
        session,
        job.id,
        view_pictures.STORED,
        _stored_as(job),
        lambda: served_html(ctx, session, job, state),
        names,
    )


def _stored_as(job: Job) -> str:
    """What tells one stored file of `job` from every other, without reading it."""
    return repr((*_moves(job), job.html_version, job.html_stale))


# A page asks for all its pictures at once, a hundred for a long one. They wait for each other here,
# with neither a thread nor a connection, so that other pages are answered between them: with five
# people opening 100 pages each, 40 at a time made "My documents" take twice as long, 2 did not.
PICTURES_AT_ONCE = anyio.CapacityLimiter(2)


@router.get("/jobs/{job_id}/view/{right}/{name}")
async def view_picture(request: Request, job_id: str, right: str, name: str) -> Response:
    """One picture of the page `view` answered with (`web.view_pictures`). That page has no origin,
    so its requests bring no session: `right` says who asks, and that person's session, account and
    access are looked up now, as for the page. Whatever is missing, the answer is the same empty
    404, so an address says nothing about a document to whoever finds it."""
    ctx = get_ctx(request)
    holder = ctx.picture_rights.read(job_id, right)
    found = None
    if holder is not None:
        found = await anyio.to_thread.run_sync(
            _picture_for, ctx, job_id, holder, name, limiter=PICTURES_AT_ONCE
        )
    if found is None:
        return Response(status_code=404)
    media_type, content = found
    return Response(
        content,
        media_type=media_type,
        headers={
            "Cache-Control": "private, no-store",
            # To a browser a page in a sandbox is another site than ours, ours too. So another
            # site that has a good address can show the picture as well; it cannot read it.
            "Cross-Origin-Resource-Policy": "cross-origin",
            "Referrer-Policy": "no-referrer",
        },
    )


def _picture_for(
    ctx: AppContext, job_id: str, holder: view_pictures.Holder, name: str
) -> tuple[str, bytes] | None:
    with contextlib.suppress(PageError, ObjectDeletedError):
        with session_scope(ctx.factory) as session:
            job, drafts = _shown_to(session, job_id, holder)
            made_from = _stored_as(job)
            if found := view_pictures.kept_picture(job.id, name, made_from, drafts=drafts):
                return found
            found = view_pictures.stored_picture(
                session,
                job.id,
                name,
                made_from,
                lambda: job.html or "",
                ctx.picture_rights.names,
            )
        with session_scope(ctx.factory) as session:  # their access may have ended in that wait
            _shown_to(session, job_id, holder)
        return found
    return None


def _shown_to(session: Session, job_id: str, holder: view_pictures.Holder) -> tuple[Job, bool]:
    """The document, if `/view` would show it to them now, and whether they are shown drafts."""
    user = user_of(session, holder)
    if user is None:
        raise PageError(404, *NOT_FOUND)
    job = job_access(session, job_id, user, VIEW)
    role = role_of(session, job, user)
    output.shown(job, role)
    return job, output.may_take_draft(role)


# Text enough to fill the small picture of the student page on the job page, at any width.
PREVIEW_CHARACTERS = 3000


@router.get("/jobs/{job_id}/preview")
def preview(
    request: Request, job_id: str, user: UserDep, page: Annotated[int | None, Query(ge=1)] = None
) -> Response:
    """The student page in a frame of ours, cut from the same HTML as `view`. Drawn by the page,
    not opened by a person, so it is not "looked at" (`Job.seen`), not counted as a view and
    restarts nothing. How the page starts, for the small picture of it on the job page; with
    `page`, only what stands on that page of the PDF, for the review screen's comparison, so that
    the frame holds nothing else to tab through or listen to."""
    ctx = get_ctx(request)

    def read(job: Job, state: output.ExportState) -> str | bytes:
        if page is None:
            return served_html(ctx, session, job, state)
        return served_page(ctx, session, job, state, page - 1)

    with session_scope(ctx.factory) as session:
        html = current_file(ctx, session, job_id, user, output.shown, read).taken
    if isinstance(html, str):
        html = opening(html, PREVIEW_CHARACTERS)
    return Response(html, media_type="text/html; charset=utf-8", headers=PREVIEW_HEADERS)


def after_download_state(
    request: Request, job_id: str, user: CurrentUser
) -> feedback_questions.AfterDownload:
    """What `_after_download.html` shows under the download link (web/feedback.py). The two
    questions are about the owner's own plans to post the file, so only the owner is asked."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        if session.scalar(select(Job.user_id).where(Job.id == job_id)) != user.id:
            return feedback_questions.AfterDownload()
        return feedback_questions.after_download(session, ctx.settings, user.id, job_id)


@router.get("/jobs/{job_id}/crops/{element_id}.png")
def crop(request: Request, job_id: str, element_id: str, user: UserDep, size: str = "") -> Response:
    """The original image of one element, or the smaller picture the student file has of it
    (Listen draws that one beside the transcript): `size=photo` when it is a JPEG there, else
    `size=student`. Any other `size` is the original."""
    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, VIEW)
        if uid.is_uid(element_id):  # the result is read only to resolve a stable id
            if not job.result_json:
                raise PageError(404, *NOT_FOUND)
            result = DocumentResult.model_validate(job.result_json)
            element_id = element_ref(result, element_id)
        png = session.scalar(
            select(Blob.content).where(
                Blob.job_id == job.id, Blob.kind == "crop", Blob.element_id == element_id
            )
        )
    if png is None:
        raise PageError(404, *NOT_FOUND)
    mime = "image/png"
    if size in ("student", "photo"):
        mime, png = student_image(png, "photo" if size == "photo" else None)
    return Response(png, media_type=mime)


def _confirm_delete_page(
    request: Request, job_id: str, user: CurrentUser, came_from: str = ""
) -> Response:
    """'Delete <title>?' with what will go: the file, when it was uploaded and how many
    decisions the person made on it. "No, keep it" goes back where they came from (the
    list's Delete links say `from=app`)."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        result = job.result_json or {}
        title = documents.document_title(job).text
        decided = documents.decided_by_you(result.get("fixes"))
        filename, uploaded = job.filename, as_utc(job.created_at)
    context = {
        "job_id": job_id,
        "title": title,
        "filename": filename,
        "uploaded": uploaded,
        "decided": decided,
        "back": "/app" if came_from == "app" else f"/jobs/{job_id}",
    }
    return render(request, "delete_confirm.html", context)


@router.get("/jobs/{job_id}/delete")
def confirm_delete(
    request: Request,
    job_id: str,
    user: UserDep,
    came_from: Annotated[str, Query(alias="from")] = "",
) -> Response:
    """The confirmation step on its own: what the Delete links of My documents open (a
    link, so going Back afterwards never offers to send a form again)."""
    return _confirm_delete_page(request, job_id, user, came_from)


@router.post("/jobs/{job_id}/delete", dependencies=[Depends(require_csrf)])
@submit_once("job.delete")
async def delete_job(request: Request, job_id: str, user: UserDep) -> Response:
    """Delete only with `confirm=yes`; any other POST (the "Delete" buttons) gets the
    confirmation page first. Deleting user data cannot be undone, so it is confirmed
    (WCAG 3.3.4), and it works without JavaScript."""
    form = await request.form()
    if form.get("confirm") != "yes":
        return await run_in_threadpool(_confirm_delete_page, request, job_id, user)
    return await run_in_threadpool(_delete_now, request, job_id, user)


def _delete_now(request: Request, job_id: str, user: CurrentUser) -> Response:
    from readablestem.ops.retention import delete_jobs

    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, OWNER)
        # The page before named the document. A notice lives in the session cookie, which carries
        # no content (`deps.flash`), so the line says only how long it was; and no upload time,
        # which could only be in UTC here and read as another document's.
        pages = f" ({documents.plural(job.page_count, 'page', 'pages')})" if job.page_count else ""
        named = f"The document{pages}"
        # The one supported deletion path: counts the job's categories before deleting.
        delete_jobs(session, [job.id])
        events.forget_upload(session, job_id)  # the file's fingerprint goes with it
    log_event(logger, "job_deleted", job_id=job_id, reason="user")
    flash(request, f"{named} and everything made from it have been deleted.", kind="success")
    return RedirectResponse("/app", status_code=303)
