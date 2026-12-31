"""What became of each file of an upload, and the sentence for every file that was refused.

A refusal is one exception, `uploads.UploadRejected`, raised where the cause is found; `refused`
turns it into the file's outcome (`Placed`: its status and the wait it sends) and `message` into
the sentence a person reads. `SENTENCES` is the whole list, by code: what happened first, in one
sentence (the error summary's link, `summary`), then what to do.
"""

from __future__ import annotations

from dataclasses import dataclass

from readablestem.source.support import SUPPORT
from readablestem.web import access
from readablestem.web.deps import AppContext
from readablestem.web.intake import MAX_LIVE_JOBS_PER_USER
from readablestem.web.pdf_probe import MAX_PAGE_SIDE_PT
from readablestem.web.pending import MAX_PENDING_PER_USER
from readablestem.web.quota import Wait, retry_after
from readablestem.web.storage import FULL_WAIT_S
from readablestem.web.uploads import UploadRejected, one_file, zip_limits


@dataclass
class Placed:
    """What became of one file of an upload: queued as a job (`job_id`), kept for the
    person to choose its pages (`pending_id`), or refused (`code`, with the `status` and
    the page counts its message needs). The rows of `web.upload_result` are read into this."""

    filename: str
    pages: int = 0
    job_id: str = ""
    pending_id: str = ""
    code: str = ""
    status: int = 0
    # For "page_quota": the pages left today. For "storage_user": `pages` is the megabytes the
    # person stores and `left` their limit in MB.
    left: int | None = None
    retry_after: str = ""
    office: bool = False  # Word or PowerPoint, made into a PDF first: its pages are the PDF's
    estimated: bool = False  # `pages` is what the file counts as (a source), not a page count


# The seconds a person is asked to wait, for the refusals that pass with time ("page_quota" waits
# for the day's reset). The sentence and the `Retry-After` header are made from the same number.
WAIT_S = {
    "office_busy": 60,
    "too_many_active": 60,
    "too_many_stored": 60,
    "too_many_pending": 60,
    "storage_full": FULL_WAIT_S,
    "source_unavailable": 3600,
}


def wait_for(code: str) -> Wait | None:
    """How long to wait before trying again, or None where waiting does not help."""
    if code == "page_quota":
        return retry_after()
    return retry_after(WAIT_S[code]) if code in WAIT_S else None


def refused(
    filename: str, exc: UploadRejected, *, office: bool = False, estimated: bool = False
) -> Placed:
    """The outcome of a file that was refused."""
    wait = wait_for(exc.code)
    return Placed(
        filename,
        exc.pages or 0,
        code=exc.code,
        status=exc.status_code,
        left=exc.left,
        retry_after=wait.header if wait else "",
        office=office,
        estimated=estimated,
    )


NOTHING_TAKEN = "Nothing was converted or counted."
_FRESH_COPY = (  # for files that are damaged or cut short
    "If it opens on your computer, save a fresh copy (File > Save As, or Print to PDF) "
    "and upload that."
)
_FROM_THE_ORIGINAL = "(LaTeX, Word or PowerPoint), export a PDF from it and upload that instead."
_OR_PDF = "or upload the PDF instead."

