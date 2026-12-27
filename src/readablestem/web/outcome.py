"""The words of a job's outcome beyond its status: why it stopped, or what of a finished job
was not converted. `web.states` decides which state a job is in and asks here for the words.

The worker records outcomes on *finished* jobs (`worker.result_outcome`): a spend cap that
stopped model work part way ("budget_<scope>") or pages kept as pictures, not converted
("pages_not_converted": handwritten, scanned, or with nothing readable on them, and
handwriting on typed pages; jobs from before page types say "scanned_pages"). A finished job
converted during a model provider outage, with most of its equations and figures failed, is read
from the stored result (the job carries no code), and so is a LaTeX source job whose reader
left words or pictures unread (`SOURCE_UNREAD`). Each of these is a gap note on the job's
state (`states.gaps_of`), and a note with nothing in it is not produced. The codes a
conversion stops with, the kind of stop each is and its sentence are one table (`FAILURES`).

Messages say what happened, what the output contains and what to do next, and never
quote the document.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from readablestem.core.types import PENDING_STATUSES, PageType, Status
from readablestem.pipeline import page_type
from readablestem.pipeline.checked_words import source_noun
from readablestem.web import strings

if TYPE_CHECKING:
    from readablestem.config import Settings
    from readablestem.core.types import DocumentResult

# How many page numbers to list before "and N more".
MAX_PAGES_LISTED = 10


# The counts of a stored page type that make up its hidden text (`PageType.left_out_chars`).
LEFT_OUT_CHARS = ("invisible_chars", "covered_chars", "unseen_chars")


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


# The kinds a model converts, in the order the headlines name them.
_MODEL_KINDS = ("equation", "figure", "table")
_KIND_PLURALS = {"equation": "equations", "figure": "figures", "table": "tables"}


def _kinds_phrase(fixes: list[dict[str, Any]]) -> str:
    """ "equations and figures", or "equations, figures and tables" when the document has
    tables: the kinds its model fixes are of (equations and figures when it has none)."""
    present = [_KIND_PLURALS[k] for k in _MODEL_KINDS if any(f.get("kind") == k for f in fixes)]
    words = present or ["equations", "figures"]
    if len(words) == 1:
        return words[0]
    return ", ".join(words[:-1]) + " and " + words[-1]


def _not_converted(result_json: dict[str, Any] | None, reason: str) -> tuple[int, int, str] | None:
    """(fixes FAILED with `reason`, model fixes, what they are) from a stored result."""
    if not result_json:
        return None
    fixes = [f for f in result_json.get("fixes") or [] if isinstance(f, dict)]
    model_fixes = [
        f
        for f in fixes
        if f.get("kind") in _MODEL_KINDS and f.get("reason") not in page_type.KEPT_IMAGE_REASONS
    ]
    stopped = [f for f in model_fixes if f.get("status") == "failed" and f.get("reason") == reason]
    return len(stopped), len(model_fixes), _kinds_phrase(model_fixes)


def _count_sentence(counts: tuple[int, int, str] | None, cause: str) -> str:
    if counts is None or counts[1] == 0:
        return f"{cause}: some equations and figures were not converted."
    n, total, kinds = counts
    return f"{cause}: {n} of {total} {kinds} were not converted."


def _pages_text(pages: list[int]) -> str:
    """1-based page numbers, e.g. "page 3" or "pages 1, 2 and 5"."""
    numbers = [str(p + 1) for p in pages[:MAX_PAGES_LISTED]]
    extra = len(pages) - len(numbers)
    if extra:
        listed = ", ".join(numbers) + f" and {extra} more"
    elif len(numbers) > 1:
        listed = ", ".join(numbers[:-1]) + " and " + numbers[-1]
    else:
        listed = numbers[0] if numbers else ""
    return f"{_plural(len(pages), 'Page', 'Pages')} {listed}"


@dataclass(frozen=True)
class Stopped:
    """The 0-based pages of a stored result that nobody has read yet, by what stopped them:
    the model service (it failed, refused the call or did not answer in time) or a spend cap."""

    service: tuple[int, ...] = ()
    limit: tuple[int, ...] = ()

    @property
    def pages(self) -> tuple[int, ...]:
        return (*self.service, *self.limit)


# The outcomes of a page's record (`ImagePageRecord.outcome`) that mean the service stopped it. The
# page reader writes the outcome of its last call as "model:<outcome>".
SERVICE_STOPS = frozenset({"api_error", "timeout"})
# The notices that say it of a page: the spend caps', and the service's.
LIMIT_NOTICES = frozenset({"page_reader_stopped", "reader_limit_reached"})
SERVICE_NOTICES = frozenset({"reader_service_failed"})


def stopped_pages(result_json: Mapping[str, Any] | None) -> Stopped:
    """Which pages did the service or a limit stop? The one place that says it: the notes on a
    finished job, "Convert the missing items", whether a new run replaces an earlier file
    (`cut_short`) and whether the answers already paid for are kept all ask here.

    Read from the page records (`image_pages.per_page`) and from the notices that name such a page
    (`LIMIT_NOTICES`, `SERVICE_NOTICES`). An answer that came and could not be used is not here:
    asking again is not known to help. A page kept as a picture that a person has decided about is
    not here either."""
    data = result_json or {}
    service: set[int] = set()
    limit: set[int] = set()
    summary = data.get("image_pages")
    records = summary.get("per_page") if isinstance(summary, dict) else None
    for record in records or []:
        if not isinstance(record, dict) or not isinstance(page := record.get("page"), int):
            continue
        outcome = str(record.get("outcome") or "").removeprefix("model:")
        if outcome in SERVICE_STOPS:
            service.add(page)
        elif outcome.startswith("budget_"):
            limit.add(page)
    for notice in data.get("notices") or []:
        if not isinstance(notice, dict) or not isinstance(page := notice.get("page"), int):
            continue
        if notice.get("code") in LIMIT_NOTICES:
            limit.add(page)
        elif notice.get("code") in SERVICE_NOTICES:
            service.add(page)
    decided = _decided_pages(data)
    return Stopped(tuple(sorted(service - limit - decided)), tuple(sorted(limit - decided)))


def _decided_pages(data: Mapping[str, Any]) -> set[int]:
    """The pages kept whole as a picture whose decision a person has made."""
    made = {
        f.get("element_id")
        for f in data.get("fixes") or []
        if isinstance(f, dict)
        and f.get("reason") in page_type.KEPT_PAGE_REASONS
        and f.get("status") not in PENDING_STATUSES
    }
    return {
        e["page"]
        for e in (data.get("elements") or [] if made else [])
        if isinstance(e, dict) and e.get("id") in made and isinstance(e.get("page"), int)
    }


KEPT = "The HTML keeps a picture of each, marked “Not converted”."

# Why an equation, figure or table failed when the model service is the cause: it returned errors or
# did not answer in time.
OUTAGE_REASONS = frozenset({"model_api_error", "model_timeout"})


def _outage(result_json: Mapping[str, Any] | None) -> tuple[int, int, str]:
    """(fixes the service failed, model fixes, what they are)."""
    fixes = [f for f in (result_json or {}).get("fixes") or [] if isinstance(f, dict)]
    model = [
        f
        for f in fixes
        if f.get("kind") in _MODEL_KINDS and f.get("reason") not in page_type.KEPT_IMAGE_REASONS
    ]
    failed = [f for f in model if f.get("status") == "failed" and f.get("reason") in OUTAGE_REASONS]
    return len(failed), len(model), _kinds_phrase(model)


def service_stopped(result_json: Mapping[str, Any] | None) -> bool:
    """The model service left part of this finished document unread or unconverted."""
    return bool(stopped_pages(result_json).service or _outage(result_json)[0])


def cut_short(new: DocumentResult, earlier: dict[str, Any] | None) -> str | None:
    """Why a new conversion of a finished document is not kept, as the code of a run that did
    not finish, or None when it is kept: a spend cap or the model service ended its model work
    early, and it leaves more items unconverted, or more pages unread, than the `earlier` result
    does. One that leaves fewer ("Convert the missing items" that got part of the way) replaces
    the earlier file."""
    made = new.model_dump(mode="json", include={"fixes", "elements", "image_pages", "notices"})
    failed = [f.get("reason") or "" for f in made["fixes"] if f["status"] == Status.FAILED]
    stopped = stopped_pages(made)
    capped = new.stopped_by or next((r for r in failed if r.startswith("budget_")), None)
    if capped is None and not stopped.pages and OUTAGE_REASONS.isdisjoint(failed):
        return None
    before = [f for f in (earlier or {}).get("fixes") or [] if isinstance(f, dict)]
    if len(failed) <= sum(f.get("status") == Status.FAILED for f in before) and len(
        stopped.pages
    ) <= len(stopped_pages(earlier).pages):
        return None
    return capped or MODEL_UNANSWERED


# The code of a run the model service ended early: of a finished job that holds parts it left out
# (`service_stopped`), and of a new run that is not kept for them (`cut_short`).
MODEL_UNANSWERED = "model_unanswered"

# A LaTeX source job whose reader left words or pictures out (`source.ltx_reader`, the
# `source_unread` notice): the file is finished but not whole. Read from the stored result's
# `source_report`; counts only, never its words.
SOURCE_UNREAD = "source_unread"


def unread_phrase(words: int, pictures: int) -> str:
    """ "12 words and 1 picture", "1 word", "2 pictures"."""
    parts = []
    if words:
        parts.append(f"{words} {_plural(words, 'word', 'words')}")
    if pictures:
        parts.append(f"{pictures} {_plural(pictures, 'picture', 'pictures')}")
    return " and ".join(parts)


def unread_message(result_json: dict[str, Any] | None) -> str:
    """The gap note of a finished LaTeX source job whose reader left words or pictures
    unread, or "" when it read everything. Converting again reads the same way, so the note
    offers no retry."""
    report = (result_json or {}).get("source_report")
    if not isinstance(report, dict):
        return ""
    words, pictures = report.get("unread_words"), report.get("unread_pictures")
    words = words if isinstance(words, int) and words > 0 else 0
    pictures = pictures if isinstance(pictures, int) and pictures > 0 else 0
    if not (words or pictures):
        return ""
    one = words + pictures == 1
    noun = source_noun(str((result_json or {}).get("origin", "pdf")))
    return (
        f"This tool could not read part of the {noun}: {unread_phrase(words, pictures)} "
        f"from it {'is' if one else 'are'} not in the file, as listed under “Not handled in "
        f"this file” below. Look at whether the file reads well without {'it' if one else 'them'} "
        "before you post it, or upload the PDF instead."
    )


@dataclass(frozen=True)
class Failure:
    """Why a conversion stopped: which kind of stop it is, and its sentence. `hint` is said
    after it only while a try is left (`web.states`: the message and the offer come from one
    call), so a job with no tries left never says "use Try again" (F-315)."""

    kind: Literal["service", "file", "limit", "gone"]
    words: str
    hint: str = ""


# The codes a conversion stops with, each with its kind:
# - "service": not about the file, and worth trying again;
# - "file": the file itself, so trying the same file again cannot help;
# - "limit": a cap on one document's work, so smaller parts each get their own;
# - "gone": not about the file, where "Try again" cannot run: the upload is gone, the LaTeX
#   service was busy or missing (nothing partial is kept), or the person's access was removed.
#   Said like a stop with no tries left.
FAILURES: dict[str, Failure] = {
    "timeout": Failure(
        "service",
        "The conversion took longer than a document of this size is allowed and was stopped.",
        hint="You can use “Try again”: what was already converted is kept. If it stops "
        "again, try splitting the document into smaller parts.",
    ),
    "lease_expired": Failure(
        "service",
        "The conversion was interrupted several times and has been stopped.",
        hint="Use “Try again”: what was already converted is kept.",
    ),
    "conversion_unavailable": Failure(
        "service",
        "The converter could not start. This is on our side, not a problem with your file.",
        hint="Use “Try again” in a little while.",
    ),
    "conversion_interrupted": Failure(
        "service",
        "The converter was stopped by the server twice. This is on our "
        "side, not a problem with your file.",
        hint="Use “Try again”: what was already converted is kept.",
    ),
    "store_failed": Failure(
        "service",
        "The conversion finished but its results could not be saved.",
        hint="Use “Try again”: what was already converted is kept.",
    ),
    "internal_error": Failure(
        "service",
        "Something went wrong on our side. The error was recorded without any "
        "of your document's content.",
        hint="You can use “Try again”: what was already converted is kept.",
    ),
    # worth trying again on the day the person who runs the site has set the key
    "model_not_configured": Failure(
        "service",
        "Conversions are not set up on this server yet. Nothing was "
        "converted or sent anywhere. Tell the person who runs this site.",
    ),
    MODEL_UNANSWERED: Failure(
        "service",
        "The model service did not answer for part of it.",
        hint="Use “Try again” in a little while.",
    ),
    "budget_daily": Failure(
        "service",
        "Today's conversion budget ran out while this document was being converted.",
        hint="After 00:00 UTC, use “Try again”: what was already converted is kept.",
    ),
    "encrypted": Failure(
        "file", "The PDF is password-protected. Save a copy without the password and upload that."
    ),
    "unreadable": Failure("file", "The PDF could not be read."),
    "no_pages": Failure("file", "The PDF has no pages."),
    "too_many_pages": Failure("file", "The PDF has too many pages."),
    "conversion_crashed": Failure(
        "file",
        "The converter stopped while reading this PDF. Try saving the PDF "
        "again from the program that made it, or splitting it into smaller parts.",
    ),
    "no_content": Failure(
        "file", "This PDF has no text, equations or figures that could be converted."
    ),
    "page_too_large": Failure("file", "The PDF has a page that is too large to convert."),
    "image_too_large": Failure(
        "file",
        "The PDF has a picture that is too large to read. Nothing was converted. "
        "Export the PDF again with its pictures at a normal size (300 dpi is plenty) and "
        "upload that.",
    ),
    "too_complex": Failure(
        "file",
        "A page of this PDF has so many separate shapes that reading it takes more "
        "time or memory than a conversion may use. Nothing was converted. Export a simpler or "
        "flattened PDF, or split the page off and upload the rest.",
    ),
    # Every page handwritten or scanned (pipeline.page_type.refusal_code): the upload
    # probe refuses these first; a job sees them when the probe could not tell inside its
    # allowance of path items. Never "run OCR": OCR'd scans are what these are.
    "scanned": Failure(
        "file",
        "Every page of this PDF is a scanned image, so this tool cannot convert it. "
        "It has no text this tool can use. Export a PDF from the original file (LaTeX, Word or "
        "PowerPoint) and upload that instead.",
    ),
    "scanned_ocr": Failure(
        "file",
        "Every page of this PDF is a scanned image, so this tool cannot convert "
        "it. Its text was guessed by OCR, which is often wrong in math, so it is not used. "
        "Export a PDF from the original file (LaTeX, Word or PowerPoint) and upload that instead.",
    ),
    "handwritten": Failure(
        "file",
        "This PDF is handwritten, so this tool cannot convert it. Its hidden text, "
        "guessed from the handwriting, is often wrong in math, so it is not used. Export a PDF "
        "from a typed version (LaTeX, Word or PowerPoint) and upload that instead.",
    ),
    "handwritten_no_text": Failure(
        "file",
        "This PDF is handwritten, so this tool cannot convert it. "
        "It has no text this tool can use. Export a PDF from a typed version (LaTeX, Word or "
        "PowerPoint) and upload that instead.",
    ),
    # LaTeX source and Word files read from the file (readablestem.source):
    # nothing partial is kept.
    "source_failed": Failure(
        "file", "This source file could not be converted. Upload the PDF instead."
    ),
    "source_unreadable": Failure(
        "file", "This source file could not be converted. Upload the PDF instead."
    ),
    "source_refused": Failure(
        "file",
        "This source file uses something this tool will not run. Remove it, "
        "or upload the PDF instead.",
    ),
    "source_timeout": Failure(
        "file",
        "This source file did not finish in the time or memory one conversion "
        "may use, which usually means a macro that calls itself or a file that is very large. "
        "Trying again will not change that. Fix it, or compile it and upload the PDF.",
    ),
    # A source that would lose content outside a formula (source.report.stop). With the job's
    # `error_detail` the sentence names the file or commands (`views.source_stop_message`);
    # these are the words without it.
    "source_missing_file": Failure(
        "file",
        "This source asks for a file that is not in the upload, so nothing "
        "was converted. Zip the whole project folder with that file in it and upload the zip, or "
        "upload the PDF.",
    ),
    "source_loop": Failure(
        "file",
        "A command in this source calls itself without end, so LaTeX cannot finish "
        "reading it and nothing was converted. Trying again will not change that. Compile the file "
        "on your own computer, look for the command that calls itself and fix it, or upload the "
        "PDF.",
    ),
    "source_syntax_error": Failure(
        "file",
        "LaTeX cannot read this source past an error: a brace or an "
        "environment is not closed. Everything after that point would be missing, so nothing was "
        "converted. Compile it, fix the error and upload it again, or upload the PDF.",
    ),
    "source_undefined": Failure(
        "file",
        "This source uses commands that are not defined. They would appear to "
        "students as raw code, so nothing was converted. Define them in the source, or upload the "
        "PDF.",
    ),
    "source_unsupported_class": Failure(
        "file",
        "This source uses a document class this tool cannot read from "
        "source yet, so nothing was converted. Upload the PDF.",
    ),
    "source_unsupported_package": Failure(
        "file",
        "This source uses commands from a package this tool cannot "
        "read yet. They would appear to students as raw code, so nothing was converted. Copy the "
        "definitions you use into the source, or upload the PDF.",
    ),
    "content_too_large": Failure(
        "file",
        "The PDF is too large to read: a page of it, or the file as a whole, "
        "holds far more drawing instructions than a course document does. Nothing was converted. "
        "Save it as a PDF again (Print to PDF makes a simpler file), or split it into parts, and "
        "upload that.",
    ),
    "too_many_links": Failure(
        "file",
        "This PDF has far more link annotations than a course document does, "
        "too many to read safely. Nothing was converted. Save it as a PDF again (Print to PDF "
        "makes a simpler file), or split it into parts, and upload that.",
    ),
    "budget_job_usd": Failure(
        "limit",
        "This document needed more model work than one conversion is allowed. "
        "Try splitting it into smaller parts.",
    ),
    "budget_job_calls": Failure(
        "limit",
        "This document needed more model calls than one conversion is "
        "allowed. Try splitting it into smaller parts.",
    ),
    "conversion_oom": Failure(
        "limit",
        "This PDF needed more memory than a conversion may use. Try splitting "
        "it into smaller parts.",
    ),
    "upload_missing": Failure("gone", "The uploaded file was no longer available."),
    "source_busy": Failure(
        "gone",
        "The server is busy right now and could not start converting this source "
        "file. Upload it again in a few minutes, or upload the PDF instead.",
    ),
    "source_unavailable": Failure(
        "gone",
        "Reading source files is not available on this server at the "
        "moment, so this file was not converted. Save it as a PDF and upload that.",
    ),
    "access_removed": Failure(
        "gone", "Your access to this tool was removed, so this document was not converted."
    ),
}


# The refusals of a PDF that is only scans or handwriting, and what each says the PDF is. When
# the deployment offers "Convert scanned or handwritten pages" (ADR 0007, FEATURE_IMAGE_PAGES)
# the message does not say the tool cannot convert it: it says such pages are read only when
# asked for, and offers that route.
IMAGE_PAGE_FAILS = {
    "scanned": "Every page of this PDF is a scanned image",
    "scanned_ocr": "Every page of this PDF is a scanned image",
    "handwritten": "This PDF is handwritten",
    "handwritten_no_text": "This PDF is handwritten",
}
OPT_IN_ROUTE = (
    "Upload it again with “Convert scanned or handwritten pages” checked, or export a PDF from "
    "the original."
)
READ_PAGES_ROUTE = (
    "“Read the pages” converts it from the file you uploaded, or export a PDF from the original."
)


def scans_message(code: str, *, cost: str = "", read_pages: bool = False) -> str | None:
    """What a PDF of only scans or handwriting is told where the deployment offers to convert
    such pages: it was not converted because nobody asked. None for any other code. `cost`: what
    reading them costs (`image_pages_cost`), said after the way to ask. `read_pages`: the viewer
    has the button that reads them from the file uploaded (`states.read_pages_step`,
    ux-instructor row 8), the way to ask in place of a new upload."""
    if code not in IMAGE_PAGE_FAILS:
        return None
    lead = (
        f"{IMAGE_PAGE_FAILS[code]}, so it was not converted: such pages are read only when you ask."
    )
    route = READ_PAGES_ROUTE if read_pages else OPT_IN_ROUTE
    return " ".join(part for part in (lead, route, cost) if part)


# The worker is stuck or stopped (`health.worker_paused`): said on `/status` and on the page
# of a document that is waiting or converting.
CONVERSIONS_PAUSED = (
    "Conversions are paused by a problem on our side. We are alerted and the service restarts "
    "itself; documents that are waiting keep their place and nothing is lost."
)

# A queued job held back because today's budget is spent (the worker claims nothing then).
WAITING_BUDGET = (
    "Today's conversion budget has been used up, so conversions start again after 00:00 UTC. "
    "Your document stays in the queue and starts then; you can leave this page."
)

# A finished document nobody has opened (`states`, "not_checked"). What to do about it stands
# after it on the document's page (`_job_status.html`), as for one that was opened.
NOT_OPENED = "Nobody has opened the converted file yet."

# The same while the model service is down (`web.provider_health`): the worker claims nothing.
# A finished document whose stored result this version cannot read: a newer version of the tool
# made it, before the tool was rolled back.
NEWER_VERSION = (
    "This document was made by a newer version of this tool than the one running now, so its "
    "review and its details open again when the tool is updated. Nothing is lost."
)
NEWER_VERSION_FILE = "The converted file is as it was, and can be downloaded."
WAITING_SERVICE = (
    "The model is not answering right now, so no conversion can start. Your document stays in "
    "the queue and starts by itself when the model answers again; you can leave this page."
)


def _were_not_read(pages: tuple[int, ...]) -> str:
    verb = _plural(len(pages), "was", "were")
    return f"{_pages_text(list(pages))} {verb} not read by the model."


def outage_message(result_json: dict[str, Any] | None, *, offered: bool = True) -> str:
    """The gap note of a finished job the model service left parts of, or "" when it answered for
    all of it. `offered`: "Convert the missing items" is offered, so the note may say to use it."""
    n, total, kinds = _outage(result_json)
    pages = stopped_pages(result_json).service
    if not (n or pages):
        return ""
    said = ["The model service failed or did not answer in time for part of this document."]
    if pages:
        said.append(_were_not_read(pages))
    if n:
        said.append(f"{n} of {total} {kinds} were not converted. {KEPT}")
    said.append("Nothing is wrong with your PDF.")
    if offered:
        said.append(
            f"Use “{strings.CONVERT_MISSING_ITEMS}”, now or later: only what is missing "
            "is sent again, and it does not use up your daily pages."
        )
    return " ".join(said)


def budget_message(result_json: dict[str, Any] | None, code: str, *, offered: bool = True) -> str:
    """The gap note of a finished job a spend cap stopped part way, or "" when nothing was
    left unconverted by it (F-319: never "0 of N were not converted"). Pages the page reader did
    not get to are named after the items. `offered`: as in `outage_message`."""
    counts = _not_converted(result_json, code)
    pages = stopped_pages(result_json).limit
    none_left = counts is not None and counts[0] == 0
    if none_left and not pages:
        return ""

    def left(cause: str) -> str:
        said = f"{cause}." if none_left else f"{_count_sentence(counts, cause)} {KEPT}"
        return f"{said} {_were_not_read(pages)}" if pages else said

    if code == "budget_daily":
        text = left("Today's conversion budget ran out part way through")
        if offered:
            text += (
                f" After 00:00 UTC use “{strings.CONVERT_MISSING_ITEMS}” to convert "
                "them: only what is missing is sent again, and it does not use up your daily pages."
            )
        return text
    return (
        left("This document needed more model work than one conversion may use")
        + " Split the PDF into smaller parts and upload each one: every part gets its "
        "own allowance."
    )


def pages_message(result_json: dict[str, Any] | None) -> str:
    """The gap note of a finished job with pages kept as pictures, or "" when every such page
    was left out of the file (T3-16)."""
    by_reason, handwriting = _kept_and_final(result_json)
    data = result_json or {}
    if not (by_reason or handwriting) and (data.get("omitted") or stopped_pages(data).pages):
        return ""
    return _pages_message(result_json)


# Done with pages kept as pictures ("scanned_pages" is the code jobs had before page types).
PAGES_NOT_CONVERTED = frozenset({"pages_not_converted", "scanned_pages"})
# How the job page names the pages kept whole as pictures, by their fix's reason
# (pipeline.page_type), in this order. Final wording for the beta (design, section 3.3).
PAGE_WORDS = {
    "handwritten_page": ("is handwritten", "are handwritten"),
    "scanned_page": ("is a scanned image", "are scanned images"),
    "unread_page": (
        "has drawings or writing this tool could not read",
        "have drawings or writing this tool could not read",
    ),
    "page_read_failed": ("could not be read", "could not be read"),
    "page_not_rendered": ("could not be shown", "could not be shown"),
    page_type.READER_SERVICE_FAILED: (
        "got no answer from the model service",
        "got no answer from the model service",
    ),
    page_type.READER_LIMIT_REACHED: (
        "could not be read before a spending limit was reached",
        "could not be read before a spending limit was reached",
    ),
    page_type.READER_ANSWER_UNUSABLE: (
        "got no answer from the model that could be used",
        "got no answer from the model that could be used",
    ),
}
HANDWRITING_ON_PAGE = "handwriting_on_page"
HIDDEN_FEW = 3  # pipeline.page_type.HIDDEN_FEW: hidden characters that count as a layer


def _kept(result_json: dict[str, Any] | None) -> tuple[dict[str, list[int]], list[int], bool]:
    """From a stored result: the pages kept whole as pictures, by reason; the pages whose
    handwriting is kept as a picture; and whether hidden text on the kept pages was left
    out. Only codes, page numbers and counts are read."""
    data = result_json or {}
    page_of = {
        e.get("id"): e.get("page")
        for e in data.get("elements") or []
        if isinstance(e, dict) and isinstance(e.get("page"), int)
    }
    by_reason: dict[str, list[int]] = {}
    handwriting: set[int] = set()
    for fix in data.get("fixes") or []:
        if not isinstance(fix, dict) or (page := page_of.get(fix.get("element_id"))) is None:
            continue
        reason = fix.get("reason")
        if reason in PAGE_WORDS:
            by_reason.setdefault(reason, []).append(page)
        elif reason == HANDWRITING_ON_PAGE:
            handwriting.add(page)
    if not by_reason and not handwriting:  # stored before page types: scanned pages only
        pages = [p for p in data.get("image_only_pages") or [] if isinstance(p, int)]
        if pages:
            by_reason["scanned_page"] = pages
    kept = {p for pages in by_reason.values() for p in pages}
    hidden = any(
        isinstance(t, dict)
        and t.get("page") in kept
        and sum(int(t.get(key) or 0) for key in LEFT_OUT_CHARS) >= HIDDEN_FEW
        for t in data.get("page_types") or []
    )
    return {r: sorted(set(p)) for r, p in by_reason.items()}, sorted(handwriting), hidden


def kept_pages(result_json: dict[str, Any] | None) -> list[int]:
    """The 0-based pages of a stored result kept whole or in part as pictures."""
    by_reason, handwriting, _ = _kept(result_json)
    return sorted({p for pages in by_reason.values() for p in pages}.union(handwriting))


def _kept_and_final(result_json: dict[str, Any] | None) -> tuple[dict[str, list[int]], list[int]]:
    """`_kept` without the pages the service or a limit stopped: those have a note and an offer of
    their own (`stopped_pages`)."""
    by_reason, handwriting, _ = _kept(result_json)
    stopped = set(stopped_pages(result_json).pages)
    final = {r: left for r, p in by_reason.items() if (left := [q for q in p if q not in stopped])}
    return final, handwriting


# The kinds `page_type.ImagePageCount` counts, in the words of `PAGE_WORDS` (the job page's
# terms): "2 scanned images, 1 handwritten".
_KIND_COUNT_WORDS = (
    ("scanned", "scanned image", "scanned images"),
    ("handwritten", "handwritten", "handwritten"),
    (
        "unread",
        "with drawings or writing this tool could not read",
        "with drawings or writing this tool could not read",
    ),
)


def image_pages_in(result_json: dict[str, Any] | None) -> page_type.ImagePageCount:
    """The pages of a stored result that the image page pass would read, by kind: the one
    count (`page_type.count_image_pages`) over its page records. A result stored before page
    records has the pages its fixes keep, by reason."""
    data = result_json or {}
    records = [
        PageType.model_validate(p) for p in data.get("page_types") or [] if isinstance(p, dict)
    ]
    count = page_type.count_image_pages(records)
    if count.found or records:
        return count
    by_reason, _, _ = _kept(result_json)
    return page_type.ImagePageCount(
        scanned=len(by_reason.get("scanned_page", ())),
        handwritten=len(by_reason.get("handwritten_page", ())),
        unread=len(by_reason.get("unread_page", ())),
    )


def _count_parts(count: page_type.ImagePageCount) -> str:
    parts = []
    for key, one, many in _KIND_COUNT_WORDS:
        n = getattr(count, key)
        if n:
            parts.append(f"{n} {_plural(n, one, many)}")
    return ", ".join(parts)


def _dollars(value: float) -> str:
    return f"${value:.2f}" if value >= 0.01 else f"${value:.4f}"


def image_pages_cost(settings: Settings, pages: int | None = None, many: bool = True) -> str:
    """What reading scanned and handwritten pages costs the service (never a charge to the
    person: the words say "of the server's budget"), in the one wording every place that
    offers the option uses (the upload form, the offer, the refusal, /limits). Both figures are
    limits, so they say "up to": the per-page setting is what one page may spend and the
    per-job setting the most one document may (`Settings.image_pages_estimate`, the figure the
    job's cap uses); a job that reaches it stops reading and keeps the rest as pictures.
    With `pages` (the count of such pages in this file) it gives the estimate for the file.
    `many`: those pages are more than one ("them", not "it")."""
    per_page = settings.image_pages_usd_per_page
    most = settings.image_pages_max_usd_per_job
    if not pages:
        return (
            f"Reading a scanned or handwritten page uses up to {_dollars(per_page)} of the "
            f"server\u2019s budget, and one document at most {_dollars(most)}. A document that "
            "reaches that stops being read, and the pages left stay pictures."
        )
    each = f"{pages} {_plural(pages, 'page', 'pages')} at up to {_dollars(per_page)} each"
    if pages * per_page > most:
        each += f", and one document uses at most {_dollars(most)}"
    cost = _dollars(settings.image_pages_estimate(pages))
    return (
        f"Reading {'them' if many else 'it'} would use up to {cost} of the server\u2019s budget "
        f"({each})."
    )


def image_pages_cost_offered(settings: Settings) -> str:
    """`image_pages_cost` where the option is offered, else nothing (a deployment without it
    has no scan option to say a cost of)."""
    return image_pages_cost(settings) if settings.feature_image_pages else ""


def image_pages_offer(
    count: page_type.ImagePageCount, settings: Settings, *, listed: bool = False
) -> str:
    """What is said of scanned and handwritten pages the box was not checked for: how many,
    that they are kept as pictures unless the reader asks, and what reading them would cost
    (the per-page setting, `Settings.image_pages_estimate`). `listed`: the page already names
    the pages and says they are kept (the job page's gap note), so only the count's cost is added.
    "" when there is no such page and none could not be told."""
    if not count.possible:
        return ""
    pages = count.found
    many = pages != 1 or count.at_least
    sentences = []
    if not listed:
        what = f"{count.words} {'pages are' if many else 'page is'} scanned or handwritten"
        if (parts := _count_parts(count)) and count.found:
            what += f" ({parts})"
        sentences.append(
            f"{what}. They are kept as pictures, marked “Not converted”, unless you ask for "
            "them to be read."
        )
    # With the count unsure ("at least") the pages counted are not all there are, so an
    # estimate for them would understate: say the per-page and per-document limits instead.
    sentences.append(image_pages_cost(settings, None if count.at_least else pages, many))
    return " ".join(sentences)


# A page the image page pass was asked to read and kept as a picture: the job asked for its
# scanned and handwritten pages (ux-instructor row 6). Its fix keeps the reason the page was
# kept for ("scanned_page", ...), as for a page never sent, so what is said of it comes from
# the pass's record of it (`ImagePageRecord.outcome`): it "could not be read this time".
# A try asks again for every answer that was not kept
# (`pipeline.run._PageAnswers` keeps an answer it could read, nothing else), so a page with one
# of these outcomes may be read on another try; "empty" (an answer with nothing usable, kept),
# "no_image" and a spend cap's stop would not change.
READ_AGAIN_OUTCOMES = frozenset({"refused", "invalid_output", "timeout", "api_error", "error"})


def tried_pages(records: Iterable[tuple[int, str]]) -> dict[int, str]:
    """The 0-based pages the image page pass tried and did not convert, with the outcome, from
    its records as `(page, outcome)` (`ImagePagesSummary.per_page`)."""
    return {page: outcome for page, outcome in records if outcome != "converted"}


def tried_in(result_json: dict[str, Any] | None) -> dict[int, str]:
    """`tried_pages` of a stored result; {} when the pass did not run (the job did not ask)."""
    summary = (result_json or {}).get("image_pages")
    if not isinstance(summary, dict):
        return {}
    return tried_pages(
        (r["page"], str(r.get("outcome") or ""))
        for r in summary.get("per_page") or []
        if isinstance(r, dict) and isinstance(r.get("page"), int)
    )


def not_read_pages(result: DocumentResult) -> frozenset[int]:
    """`tried_pages` of a loaded result, as 0-based pages (empty when the job did not ask)."""
    if result.image_pages is None:
        return frozenset()
    return frozenset(tried_pages((r.page, r.outcome) for r in result.image_pages.per_page))


def read_again_pages(result_json: dict[str, Any] | None) -> list[int]:
    """The 0-based pages kept as pictures whose reading may work on another try."""
    by_reason, _ = _kept_and_final(result_json)
    kept = {p for pages in by_reason.values() for p in pages}
    return sorted(
        p for p, why in tried_in(result_json).items() if p in kept and why in READ_AGAIN_OUTCOMES
    )


def _pages_message(result_json: dict[str, Any] | None) -> str:
    """ "Pages 2 and 5 are handwritten, so they were not converted. ..." from the result. A
    page the job asked to be read and that was tried is said apart: it could not be read this
    time (`tried_in`)."""
    by_reason, handwriting = _kept_and_final(result_json)
    hidden = _kept(result_json)[2]
    tried = tried_in(result_json)
    sentences = []
    # (a page the page reader took has its own words, which say it was tried)
    own = {r: pages for r, pages in by_reason.items() if r in page_type.UNREAD_BY_READER}
    tried = {p: why for p, why in tried.items() if not any(p in pages for pages in own.values())}
    missed = sorted({p for pages in by_reason.values() for p in pages if p in tried})
    if missed:
        it = _plural(len(missed), "it", "they")
        sentences.append(
            f"{_pages_text(missed)} {_plural(len(missed), 'was', 'were')} sent to be read "
            f"from a picture, but {it} could not be read this time."
        )
    for reason, (one, many) in PAGE_WORDS.items():
        pages = [p for p in by_reason.get(reason) or [] if p not in tried]
        if pages:
            verb = _plural(len(pages), one, many)
            it = _plural(len(pages), "it was", "they were")
            sentences.append(f"{_pages_text(pages)} {verb}, so {it} not converted.")
    if sentences:
        kept = sum(len(p) for p in by_reason.values())
        each = "it" if kept == 1 else "each one"
        sentences.append(f"The HTML keeps {each} as a picture, marked “Not converted”.")
    elif not handwriting:  # a stored result without the details
        sentences.append(
            "Some pages were not converted. The HTML keeps each one as a picture, marked "
            "“Not converted”."
        )
    if hidden:
        sentences.append(
            "Hidden text that a tablet or a text recognition (OCR) program guessed from "
            f"{_plural(sum(len(p) for p in by_reason.values()), 'it', 'them')} was not used."
        )
    if handwriting:
        have = _plural(len(handwriting), "has", "have")
        sentences.append(
            f"{_pages_text(handwriting)} {have} handwriting on typed text: the typed text was "
            "converted, and the handwriting is kept as a picture, marked “Not converted”."
        )
    return " ".join(sentences)
