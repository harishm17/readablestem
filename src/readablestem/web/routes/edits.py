"""Edits to what the tool found or missed (T3-5, T3-16): leaving a page out, changing a
paragraph's words, making a line a heading, adding a picture or an equation the tool did
not find, accepting the clean tables in one action.

Every route here is a POST that is CSRF-checked and needs the Review right (`job_access`: a 404
for a stranger, a 403 for someone who may only view), carries the review version its page was
drawn at (a form from an out-of-date tab is refused, not applied), and writes the way a
review decision does (`routes/review.py`): lock the job row, apply the edit to the stored
result, store a `ReviewEdit`, mark the HTML file out of date (it is made again when somebody
asks for it, `jobs.current_file`), count the write. Nothing renders on the click. All of them work
without JavaScript: a redirect to the Split View with a notice, or the page again (422) with
the error beside the field and what was typed kept.

The rules are in `web.page_edits` (structure) and `web.review` (decisions); Undo puts any of
these back (`web.review.undo_last`). Nothing typed is logged.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Collection
from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse, Response
from sqlalchemy.orm import Session

from readablestem.core.types import DocumentResult, Element, Kind
from readablestem.web import events, notation, outcomes, output, page_edits, page_images
from readablestem.web.db import Blob, Job, session_scope
from readablestem.web.deps import (
    ELEMENT_ID,
    CurrentUser,
    PageError,
    UserDep,
    enforce,
    flash,
    get_ctx,
    require_csrf,
)
from readablestem.web.forms import submit_once
from readablestem.web.logsafe import log_event
from readablestem.web.page_edits import StructureChange
from readablestem.web.review import (
    BULK_KEY,
    MODEL_READ_KEY,
    FieldError,
    ReviewChange,
    ReviewInvalid,
    ReviewStale,
    apply_review,
    cell_region,
    field_id,
    is_stale,
    review_anchor,
    store_change,
)
from readablestem.web.review import accept_clean_tables as accept_clean_tables_rule
from readablestem.web.routes.jobs import (
    NOT_FOUND,
    element_ref,
    job_access,
    require_done,
    restart_owner_clock,
)
from readablestem.web.routes.review import (
    _landing,
    _review_edit,
    _split_redirect,
    _stale_page,
    done_message,
    refuse_stale,
    written_with,
)
from readablestem.web.shares import REVIEW

logger = logging.getLogger(__name__)
router = APIRouter()

# The page the person lands on is drawn from the document as it is now.
STALE_FLASH = (
    "Nothing was changed: this document changed after this page was opened. "
    "Look at the page as it is now and make the change again."
)


def page_number(raw: str, count: int) -> int:
    """The 0-based page for a 1-based number in a URL; 404 for anything else."""
    if not raw.isascii() or not raw.isdigit() or not 1 <= int(raw) <= count:
        raise PageError(404, *NOT_FOUND)
    return int(raw) - 1


def write_structure(
    request: Request,
    job_id: str,
    user: CurrentUser,
    version: str,
    make: Callable[[DocumentResult, Job, Session], StructureChange],
    *,
    decision: bool = True,
    acts_on: Callable[[DocumentResult], Collection[str]] | None = None,
) -> tuple[StructureChange, DocumentResult, str]:
    """One structural edit as one transaction: `make` applies it to the stored result and
    returns what to record, with the id of the owned job row (what a redirect is built
    from, never the request's). `decision`: it counts as a decision made (usage events);
    reading an item again is not one. `acts_on`: the elements the edit changes, for an edit
    that moves no other element (`routes.review.refuse_stale`); without it any write since
    the page was drawn refuses the edit. Raises ReviewStale, ReviewInvalid (nothing saved;
    both carry that id as `job_id`) or a PageError (404)."""
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, REVIEW, lock=True)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        refuse_stale(session, job, version, acts_on(result) if acts_on else None)
        open_before = _open_decisions(result)
        try:
            change = make(result, job, session)
        except ReviewInvalid as exc:
            exc.job_id = job.id
            raise
        for element_id, png in change.crops.items():
            session.add(
                Blob(
                    job_id=job.id,
                    kind="crop",
                    element_id=element_id,
                    media_type="image/png",
                    content=png,
                )
            )
        output.output_changed(job, output.PAGE_EDIT)  # the file is made again when asked for
        written = store_change(request, job, result, [change])
        restart_owner_clock(job, user, ctx.settings, request)
        outcomes.record_write(
            session,
            ctx.settings,
            user_id=user.id,
            job=job,
            result=result,
            changes=[change],
            write_mode="structure",
        )
        session.add(_review_edit(job.id, user, change, written))
        if decision:
            events.add_decision(
                session,
                ctx.settings,
                user_id=user.id,
                job=job,
                kind="structure",
                changed=1,
                # "Review completed" only when this edit closed the last decision: an edit to
                # a document that asked for none is not a finished review.
                open_after=_open_decisions(result) if open_before else 1,
            )
        owned_id = job.id
    return change, result, owned_id


def _open_decisions(result: DocumentResult) -> int:
    from readablestem.core import triage

    return triage.open_decisions(result.fixes)


def back_to_page(owned_id: str, number: int) -> RedirectResponse:
    """The Split View of the owned job on page `number` (1-based), at the page tools.
    `owned_id` is the id of the row the ownership check found, never the request's."""
    from readablestem.web.routes.split import review_url

    where = review_url(owned_id, page=number, anchor="page-tools-summary", tools=True)
    return RedirectResponse(where, status_code=303)


# --------------------------------------------------------------------------- pages left out


def _page_action(
    request: Request,
    job_id: str,
    number: str,
    user: CurrentUser,
    version: str,
    action: str,
    after: str = "",
    view: str = "",
    flt: str = "",
) -> Response:
    """`after` "review": the form is on a decision's card (the pages kept as pictures), so
    the reviewer goes on to the next decision, in the view the form was on, instead of to
    the page tools."""
    from readablestem.web.routes.review import LIST_VIEW, keep_filter, list_url
    from readablestem.web.routes.split import _owned_page_count, review_url

    def back(owned_id: str, page_number_: int, result: DocumentResult | None = None) -> Response:
        if after != "review":
            return back_to_page(owned_id, page_number_)
        if view == LIST_VIEW:
            where = RedirectResponse(list_url(owned_id, "needs-decision"), status_code=303)
            return keep_filter(where, flt)
        if result is None:
            return RedirectResponse(review_url(owned_id), status_code=303)
        return _split_redirect(owned_id, result, None)

    count = _owned_page_count(request, job_id, user)
    page = page_number(number, count)

    def make(result: DocumentResult, job: Job, session: Session) -> StructureChange:
        pages = page_edits.page_count(result, job.page_count)
        if action == "omit":
            return page_edits.omit_page(result, page, pages=pages)
        return page_edits.restore_page(result, page)

    try:
        change, result, owned_id = write_structure(request, job_id, user, version, make)
    except (ReviewStale, ReviewInvalid) as exc:
        if isinstance(exc, ReviewInvalid):
            log_event(logger, "review_invalid", job_id=job_id, action=f"{action}_page")
            flash(request, " ".join(e.message for e in exc.errors), undo=False, kind="warning")
        else:
            log_event(logger, "review_stale", job_id=job_id)
            flash(request, STALE_FLASH, undo=False, kind="warning")
        return back(exc.job_id, page + 1)
    log_event(logger, f"page_{action}", job_id=job_id)
    flash(request, change.message, edit=True, kind="success")
    return back(owned_id, page + 1, result)


@router.post("/jobs/{job_id}/pages/{number}/omit", dependencies=[Depends(require_csrf)])
@submit_once("review.omit_page")
def omit_page(
    request: Request,
    job_id: str,
    number: str,
    user: UserDep,
    version: Annotated[str, Form()] = "",
    after: Annotated[str, Form()] = "",
    view: Annotated[str, Form()] = "",
    flt: Annotated[str, Form()] = "",
) -> Response:
    """Leave a page out of review and of the student file (a blank page, a cover). From a
    kept-image card (`after=review`) the reviewer goes on to the next decision."""
    return _page_action(request, job_id, number, user, version, "omit", after, view, flt)


@router.post("/jobs/{job_id}/pages/{number}/restore", dependencies=[Depends(require_csrf)])
@submit_once("review.restore_page")
def restore_page(
    request: Request,
    job_id: str,
    number: str,
    user: UserDep,
    version: Annotated[str, Form()] = "",
) -> Response:
    """Put a page that was left out back."""
    return _page_action(request, job_id, number, user, version, "restore")


# --------------------------------------------------------------------------- text and headings


def _invalid_screen(
    request: Request,
    job_id: str,
    user: CurrentUser,
    page: int,
    target: str,
    exc: ReviewInvalid,
    *,
    change: str = "",
    add: str = "",
    left: str = "",
    top: str = "",
    right: str = "",
    bottom: str = "",
) -> Response:
    """The Split View on `page` (1-based) again, status 422, with the page tools open and
    the error beside the field it is about, what was typed kept."""
    from readablestem.web.routes.split import split_page

    return split_page(
        request,
        job_id,
        user,
        page=str(page),
        invalid=(target, exc),
        status_code=422,
        tools=True,
        change=change,
        add=add,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
    )


def _page_of(request: Request, job_id: str, user: CurrentUser, ref: str) -> tuple[int, str]:
    """The 1-based page and the id of an element of the user's job, named by its id or its
    stable id (404 otherwise)."""
    with session_scope(get_ctx(request).factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
    element_id = element_ref(result, ref)
    element = next((e for e in result.elements if e.id == element_id), None) or next(
        (b.element for b in result.left_out_blocks if b.element.id == element_id), None
    )  # a paragraph left out is still listed on its page, to put back
    if element is None:
        raise PageError(404, *NOT_FOUND)
    return element.page + 1, element_id


@router.post("/jobs/{job_id}/edit/{element_id}", dependencies=[Depends(require_csrf)])
@submit_once("review.edit_element")
def edit_element(
    request: Request,
    job_id: str,
    element_id: str,
    user: UserDep,
    action: Annotated[str, Form()] = "",
    text: Annotated[str, Form()] = "",
    level: Annotated[str, Form()] = "",
    role: Annotated[str, Form()] = "",
    lines: Annotated[str, Form()] = "",
    after: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
) -> Response:
    """Change what the tool did not propose: the words of a paragraph, list item or heading
    (`action=text`), make a paragraph a heading (`action=heading`, with its `level`), or make it
    a sidebar or a quotation, or neither (`action=role`, with `role` `aside`, `quote` or empty),
    or leave a paragraph or list item out of the student file (`action=leave_out`) and put it
    back (`action=put_back`), or split a paragraph or list item into several at the line breaks
    of `lines` (`action=split`). `after` "review": the button is on a decision's card, so the
    review goes on with the next decision, not with the page's tools."""
    if not ELEMENT_ID.match(element_id) or action not in {
        "text",
        "heading",
        "role",
        "leave_out",
        "put_back",
        "split",
    }:
        raise PageError(404, *NOT_FOUND)
    page, element_id = _page_of(request, job_id, user, element_id)

    def make(result: DocumentResult, job: Job, session: Session) -> StructureChange:
        if action == "text":
            return page_edits.edit_text(result, element_id, text)
        if action == "role":
            return page_edits.set_role(result, element_id, role)
        if action == "leave_out":
            return page_edits.leave_out_block(result, element_id)
        if action == "put_back":
            return page_edits.put_back_block(result, element_id)
        if action == "split":
            return page_edits.split_block(result, element_id, lines)
        return page_edits.make_heading(result, element_id, level)

    try:
        # A split moves the reading order of everything after it, so any write since the page
        # was drawn refuses it (no `acts_on`).
        change, _, owned_id = write_structure(
            request,
            job_id,
            user,
            version,
            make,
            acts_on=None if action == "split" else lambda _: [element_id],
        )
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    except ReviewStale as exc:
        log_event(logger, "review_stale", job_id=job_id)
        flash(request, STALE_FLASH, undo=False, kind="warning")
        return back_to_page(exc.job_id, page)
    except ReviewInvalid as exc:
        log_event(logger, "review_invalid", job_id=job_id, action=f"edit_{action}")
        return _invalid_screen(request, job_id, user, page, element_id, exc, change=element_id)
    log_event(logger, f"edit_{action}", job_id=job_id)
    flash(request, change.message, element_id=element_id, edit=True, kind="success")
    if after == "review":
        return RedirectResponse(f"/jobs/{owned_id}/review#decision-title", status_code=303)
    return back_to_page(owned_id, page)


# --------------------------------------------------------------------------- a region of a page

REGION_PAD_PT = 2.0  # a little page round the region in its crop
REGION_DPI = 200  # as the conversion's own crops (`layout.crop`)
REGION_MAX_SIDE_PX = 2048
PICTURE = "picture"
EQUATION = "equation"


def _page_size(
    request: Request, job_id: str, user: CurrentUser, number: str
) -> tuple[int, float, float]:
    """(0-based page, width, height in points) of a page of the user's job."""
    from readablestem.web.routes.review import _load_result
    from readablestem.web.routes.split import resolve_page_sizes

    result = _load_result(request, job_id, user)
    pages = page_edits.page_count(result, 0)
    page = page_number(number, pages)
    sizes = resolve_page_sizes(request, job_id, user, result)
    size = sizes.get(page)
    if size is None:
        raise PageError(
            503,
            "The page could not be read",
            "Try again in a moment.",
            headers={"Retry-After": "5"},
        )
    return page, size[0], size[1]


def region_clip(box: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    p = REGION_PAD_PT
    return box[0] - p, box[1] - p, box[2] + p, box[3] + p


def region_crop_pixels(box: tuple[float, float, float, float]) -> tuple[int, int]:
    """The size in pixels `render_region_crop` makes for this box (its zoom, held to the
    side limit as the render child does), so the page can keep the place of the preview while
    it loads."""
    clip = region_clip(box)
    width, height = clip[2] - clip[0], clip[3] - clip[1]
    scale = min(REGION_DPI / 72.0, (REGION_MAX_SIDE_PX - 1) / max(width, height, 1.0))
    return max(1, round(width * scale)), max(1, round(height * scale))


def render_region_crop(
    pdf: bytes | Callable[[], bytes],
    page: int,
    box: tuple[float, float, float, float],
    cache_as: tuple[str, str] | None = None,
) -> bytes:
    """The crop of a marked region as the student file will carry it (about 200 dpi)."""
    from readablestem.web import page_images

    return page_images.render_region(
        pdf,
        page,
        zoom=REGION_DPI / 72.0,
        max_side=REGION_MAX_SIDE_PX,
        clip=region_clip(box),
        cache_as=cache_as,
    )


@router.get("/jobs/{job_id}/pages/{number}/region.png")
def region_preview(
    request: Request,
    job_id: str,
    number: str,
    user: UserDep,
    left: str = "",
    top: str = "",
    right: str = "",
    bottom: str = "",
) -> Response:
    """The region the reviewer described, as it would be cut from the page: shown before
    anything is added. Rendered now from the job's own upload in the render child, never
    stored; owner only, `private, no-store` like every page image."""
    from readablestem.web import page_images
    from readablestem.web.routes.split import _lazy_upload, _png, _render_failed

    page, width, height = _page_size(request, job_id, user, number)
    try:
        box = page_edits.region_box((width, height), left, top, right, bottom, "region")
    except ReviewInvalid:
        raise PageError(404, *NOT_FOUND) from None
    try:
        with page_images.render_slot(user.id):
            pdf, kept = _lazy_upload(request, job_id, user)
            png = render_region_crop(pdf, page, box, cache_as=kept)
    except page_images.RenderFailed as exc:
        return _render_failed(job_id, exc, "region")
    return _png(png)


@router.post("/jobs/{job_id}/pages/{number}/add", dependencies=[Depends(require_csrf)])
@submit_once("review.add_region")
def add_region(
    request: Request,
    job_id: str,
    number: str,
    user: UserDep,
    kind: Annotated[str, Form()] = "",
    left: Annotated[str, Form()] = "",
    top: Annotated[str, Form()] = "",
    right: Annotated[str, Form()] = "",
    bottom: Annotated[str, Form()] = "",
    alt: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
) -> Response:
    """Add a picture the tool did not find (with the reviewer's alt text), or mark a region
    as an equation: the equation step reads it, and the answer is a decision to make."""
    from readablestem.web import page_images
    from readablestem.web.reread import ReadRefused
    from readablestem.web.routes.split import _upload

    if kind not in {PICTURE, EQUATION}:
        raise PageError(404, *NOT_FOUND)
    enforce(request, "edit_region", user.id)
    page, width, height = _page_size(request, job_id, user, number)
    values = {"kind": kind, "left": left, "top": top, "right": right, "bottom": bottom, "alt": alt}
    state = {"add": kind, "left": left, "top": top, "right": right, "bottom": bottom}

    def refuse(message: str, field: str) -> Response:
        exc = ReviewInvalid([FieldError(field_id(field, str(page + 1)), message)], values)
        return _invalid_screen(request, job_id, user, page + 1, f"page-{page + 1}", exc, **state)

    try:
        box = page_edits.region_box(
            (width, height), left, top, right, bottom, field_id("region", str(page + 1))
        )
    except ReviewInvalid as exc:
        exc.values = values
        return _invalid_screen(request, job_id, user, page + 1, f"page-{page + 1}", exc, **state)
    ctx = get_ctx(request)
    try:
        # Check before anything is rendered or spent that this form is not out of date.
        with session_scope(ctx.factory) as session:
            job = job_access(session, job_id, user, REVIEW)
            require_done(job)
            if is_stale(job.result_version, version):
                raise ReviewStale(job.id)
            result = DocumentResult.model_validate(job.result_json or {})
        page_edits.refuse_left_out(result, page, field_id("add", str(page + 1)))
        if kind == PICTURE:
            # The alt text is checked before the crop is cut: a refusal costs nothing.
            page_edits.check_alt_text(alt, page)
        with page_images.render_slot(user.id):
            pdf = _upload(request, job_id, user)
            png = render_region_crop(pdf, page, box)
            layer = page_images.region_text(pdf, page, region_clip(box)) if kind == EQUATION else ""
        read = None
        if kind == EQUATION:
            # One budget per document's owner, so sharing never raises how fast it can spend.
            enforce(request, "reread", job.user_id)
            read = _read_new_equation(request, job, user, result, page, box, layer, png)

        def make(result: DocumentResult, job: Job, session: Session) -> StructureChange:
            if read is not None:
                return page_edits.add_equation(result, page, box, layer, png, read)
            return page_edits.add_figure(result, page, box, alt, png)

        change, result, owned_id = write_structure(request, job_id, user, version, make)
    except ReviewStale as exc:
        log_event(logger, "review_stale", job_id=job_id)
        flash(request, STALE_FLASH, undo=False, kind="warning")
        return back_to_page(exc.job_id, page + 1)
    except ReviewInvalid as exc:
        log_event(logger, "review_invalid", job_id=job_id, action=f"add_{kind}")
        exc.values = values
        return _invalid_screen(request, job_id, user, page + 1, f"page-{page + 1}", exc, **state)
    except ReadRefused as exc:
        log_event(logger, "review_invalid", job_id=job_id, action="add_equation")
        return refuse(exc.message, "add")
    except page_images.RenderFailed:
        return refuse("The page could not be read just now. Try again in a moment.", "add")
    log_event(logger, f"add_{kind}", job_id=job_id)
    flash(request, change.message, element_id=change.shows, edit=True, kind="success")
    from readablestem.web.routes.split import review_url

    return RedirectResponse(
        review_url(owned_id, item=change.shows, page=page + 1, anchor="decision-title"),
        status_code=303,
    )


def _read_new_equation(
    request: Request,
    job: Job,
    user: CurrentUser,
    result: DocumentResult,
    page: int,
    box: tuple[float, float, float, float],
    layer: str,
    png: bytes,
):
    """The equation step's read of a marked region, made with no lock held. The element
    exists only here (it is added by the same write that stores the answer)."""
    from readablestem.core.types import Element, Kind
    from readablestem.pipeline import run as pipeline_run
    from readablestem.web.reread import read_equation

    element_id = page_edits.next_added_id(result, page)
    element = Element(
        id=element_id,
        kind=Kind.EQUATION,
        page=page,
        bbox=box,
        order=0,
        text=layer or None,
        display="block",
        reasons=["marked_by_reviewer"],
    )
    probe = result.model_copy(deep=True)
    page_edits.insert_element(probe, element.model_copy())
    placed = sorted(probe.elements, key=lambda e: e.order)
    context = pipeline_run.context_texts(placed).get(element_id)
    return read_equation(request, job, user.id, element, png, context)[0]


# --------------------------------------------------------------------------- an equation's card

EMPTY_READ = "The read returned nothing."
GIVEN_BACK = " It did not count against today's reads."
NO_CROP = "There is no picture of this equation to read again."
NOT_WAITING = "This equation is not waiting for a decision."


def _item_refusal(
    request: Request,
    job_id: str,
    user: CurrentUser,
    view: str,
    element_id: str,
    message: str,
) -> Response:
    from readablestem.web.routes.review import _invalid_page

    exc = ReviewInvalid([FieldError(field_id("actions", element_id), message)])
    return _invalid_page(request, job_id, user, view, element_id, exc)


def _after_item(
    owned_id: str, result: DocumentResult, element_id: str, view: str, flt: str
) -> Response:
    """Where the reviewer lands after a new reading on an item's card: the item, to check
    what was read. The address holds the stored element's id, not the one the form sent."""
    from readablestem.web.routes.review import keep_filter, list_url
    from readablestem.web.routes.split import review_url

    stored = next((e.id for e in result.elements if e.id == element_id), None)
    if stored is None:  # the write took it out: the screen, at its first item
        return RedirectResponse(review_url(owned_id), status_code=303)
    if view == "list":
        where = list_url(owned_id, review_anchor(result, stored))
        return keep_filter(RedirectResponse(where, status_code=303), flt)
    where = review_url(owned_id, item=stored, anchor="decision-title")
    return RedirectResponse(where, status_code=303)


def read_again(
    request: Request,
    job_id: str,
    element_id: str,
    user: CurrentUser,
    version: str,
    view: str,
    flt: str,
) -> Response:
    """ "Ask the model to read it again" on an equation card: the equation step reads the item's own
    picture again and the new reading replaces the proposal on the same item, still waiting for a
    decision (`page_edits.read_again`). An empty answer changes nothing and is given back against
    the day's count. Reached from the decision route (`routes.review.review_action`), so the
    form's submit rule is that route's. One read at a time, the same spend controls as marking
    an equation, and one call made with no lock held."""
    from sqlalchemy import select

    from readablestem.pipeline import run as pipeline_run
    from readablestem.web.reread import ReadRefused, is_empty, read_equation

    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        # One budget per document's owner, so sharing never raises how fast it can spend.
        enforce(request, "reread", job.user_id)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        element_id = element_ref(result, element_id)
        stale = _stale_now(session, job, version, written_with(result, element_id))
        png = session.scalar(
            select(Blob.content).where(
                Blob.job_id == job.id, Blob.kind == "crop", Blob.element_id == element_id
            )
        )
    fix = result.fix_for(element_id)
    element = next((e for e in result.elements if e.id == element_id), None)
    if fix is None or element is None or fix.kind is not Kind.EQUATION:
        raise PageError(404, *NOT_FOUND)
    if stale:
        return _stale_page(request, job_id, user, view, element_id, changed=stale.changed)
    if not fix.pending:
        return _item_refusal(request, job_id, user, view, element_id, NOT_WAITING)
    if png is None:
        return _item_refusal(request, job_id, user, view, element_id, NO_CROP)
    reading = element.model_copy(deep=True)
    placed = sorted(result.elements, key=lambda e: e.order)
    context = pipeline_run.context_texts(placed).get(element_id)
    try:
        held = (fix.equation.latex, fix.equation.other_latex) if fix.equation is not None else ()
        read, asked = read_equation(request, job, user.id, reading, bytes(png), context, held=held)
    except ReadRefused as exc:
        return _item_refusal(request, job_id, user, view, element_id, exc.message)
    if is_empty(read):
        return _item_refusal(request, job_id, user, view, element_id, EMPTY_READ + GIVEN_BACK)
    try:
        change, result, owned_id = write_structure(
            request,
            job_id,
            user,
            version,
            lambda stored, job, session: page_edits.read_again(stored, reading, read, fresh=asked),
            decision=False,
            acts_on=lambda stored: written_with(stored, element_id),
        )
    except ReviewStale as exc:
        return _stale_page(request, job_id, user, view, element_id, changed=exc.changed)
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    log_event(logger, "read_again", job_id=job_id, element_id=element_id)
    flash(request, change.message, element_id=element_id, kind="success")
    return _after_item(owned_id, result, element_id, view, flt)


def not_an_equation(
    request: Request,
    job_id: str,
    element_id: str,
    user: CurrentUser,
    version: str,
    view: str,
    flt: str,
) -> Response:
    """ "Not an equation" on an equation card: its glyphs go back to the text
    (`page_edits.not_an_equation`), recorded as a structural edit the reviewer can undo, and
    the reviewer goes on to the next decision. No model is asked."""
    from readablestem.web import queue
    from readablestem.web.routes.review import _invalid_page

    try:
        decided: list[str | None] = []

        def make(result: DocumentResult, job: Job, session: Session) -> StructureChange:
            real = element_ref(result, element_id)
            decisions = queue.decisions(result)
            nxt = queue.next_open(decisions, queue.find(decisions, real))
            decided[:] = [real, nxt.key if nxt is not None else None]
            return page_edits.not_an_equation(result, real)

        change, _, owned_id = write_structure(request, job_id, user, version, make)
    except ReviewStale:
        return _stale_page(request, job_id, user, view, element_id)
    except ReviewInvalid as exc:
        log_event(logger, "review_invalid", job_id=job_id, action="not_equation")
        return _invalid_page(request, job_id, user, view, element_id, exc)
    except LookupError:
        raise PageError(404, *NOT_FOUND) from None
    from readablestem.web.routes.review import keep_filter, list_url
    from readablestem.web.routes.split import review_url

    real, after = decided
    log_event(logger, "not_equation", job_id=job_id, element_id=real)
    flash(request, change.message, element_id=after, kind="success")
    if view == "list":
        anchor = f"item-{after}" if after else "review-progress"
        return keep_filter(RedirectResponse(list_url(owned_id, anchor), status_code=303), flt)
    return RedirectResponse(review_url(owned_id, item=after), status_code=303)


# --------------------------------------------------------------------------- tables (T3-11)


def write_review(
    request: Request,
    job_id: str,
    user: CurrentUser,
    version: str,
    make: Callable[[DocumentResult], list[ReviewChange]],
    *,
    kind: str,
    acts_on: Callable[[DocumentResult], Collection[str]] | None = None,
) -> tuple[list[ReviewChange], DocumentResult, str]:
    """Review decisions as one write, as the decision route makes them: lock the job, apply
    `make` to the stored result, store a `ReviewEdit` for each fix it changed, count the
    write. Returns the id of the owned job row too (what a redirect is built from, never
    the request's). `acts_on`: the elements the write may change (a table and its equations,
    every item of the kind a many-item action writes); a write since the page was drawn that
    touched none of them does not refuse it (`routes.review.refuse_stale`). Raises
    ReviewStale, ReviewInvalid (nothing saved; both carry that id as `job_id`) or a
    PageError."""
    ctx = get_ctx(request)
    with (
        session_scope(ctx.factory) as session,
        notation.in_force(ctx.factory, ctx.settings, job_id),
    ):
        job = job_access(session, job_id, user, REVIEW, lock=True)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        refuse_stale(session, job, version, acts_on(result) if acts_on else None)
        try:
            changes = make(result)
        except ReviewInvalid as exc:
            exc.job_id = job.id
            raise
        output.output_changed(job, output.DECISION)  # the file is made again when asked for
        written = store_change(request, job, result, changes)
        restart_owner_clock(job, user, ctx.settings, request)
        outcomes.record_write(
            session,
            ctx.settings,
            user_id=user.id,
            job=job,
            result=result,
            changes=changes,
            write_mode=kind,
        )
        session.add_all(_review_edit(job.id, user, c, written) for c in changes)
        events.add_decision(
            session,
            ctx.settings,
            user_id=user.id,
            job=job,
            kind=kind,
            changed=len(changes),
            open_after=_open_decisions(result),
        )
        owned_id = job.id
    return changes, result, owned_id


def _stale_now(
    session: Session, job: Job, version: str, acts_on: Collection[str]
) -> ReviewStale | None:
    """`refuse_stale` as an answer, for a route that checks before it spends a read."""
    try:
        refuse_stale(session, job, version, acts_on)
    except ReviewStale as exc:
        return exc
    return None


def _all_tables(result: DocumentResult) -> list[str]:
    """Every table: the items the "accept the clean tables" action may write."""
    return [f.element_id for f in result.fixes if f.kind is Kind.TABLE]


def _marked_bulk(result: DocumentResult) -> list[ReviewChange]:
    """The clean tables accepted, each marked in the record as one of an action (T3-6)."""
    changes = accept_clean_tables_rule(result)
    for change in changes:
        change.after[BULK_KEY] = True
    return changes


@router.post("/jobs/{job_id}/tables/accept-clean", dependencies=[Depends(require_csrf)])
@submit_once("review.accept_clean_tables")
def accept_clean_tables(
    request: Request,
    job_id: str,
    user: UserDep,
    version: Annotated[str, Form()] = "",
    view: Annotated[str, Form()] = "",
) -> Response:
    """Accept every table that waits although nothing was found wrong with it, in one
    action (one write: Undo takes all of them back)."""
    from readablestem.web.routes.review import GROUP_FLASH, LIST_VIEW, _stale_page, list_url
    from readablestem.web.routes.split import review_url

    view = LIST_VIEW if view == LIST_VIEW else "split"
    try:
        changes, result, owned_id = write_review(
            request, job_id, user, version, _marked_bulk, kind="group", acts_on=_all_tables
        )
    except ReviewStale as exc:
        return _stale_page(request, job_id, user, view, "tables", changed=exc.changed)
    except ReviewInvalid as exc:
        log_event(logger, "review_invalid", job_id=job_id, action="accept_clean")
        flash(request, " ".join(e.message for e in exc.errors), undo=False, kind="warning")
        where = (
            list_url(exc.job_id, "group-tables") if view == LIST_VIEW else review_url(exc.job_id)
        )
        return RedirectResponse(where, status_code=303)
    n = len(changes)
    log_event(logger, "review_accept_clean", job_id=job_id, changed=n)
    flash(
        request,
        f"Accepted {n} clean {'table' if n == 1 else 'tables'}.",
        element_id=GROUP_FLASH + "tables",
        kind="success",
    )
    if view == LIST_VIEW:
        return RedirectResponse(_landing(owned_id, result, changes[-1].element_id), status_code=303)
    return _split_redirect(owned_id, result, None)


@router.post("/jobs/{job_id}/tables/{element_id}/read-cell", dependencies=[Depends(require_csrf)])
@submit_once("review.read_cell")
def read_cell(
    request: Request,
    job_id: str,
    element_id: str,
    user: UserDep,
    row: Annotated[str, Form()] = "",
    col: Annotated[str, Form()] = "",
    version: Annotated[str, Form()] = "",
) -> Response:
    """Read a table's maths cell with the equation step (the model reads the cell's crop),
    and put what it read through the cell's edit checks as if it had been typed: it is
    saved when it passes, and shown in the cell's box with what differs from the PDF when
    it does not. The same spend controls as marking an equation."""
    from readablestem.pipeline import table_step
    from readablestem.web.reread import ReadRefused, read_equation
    from readablestem.web.routes.review import _invalid_page
    from readablestem.web.routes.split import _upload

    if not ELEMENT_ID.match(element_id):
        raise PageError(404, *NOT_FOUND)
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        job = job_access(session, job_id, user, REVIEW)
        # One budget per document's owner, so sharing never raises how fast it can spend.
        enforce(request, "reread", job.user_id)
        require_done(job)
        result = DocumentResult.model_validate(job.result_json or {})
        element_id = element_ref(result, element_id)
        stale = _stale_now(session, job, version, written_with(result, element_id))
    fix = result.fix_for(element_id)
    element = next((e for e in result.elements if e.id == element_id), None)
    if fix is None or element is None or fix.kind is not Kind.TABLE:
        raise PageError(404, *NOT_FOUND)
    if stale:
        return _stale_page(request, job_id, user, "split", element_id, changed=stale.changed)
    values = {"row": row, "col": col}

    def refuse(message: str) -> Response:
        exc = ReviewInvalid([FieldError(field_id("cell", element_id), message)], values)
        return _invalid_page(request, job_id, user, "split", element_id, exc)

    found = cell_region(fix, element, row, col)
    if isinstance(found, str):
        return refuse(found)
    grid, cell, box = found
    reading = Element(
        id=f"{element_id}-r{cell.row}c{cell.col}",
        kind=Kind.EQUATION,
        page=element.page,
        bbox=box,
        order=0,
        text=table_step.cell_text_layer(grid, cell, element),
        display="inline",
        reasons=["table_cell"],
    )
    try:
        with page_images.render_slot(user.id):
            png = render_region_crop(_upload(request, job_id, user), element.page, box)
        read, _ = read_equation(request, job, user.id, reading, png, element.caption)
    except page_images.RenderFailed:
        return refuse("The page could not be read just now. Try again in a moment.")
    except ReadRefused as exc:
        return refuse(exc.message)
    if read.equation is None or not read.equation.latex.strip():
        return refuse(NOT_READ)
    form = {"change": "cell", "row": row, "col": col, "cell": read.equation.latex}
    try:
        changes, result, owned_id = write_review(
            request,
            job_id,
            user,
            version,
            lambda stored: _marked_model_read(apply_review(stored, element_id, "edit", form)).every,
            kind="single",
            acts_on=lambda stored: written_with(stored, element_id),
        )
    except ReviewStale as exc:
        return _stale_page(request, job_id, user, "split", element_id, changed=exc.changed)
    except ReviewInvalid as exc:
        # What it read does not pass as it stands: shown in the cell's box, with what
        # differs from the PDF, for the reviewer to correct or to use anyway.
        log_event(logger, "review_invalid", job_id=job_id, action="read_cell")
        return _invalid_page(request, job_id, user, "split", element_id, exc)
    change = changes[0]
    log_event(
        logger, "review", job_id=job_id, element_id=element_id, action="edit", change="read_cell"
    )
    message = "The cell was read.  " + done_message(change, element)
    flash(request, message, element_id=element_id, kind="success")
    from readablestem.web.routes.split import review_url

    return RedirectResponse(review_url(owned_id, item=element_id), status_code=303)


NOT_READ = "This cell could not be read as math. Type the LaTeX yourself."


def _marked_model_read(change: ReviewChange) -> ReviewChange:
    """A cell the model read, marked as such in the record (T3-6)."""
    change.after[MODEL_READ_KEY] = True
    return change