# The names in braces are `message`'s facts.
SENTENCES = {
    "missing_file": "Choose {accepted} to upload.",
    "bad_form": "The upload did not arrive complete. Please try again.",
    "stalled": "The file stopped arriving, or came too slowly while others were waiting, so "
    "the upload was ended. Nothing was uploaded. Check your connection and choose it again.",
    "empty": "{name} is empty. Choose a file that has content.",
    "not_pdf": "{not_accepted}",
    "too_large": "{name} is larger than {limit_mb} MB, the most one file can be. "
    "Split it into smaller files and upload each one.",
    "duplicate_file": "{name} is the same file as one before it in this upload, so it is "
    "converted once.",
    "too_many_files": "You chose more than {files} files. Upload {files} or fewer at a time.",
    "revise_one_file": "A revised version replaces one document: choose one file. To "
    "upload several documents, use “Convert a document” on My documents.",
    "revision_too_large": "{name} has more pages or is larger than one conversion takes, "
    "so it cannot be a revised version. Upload it as a new document and choose which "
    "pages to convert.",
    "unknown_revision": "The document you wanted to replace with a new version was not "
    "found. It may have been deleted. Upload {name} as a new document, or choose "
    "another document to revise.",
    # What carries a decision over to a new version is the picture of the item, and an item of a
    # document made from a source file has none.
    "revise_source": "A document made from a LaTeX or Word file cannot be replaced with a new "
    "version yet. Upload the new file as a new document. " + NOTHING_TAKEN,
    "unknown_course": "That course was not found. Choose one of your courses, or “No course”.",
    # The limits on what a person, and the service, holds.
    "too_many_active": "You already have {files} documents waiting or still being converted. "
    "Wait for one to finish, then upload {name} again. Nothing was uploaded.",
    "too_many_stored": f"You are keeping {MAX_LIVE_JOBS_PER_USER} documents, the most allowed. "
    "Delete one you no longer need, then upload {name} again. Nothing was uploaded.",
    "too_many_pending": f"You already have {MAX_PENDING_PER_USER} large files waiting for "
    "you to choose their pages. Choose or discard one, then upload {name} again. Nothing "
    "was uploaded.",
    "storage_user": "You are storing {pages} MB of the {left} MB you can keep, and {name} would "
    "go over it. Delete documents you no longer need (My documents, then Delete), then upload "
    "{name} again. Nothing was uploaded.",
    "storage_full": "The service holds as much uploaded material as it can for now. Most documents "
    "are deleted {hours} hours after their owners last work on them, so room frees up through "
    "the day. Try again {wait}. Nothing was uploaded.",
    # Word and PowerPoint files.
    "office_unavailable": "{not_accepted}{as_pdf} " + NOTHING_TAKEN,
    "office_unsupported": "{not_accepted}",
    "office_old_or_locked": "{name} is in an older Word or PowerPoint format (.doc or "
    ".ppt), or it is protected with a password. {unlocked}",
    "office_unsafe": "{name} has content that cannot be opened safely: macros, content "
    "linked from another file or web address, or far more data inside it than a "
    "document needs. Save a copy without them (put pictures in the file instead of "
    "linking them), or save it as a PDF, and upload that.",
    "office_failed": "{name} could not be turned into a PDF. It may be damaged or too "
    "complicated. Open it in Word or PowerPoint, save it as a PDF, and upload that.",
    "office_slow": "{name} was not converted: turning it into a PDF took too long. Open it "
    "in Word or PowerPoint, save it as a PDF, and upload that.",
    "office_busy": "Another Word or PowerPoint file is being converted at the moment. "
    "Try again {wait}: upload {name} again. Nothing was uploaded.",
    "office_budget": "{name} was not converted: Word and PowerPoint files take a while, "
    "and this upload had used up its time. Upload it again on its own. Nothing was "
    "uploaded.",
    # What the check of a PDF finds.
    "encrypted": "{name} is password-protected. Save a copy without a password (for "
    "example with Print to PDF) and upload that.",
    "unreadable": "{name} could not be opened. It may be damaged. " + _FRESH_COPY,
    "too_slow": "{name} was not converted: checking it took too long. It may be "
    "very long or detailed, or the site may be busy. Upload it again on its own, or split it "
    "into smaller files.",
    "damaged": "{name} looks damaged or incomplete: it may not have finished downloading. "
    + _FRESH_COPY,
    "no_pages": "{name} has no pages. Check that you chose the right file.",
    "too_many_pages": "{name} has {page_count} pages; one file is up to {one_file}. Split it "
    "into parts of up to {max_pages} pages (in Acrobat: Organize Pages, then Split) and "
    "upload each part.",
    "too_many_pages_office": "{name} has {page_count} pages once it is made into a PDF (the count "
    "can differ from Word's or PowerPoint's); one file is up to {one_file}. Split it into parts "
    "of up to {max_pages} pages and upload each part.",
    "page_too_large": f"{{name}} has a page larger than {MAX_PAGE_SIDE_PT / 72 * 0.0254:.2f} "
    "meters on a side, which is too large to convert. Course documents are usually Letter or A4 "
    "size.",
    "image_too_large": "{name} has a picture that is too large to read. Export the PDF "
    "again with its pictures at a normal size (300 dpi is plenty) and upload that.",
    "content_too_large": "{name} is too large to read: a page of it, or the file as a "
    "whole, holds far more drawing instructions than a course document does. Save it as a "
    "PDF again (Print to PDF makes a simpler file), or split it into parts, and upload that.",
    "too_many_links": "{name} has far more link annotations than a course document "
    "does, too many to read safely. Save it as a PDF again (Print to PDF makes a simpler "
    "file), or split it into parts, and upload that.",
    # Every page handwritten or scanned, where the server does not read such pages
    # (`pipeline.page_type.refusal_code`). Never "run OCR first": that makes exactly the files
    # refused here.
    "scanned": f"{{name}} is scanned and has no text to convert. {NOTHING_TAKEN} If you have the "
    f"original file {_FROM_THE_ORIGINAL}",
    "scanned_ocr": "{name} is scanned. Text added by OCR is often wrong in math, so it is not "
    f"used, and running OCR again will not help. {NOTHING_TAKEN} If you have the original file "
    + _FROM_THE_ORIGINAL,
    "handwritten": "{name} is handwritten. Text recognized from handwriting is often wrong in "
    f"math, so it is not used. {NOTHING_TAKEN} If you have a typed version {_FROM_THE_ORIGINAL}",
    "handwritten_no_text": "{name} is handwritten and has no text to convert. "
    f"{NOTHING_TAKEN} If you have a typed version {_FROM_THE_ORIGINAL}",
    "no_content": "Every page of {this_file} is blank. Check that you chose the right file.",
    # LaTeX source (`source.intake`).
    "source_unavailable": "LaTeX source is not available on this server right now, so {name} "
    f"was not converted. Compile it to a PDF and choose that here instead. {NOTHING_TAKEN}",
    "source_revises": "A revised version takes a PDF. Upload the LaTeX source as a new document.",
    "source_bad_zip": "{name} could not be opened as a zip file. It may be damaged or "
    f"protected with a password. Zip the project again without a password, {_OR_PDF}",
    "source_zip_limits": "{name} is too big or has too many files. A project zip may be up "
    f"to {zip_limits()}. Remove what the document does not use, {_OR_PDF}",
    "source_unsafe_zip": "{name} has a file with an unsafe path or link. "
    f"Zip the project again with plain files only, {_OR_PDF}",
    "source_unsupported_file": "{name} has an unsupported kind of file (such as "
    "an .eps picture or another zip). Convert pictures to PNG, JPEG or PDF, save program "
    f"listings as .txt, and zip the project again, {_OR_PDF}",
    "source_unsafe": "{name} uses something that is not allowed: a command that starts "
    "a program or writes a file, or a path that leaves the project. Remove it, " + _OR_PDF,
    "source_no_main": "No main file was found in {name}. It needs a .tex file with a "
    f"document class and a document body. Check the project, {_OR_PDF}",
    "source_many_mains": "{name} has more than one main file. Type the name of the one to "
    "convert in “Main file” and upload it again.",
    "source_beamer": "{name} is a Beamer slide deck, which cannot be converted from "
    "source yet. Upload the compiled PDF.",
    # The refused names are listed, so the sentence stays true as the list grows.
    "source_unsupported_class": "{name} uses a document class that is not supported "
    f"yet ({', '.join(sorted(SUPPORT.classes.refused))}). Compile the version "
    f"students should see to a PDF and upload that. {NOTHING_TAKEN}",
    "source_unsupported_package": "{name} loads a package that is not supported yet "
    f"({', '.join(sorted(SUPPORT.packages.refused))}). Compile it to a PDF and upload "
    f"that. {NOTHING_TAKEN}",
    "source_too_many_pages": "{name} is longer than one conversion takes (about "
    "{max_pages} pages). Split the project into parts, " + _OR_PDF,
}


