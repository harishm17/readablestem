"""Combine the parts of a long source into one file (`pipeline.combine`), for one person.

A source over the page limit is converted in parts, each a document of its own
(`web.routes.parts`); the parts of one source share `Job.part_group` and say which pages they
hold in `Job.part_label`. This module finds the parts a person may join:

- only the person's own (`Job.user_id`), whatever group id is asked about;
- only finished ones (`JobStatus.DONE`);
- only ones still kept: a part past its `retain_until` counts as deleted even before the
  hourly purge removes it (as `job_access` treats it), so a deleted part is never in the file
  and the file is not made from anything the retention promise says is gone;
- only ones whose label names as many pages as the part has (otherwise a page cannot be put
  back where it was in the source).

It reads, never writes: no row changes here. The route counts it as a use of the parts, which
keeps them longer, and needs no CSRF token (it is a GET like the other downloads, for the owner
only).
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, undefer

from readablestem.core.types import DocumentResult, Fix
from readablestem.pipeline import (
    assemble,
    checked_words,
    combine,
    decoration,
    figure_images,
    language,
    output_chars,
)
from readablestem.web import drafts, drawing, export_store, ranges, states
from readablestem.web.db import Job, JobStatus, stored_crops, utcnow

# A part's file name is "<name> (pages 31-59).pdf" (`web.routes.parts.part_filename`).
_PART_SUFFIX = re.compile(r"\s*\(pages [^)]*\)\s*$")
DEFAULT_TITLE = "Combined document"
NAMED_AT_MOST = 3  # parts a sentence names before "and N more" (as the review screen's notices)


class PartsChanged(Exception):
    """A part was changed or deleted since the request asked which parts there are."""


@dataclass(frozen=True)
class KeptPart:
    job: Job
    pages: tuple[int, ...]  # 0-based pages of the source this part holds


def kept_parts(
    session: Session, job: Job, now: datetime | None = None, *, to_join: bool = False
) -> list[KeptPart]:
    """The finished parts of `job`'s source that its owner still keeps, in page order.
    `job` must be a part; one that is not has none. A part with a decision still open is a
    draft and is held back by the same rule as a download (`web.output.export_state`). When two
    parts name a page in common (the same pages converted twice) the newest is kept and the
    older one left out, so the file never holds a page twice. `to_join`: read the rows again, each
    with its result, so what is joined is what was asked whether it is ready."""
    # Imported here: `output` imports the app's dependencies, which import the worker, and the
    # worker imports this module. At the top it made `import readablestem.web.worker` fail on
    # its own (tests/test_ops_limits.py run alone).
    from readablestem.web import output

    if not job.part_group:
        return []
    asked = select(Job)
    if to_join:
        asked = asked.options(undefer(Job.result_json)).execution_options(populate_existing=True)
    rows = session.scalars(
        asked.where(
            Job.part_group == job.part_group,
            Job.user_id == job.user_id,  # never another person's, even in the same group
            Job.status == JobStatus.DONE,
            Job.retain_until > (now or utcnow()),
            Job.result_json.is_not(None),
        ).order_by(Job.created_at.desc(), Job.id)
    ).all()
    kept: list[KeptPart] = []
    taken: set[int] = set()
    for row in rows:  # newest first
        pages = ranges.pages_of_label(row.part_label)
        if pages is None or len(pages) != row.page_count or taken & set(pages):
            continue
        if output.export_state(row).key != output.READY:  # a draft is never joined (SW21)
            continue
        taken.update(pages)
        kept.append(KeptPart(row, pages))
    return sorted(kept, key=lambda k: k.pages[0])


def source_filename(first: Job) -> str:
    """The name of the file the parts came from: the first part's name without its part tag."""
    stem, dot, extension = first.filename.rpartition(".")
    return f"{_PART_SUFFIX.sub('', stem)}{dot}{extension}" if dot else first.filename