def message(item: Placed, ctx: AppContext, tier: str) -> str:
    """Why the file was refused and what to do, naming the file (and its pages) when known. The
    file name is shown to its owner only, never logged. The limits are those of `tier`
    (`web.access`)."""
    s = ctx.settings
    name = item.filename or "This file"
    if item.code == "page_quota":
        return _quota_message(name, item, ctx, tier)
    accepted = ctx.accepted_types()
    step = accepted.step_for(item.filename)  # what to do instead, by the file's kind
    wait = wait_for(item.code)
    pages_of_a_pdf = item.code == "too_many_pages" and item.office
    sentence = SENTENCES.get(
        "too_many_pages_office" if pages_of_a_pdf else item.code, "{name} cannot be converted."
    )
    return sentence.format(
        name=name,
        this_file=item.filename or "this file",
        accepted=accepted.what,
        not_accepted=f"{name} is not {accepted.what}." + (f" {step}" if step else ""),
        as_pdf="" if step else " Save a copy as a PDF first.",
        unlocked=step or "Save a copy without a password, or save it as a PDF, and upload that.",
        pages=item.pages,
        left=item.left or 0,
        page_count=item.pages or f"more than {s.source_page_limit}",
        files=access.files_per_upload(tier),
        max_pages=s.max_pages_per_job,
        limit_mb=s.upload_limit_mb,
        one_file=one_file(s),
        hours=s.retention_hours,
        wait=wait.words if wait else "",
    )


def summary(text: str) -> str:
    """The error summary's link for a refusal: its first sentence, when it has more (the whole
    of it is shown under the file field)."""
    first, dot, rest = text.partition(". ")
    return first + "." if dot and rest else text


def _quota_message(name: str, item: Placed, ctx: AppContext, tier: str) -> str:
    """The day's pages do not cover the file: its pages, what is left, and when the count starts
    again. A new account (open tier) is told the number is the limit for new accounts, not a
    fault."""
    quota, pages, left = access.page_quota(ctx.settings, tier), item.pages, item.left
    new_account = access.is_open(tier)
    counts = "counts as" if item.estimated else "has"
    has = f"{name} {counts} {pages} {'page' if pages == 1 else 'pages'}"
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