def title_of(first: Job) -> str:
    """What the file is called (`assemble.document_title`): the title the instructor chose for
    the first part, else the title of the file the parts came from (its name without the part
    tag, the extension and separators), never one part's own heading. It names the Word and
    EPUB files too, so a character that is not text in it is written as
    `output_chars.UNREADABLE`."""
    found = assemble.document_title(first.title_override, "", (), source_filename(first))
    return DEFAULT_TITLE if found.source == assemble.TITLE_STOCK else output_chars.plain(found.text)


def language_check(kept: list[KeptPart]) -> str:
    """The one sentence the combine page says about the file's language ("" when there is
    nothing to say): asked once for the whole, whatever the number of parts, when a part's
    language was assumed or mixed and is not yet confirmed, or when the parts disagree and no
    language has most of them (`combine.common_language`). The answer is made on the part's
    own page, where the language is changed."""
    parts = [states.language_facts(item.job) for item in kept]
    pages = [f"pages {item.job.part_label}" for item in kept]  # as the page's rows say them
    if len(parts) < 2:
        return ""
    tag, check = combine.common_language(parts)
    name = language.language_name(tag)
    if check == "unconfirmed":
        named = [pages[n] for n, (_, unconfirmed) in enumerate(parts) if unconfirmed]
        waiting = len(named)
        more = waiting - NAMED_AT_MOST
        listed = ", ".join(named[:NAMED_AT_MOST]) + (f" and {more} more" if more > 0 else "")
        return (
            f"The language of {checked_words.plural(waiting, 'part')} was assumed or could not be "
            f"settled, so the combined file reads {'it' if waiting == 1 else 'them'} in {name}. "
            f"Open the {'part' if waiting == 1 else 'parts'} for {listed}, then confirm the "
            "language before you post the file: a screen reader reads each passage in the "
            "voice of its language."
        )
    if check == "split":
        return (
            f"The parts are in different languages and no language has most of them, so the "
            f"combined file is set to {name}; each part is read in its own language. Look at each "
            "part's language before you post the file."
        )
    return ""


def _take_pictures(session: Session, job: Job, crops: dict[str, bytes]) -> None:
    """The pictures of a part's own file are those of the joined one, so they are taken from it, as
    when that file is made again (`review.rerender_job_html`): encoding them was most of the wait
    for a scanned book. The file is read only when one is missing. Neither is read through the row,
    which would keep them (the files of a book's parts together can be 100 MB) and would fail for a
    part deleted meanwhile: the route says that, after the pages are joined."""

    def page() -> str | None:
        return session.scalar(select(Job.html).where(Job.id == job.id))

    pictures = session.scalar(select(Job.pictures).where(Job.id == job.id))
    if pictures:
        figure_images.take_back(pictures, page, crops.values())


def combined_html(session: Session, kept: list[KeptPart]) -> tuple[str, str]:
    """(the one HTML file, its title) for `kept` parts. Raises `combine.CombineError`."""
    parts = []
    for item in kept:
        try:
            result = DocumentResult.model_validate(item.job.result_json or {})
        except ValidationError:
            raise combine.CombineError("unreadable_part") from None
        crops = dict(stored_crops(session, item.job.id))
        # A part stored before decorations were settled is settled as its own page is when it
        # is made again (`review.rerender_html`), so a decoration reads the same in both.
        first: dict[str, Fix] = {}
        for fix in result.fixes:
            first.setdefault(fix.element_id, fix)
        decoration.settle(result.elements, first, crops, kept=assemble.KEPT_IMAGE_WORDS)
        parts.append(combine.Part(result, crops, item.pages))
    # The first part last: of more pictures than the cache holds, those drawn first stay.
    for item, part in reversed(list(zip(kept, parts, strict=True))):
        _take_pictures(session, item.job, part.crops)
    drawing.give_back(session)
    title = title_of(kept[0].job)
    contact = next((k.job.contact_line for k in kept if k.job.contact_line), None)
    return combine.combine(parts, title=title, contact=contact), title


def combined_file(
    session: Session,
    kept: list[KeptPart],
    file_type: str,
    *,
    make: Callable[[str, str], bytes],
) -> bytes:
    """The combined file as `file_type` ("html", or what `make(html, title)` builds), built
    once for these parts and kept like the other exports (`web.export_store`) on the first part.
    The HTML is kept whichever type is asked for, and the others are made from it: joining and
    drawing all the pages is most of the work of each. One request at a time makes each file type
    of a source; the next finds it kept. One that waited as long as it may makes it itself.
    The key is the first part's version and `RENDER_VERSION`, and a digest of the title, the contact
    line and each part's id, pages and what its row says that changes with its result
    (`output.moves`, and for a file made again, which can change the result, its two columns). So a
    new decision, a release, a part added, deleted or made again each build once more, and a kept
    file is found without reading a result. Only the page sizes added to an old result
    (`routes.split`) change none of these, and no joined file has them. It is deleted with any part
    of the group (`ops.retention.delete_jobs`). Raises `PartsChanged`, and what `combined_html` and
    `make` raise."""
    from readablestem.web import output  # as in `kept_parts`

    first = kept[0].job
    title = title_of(first)
    contact = next((k.job.contact_line for k in kept if k.job.contact_line), None)
    as_read = {k.job.id: output.moves(k.job) for k in kept}
    parts = [
        repr((k.job.id, k.pages, *as_read[k.job.id], k.job.html_version, k.job.html_stale))
        for k in kept
    ]
    options = "|".join([*parts, contact or ""])

    def key(kind: str) -> str:
        version = first.result_version or 0
        return export_store.key_for(version, export_store.COMBINED + kind, "", title, options)

    def keep(kind: str, data: bytes) -> None:
        """Store it, unless a part was changed or deleted meanwhile. The rows are locked first, in
        the order of everybody who locks several (`restart_clocks`, `delete_jobs`): a stored file
        holds the first part's row, and two requests would each wait for the other."""
        rows = session.execute(
            select(Job.id, Job.status, Job.attempts, Job.result_version, Job.output_version)
            .where(Job.id.in_(as_read))
            .order_by(Job.id)
            .with_for_update()
        )
        if {job_id: tuple(now) for job_id, *now in rows} == as_read:
            export_store.put(session, first.id, key(kind), data)
        session.commit()

    def once(kind: str, build: Callable[[], bytes]) -> bytes:
        found = export_store.get(session, first.id, key(kind))
        if found is not None:
            return found
        with contextlib.ExitStack() as held:
            with contextlib.suppress(drawing.NoTurn):
                name = f"{export_store.COMBINED}{kind}-{first.part_group}"
                held.enter_context(drafts.alone(session, name))
            found = export_store.get(session, first.id, key(kind))
            if found is None:
                found = build()
                keep(kind, found)
        return found

    def draw() -> bytes:
        with drawing.turn(session):
            # A part finished since then was not asked for: it is in the next file.
            now = [k for k in kept_parts(session, first, to_join=True) if k.job.id in as_read]
            if {k.job.id: output.moves(k.job) for k in now} != as_read:
                raise PartsChanged
            return combined_html(session, now)[0].encode("utf-8")

    def convert() -> bytes:
        page = once("html", draw)
        with drawing.turn(session):
            return make(page.decode("utf-8"), title)

    return once(file_type, draw if file_type == "html" else convert)


def number_part_pages(job: Job, result: DocumentResult) -> bool:
    """For a part of a longer file: record which page of that file each page of the part is
    (`DocumentResult.source_pages`), so the part's page markers, like the combined file's,
    say "PDF page 31" for a page that has no printed label. Printed labels (the PDF's own,
    kept when the part was cut out, or a number read from the page) are not touched. True if
    this changed the result (the file written before is then out of date)."""
    pages = ranges.pages_of_label(job.part_label)
    if pages is None or result.source_pages == list(pages):
        return False
    result.source_pages = list(pages)
    return True
