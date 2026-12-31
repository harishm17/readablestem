"""One submit rule (SW43): a repeated submit is answered as the first one was.

A double click, a slow page clicked again, or a tab reloaded after a POST used to reach
each handler's own conflict rule (a stale version, a duplicate name, a pending upload) and
come back as a failure ("not saved") although the first request had worked. Two halves:

- In the page: the `form(key)` macro (`templates/components/forms.html`) writes a hidden
  `request_token`, a random value minted when the form is drawn, beside the CSRF token, and
  the form's busy label. `static/app.js` marks the form as submitting and blocks a second
  submit of it until the next page.
- On the server: `submit_once(key)` wraps the handler of each form in `FORMS`. The first
  request with a token runs the action; the token's row (`db.RequestToken`) is written in
  the same transaction as the action (`_attach`, on the first commit that writes), and
  the answer it got (status, redirect target, one-time notices) is stored on the row. A
  request whose row exists returns that answer and runs nothing; one that arrives while the
  first is still running waits for it (`_LOCKS` in this process; on Postgres the unique key
  makes a second process wait on the row) and returns the same answer.

A repeat is the same form with the same fields: the row's key is made from the token and what was
sent (`_submitted`), so another answer from a page the browser went back to runs as its own.

The token is not a CSRF token and does not replace one: the CSRF check runs first. It is
looked up with the signed-in user's id, so another person's token replays nothing. A
request without a token (a form not drawn by the macro, a script) is handled as before.
A failed request (status 400 or more) keeps no row, so trying again runs again. A row without
an answer whose request is over (the server stopped, or lost the database, after it had saved)
says that something was saved and not what: its repeat runs nothing and is sent back to look.

Rows hold no document content. They go when the session ends (`forget_user`: sign-out,
blocked, removed), with the account (`ops.retention.erase_user`), and once older than a
session can live (`purge`). The one row without a user is the account deletion's: the
repeat of "Delete my account" arrives signed out, so its row is kept with no user, tied to
that browser's session, until the session would have lapsed.

`FORMS` is the census of the forms that follow the rule: every form of a signed-in person
that the macro draws (the review, create, convert, delete, setting and feedback forms and
the account deletion). The sign-in and sign-out forms are in it with `FormRow.token` False:
the macro draws them with the busy label and the page's block on a second submit but no
request token, because the token is looked up with a signed-in user's id and these arrive
without one (their repeat is answered by the identity provider or the session itself). One
form stays outside it: "Download the draft anyway" answers with a file, so the page does not
change and a blocked form would stay blocked. The rule is described in `docs/web.md`,
"Forms: the one submit rule".
"""

from __future__ import annotations

import functools
import hashlib
import inspect
import json
import logging
import re
import secrets
import threading
import time
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

import anyio
from fastapi import Request
from sqlalchemy import delete, event, insert, select
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.exc import TimeoutError as SATimeoutError
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool
from starlette.responses import RedirectResponse, Response

from readablestem.web.database import as_utc
from readablestem.web.db import RequestToken, session_scope, utcnow
from readablestem.web.logsafe import log_event, log_exception

logger = logging.getLogger(__name__)

REQUEST_TOKEN_FIELD = "request_token"
_TOKEN = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
# The session key that ties the account deletion's row (no user) to the browser it was made in.
SESSION_GONE = "rt_gone"
# How long a repeat waits for the first request to finish. An upload may take minutes
# (its probes and Word or PowerPoint conversions have their own budgets in `routes.uploads`).
WAIT_S = 300.0
# How long it waits for one in another process. Two run beside each other only while a deploy
# replaces one, and the old one is ended 35 s after it was told to stop (`drainingSeconds` in
# .railway/railway.ts).
WAIT_ELSEWHERE_S = 40.0
_POLL_S = 0.05
# Begins the id of every row this process writes.
_PROCESS = secrets.token_hex(8)

STILL_SAVING = (
    409,
    "Still saving",
    "Your first click is still being saved. Reload this page in a moment to see the result. "
    "Nothing was done twice.",
)
CUT_OFF = (
    "The server stopped before it could answer. Check here whether this was saved before you "
    "send it again."
)


# What a pressed button says while its request is on the way. One table for every form,
# so the words match; SW10's button macro reads it too.
BUSY_LABELS = {
    "adding": "Adding…",
    "deleting": "Deleting…",
    "opening": "Opening…",
    "reading": "Reading…",
    "removing": "Removing…",
    "saving": "Saving…",
    "sending": "Sending…",
    "signing_in": "Signing in…",
    "signing_out": "Signing out…",
    "starting": "Starting…",
    "stopping": "Stopping…",
    "undoing": "Undoing…",
    "uploading": "Uploading…",
}


@dataclass(frozen=True)
class FormRow:
    """One POST form that follows the rule: the form key the macro takes, the busy label's key
    in `BUSY_LABELS`, and whether it carries a request token."""

    key: str
    busy: str
    token: bool = True

    @property
    def busy_label(self) -> str:
        return BUSY_LABELS[self.busy]


FORMS: dict[str, FormRow] = {
    row.key: row
    for row in (
        # Decide: the review screen, the table card and the page tools.
        FormRow("review.decide", "saving"),
        FormRow("review.undo", "undoing"),
        FormRow("review.read_cell", "reading"),
        FormRow("review.edit_element", "saving"),
        FormRow("review.add_region", "adding"),
        FormRow("review.omit_page", "saving"),
        FormRow("review.restore_page", "saving"),
        FormRow("course.remember", "saving"),
        FormRow("course.suggestions", "adding"),
        # Create, and the course, share and admin forms that sit with them.
        FormRow("course.create", "adding"),
        FormRow("course.starter", "adding"),
        FormRow("course.add_entry", "adding"),
        FormRow("course.attach", "adding"),
        FormRow("course.rename", "saving"),
        FormRow("course.delete", "deleting"),
        FormRow("course.remove_entry", "removing"),
        FormRow("share.add", "saving"),
        FormRow("share.revoke", "removing"),
        # People with access to a whole course (`web.shares`, WS27.1, behind FEATURE_COURSE_GRANTS).
        # The remove form is drawn twice: the button asks, the question's button removes.
        FormRow("people.add", "saving"),
        FormRow("people.remove", "removing"),
        FormRow("admin.allow", "adding"),
        FormRow("admin.remove", "removing"),
        FormRow("admin.block", "saving"),
        FormRow("admin.unblock", "saving"),
        FormRow("admin.link", "adding"),
        FormRow("admin.unlink", "removing"),
        FormRow("report.send", "sending"),
        FormRow("admin.report_close", "saving"),
        # Convert: an upload, the parts of a large file, the sample and "Try again".
        FormRow("upload.create", "uploading"),
        FormRow("upload.parts", "starting"),
        FormRow("upload.sample", "opening"),
        FormRow("job.retry", "starting"),
        FormRow("job.cancel", "stopping"),
        # Documents and uploads: the delete forms are drawn twice, as the people forms are: the
        # button asks (the answer is the question, nothing is written, so no row is kept) and
        # the question's button deletes. The asking button's own busy label says "Opening…".
        FormRow("job.delete", "deleting"),
        FormRow("upload.discard", "deleting"),
        FormRow("job.keep", "saving"),
        FormRow("batch.keep", "saving"),
        FormRow("job.language", "saving"),
        FormRow("job.cut_off", "saving"),
        FormRow("job.title", "saving"),
        FormRow("job.contact", "saving"),
        FormRow("job.read_through", "saving"),
        FormRow("job.feedback", "sending"),
        FormRow("account.name", "saving"),
        FormRow("account.keep_default", "saving"),
        FormRow("course.save_entry", "saving"),
        # Sign in and out: no signed-in user, so no request token (`token` False): the busy
        # label and the page's block on a second submit only.
        FormRow("signin.google", "signing_in", token=False),
        FormRow("signin.microsoft", "signing_in", token=False),
        FormRow("signin.dev", "signing_in", token=False),
        FormRow("signout", "signing_out", token=False),
        # The account deletion's repeat arrives signed out (see the module docstring).
        FormRow("account.delete", "deleting"),
    )
}


def form_row(key: str) -> FormRow:
    """The registry row of `key`; the macro raises at render when the key is unknown."""
    try:
        return FORMS[key]
    except KeyError:
        raise KeyError(f"form key {key!r} is not in web.forms.FORMS") from None


def mint_token() -> str:
    """A new request token, one per drawn form."""
    return secrets.token_urlsafe(24)


def busy_label(key: str) -> str:
    """The busy words of a form key, or of a `BUSY_LABELS` key."""
    return BUSY_LABELS[key] if key in BUSY_LABELS else form_row(key).busy_label


# --------------------------------------------------------------------------- the claim


@dataclass
class _Claim:
    """The request's token while its handler runs. `_attach` writes the row on the first
    commit that writes; `lost` says another process wrote it first."""

    user_id: str | None
    token: str
    route: str
    attached: bool = False
    lost: bool = False
    row_id: str = field(default_factory=lambda: _PROCESS + secrets.token_hex(8))


_CLAIM: ContextVar[_Claim | None] = ContextVar("request_claim", default=None)


def _writes(session: Session) -> bool:
    return bool(
        session.info.get("rt_wrote")
        or session.new
        or session.deleted
        or any(session.is_modified(obj) for obj in session.dirty)
    )


def _note_flush(session: Session, _context: Any) -> None:
    if session.new or session.deleted or any(session.is_modified(o) for o in session.dirty):
        session.info["rt_wrote"] = True


def _note_execute(state: Any) -> None:
    if state.is_insert or state.is_update or state.is_delete:
        state.session.info["rt_wrote"] = True


def _attach(session: Session) -> None:
    """Before the first commit of this request that writes: the token's row, in the same
    transaction as the action, so the two are kept or rolled back together."""
    claim = _CLAIM.get()
    if claim is None or claim.attached or not _writes(session):
        return
    try:
        session.execute(
            insert(RequestToken).values(
                id=claim.row_id,
                user_id=claim.user_id,
                token=claim.token,
                route=claim.route,
                outcome=None,
                created_at=utcnow(),
            )
        )
    except IntegrityError:
        claim.lost = True  # another process holds this token: its answer is the one
        raise
    claim.attached = True


def _reset_flag(session: Session, *_: Any) -> None:
    session.info.pop("rt_wrote", None)


def install(factory: sessionmaker[Session]) -> None:
    """Listen on the app's sessions, so a claimed token rides on the action's commit."""
    event.listen(factory, "after_flush", _note_flush)
    event.listen(factory, "do_orm_execute", _note_execute)
    event.listen(factory, "before_commit", _attach)
    event.listen(factory, "after_commit", _reset_flag)
    event.listen(factory, "after_rollback", _reset_flag)


# --------------------------------------------------------------------------- waiting


class _Locks:
    """One lock per (user, token) in this process: the second request waits here until the
    first has stored its answer."""

    def __init__(self) -> None:
        self._mutex = threading.Lock()
        self._held: dict[tuple[str | None, str], tuple[threading.Lock, int]] = {}

    def _get(self, key: tuple[str | None, str]) -> threading.Lock:
        with self._mutex:
            lock, users = self._held.get(key, (threading.Lock(), 0))
            self._held[key] = (lock, users + 1)
            return lock

    def _put(self, key: tuple[str | None, str]) -> None:
        with self._mutex:
            lock, users = self._held[key]
            if users <= 1:
                del self._held[key]
            else:
                self._held[key] = (lock, users - 1)

    async def acquire(self, key: tuple[str | None, str]) -> bool:
        lock = self._get(key)
        deadline = time.monotonic() + WAIT_S
        while not lock.acquire(blocking=False):
            if time.monotonic() > deadline:
                self._put(key)
                return False
            await anyio.sleep(_POLL_S)
        return True

    def release(self, key: tuple[str | None, str]) -> None:
        lock, _ = self._held[key]
        lock.release()
        self._put(key)


_LOCKS = _Locks()


@dataclass(frozen=True)
class _Found:
    row_id: str
    outcome: dict[str, Any] | None
    created_at: datetime | None

    def over(self) -> bool:
        """No request will store an answer any more. For one that holds the token's lock
        (`_LOCKS`): a request of this process with that token has ended."""
        if self.row_id.startswith(_PROCESS) or self.created_at is None:
            return True
        return (utcnow() - self.created_at).total_seconds() > WAIT_ELSEWHERE_S


def _lookup(factory: sessionmaker[Session], user_id: str | None, token: str) -> _Found | None:
    with session_scope(factory) as session:
        query = select(RequestToken.id, RequestToken.outcome, RequestToken.created_at)
        query = query.where(
            RequestToken.token == token,
            RequestToken.user_id.is_(None) if user_id is None else RequestToken.user_id == user_id,
        )
        row = session.execute(query.limit(1)).first()
    return None if row is None else _Found(row[0], row[1], as_utc(row[2]))


async def _settled(
    factory: sessionmaker[Session], user_id: str | None, token: str
) -> _Found | None:
    """The row's answer, waiting while its request is still finishing (another process).
    None when the row is gone (that request failed, so this one runs). Without an answer when
    its request ended without one (`_Found.over`)."""
    deadline = time.monotonic() + WAIT_ELSEWHERE_S
    while True:
        found = await run_in_threadpool(_lookup, factory, user_id, token)
        if found is None or found.outcome is not None or found.over():
            return found
        if time.monotonic() > deadline:
            return found
        await anyio.sleep(_POLL_S * 4)


# --------------------------------------------------------------------------- answers


def _flash_list(request: Request) -> list[dict[str, Any]]:
    from readablestem.web.deps import SESSION_FLASH

    items = request.session.get(SESSION_FLASH, [])
    return list(items) if isinstance(items, list) else []


def _back(request: Request) -> str:
    """Where a repeat goes when there is no address stored for it: the page its form was on. A
    form on the answer to a POST (a question before a deletion, a refused save) was on no page of
    its own (`return_to`): then the nearest page above that address, else the documents list."""
    from readablestem.web.return_to import address_in, return_path, safe_return

    if page := return_path(request):
        return page
    referer = address_in(request, "referer")
    path = referer.path if referer.netloc == request.url.netloc else ""
    while path := path.rpartition("/")[0]:
        if page := safe_return(request, path):
            return page
    return "/app"


def _outcome(request: Request, response: Response, notices: list[dict[str, Any]]) -> dict:
    location = response.headers.get("location")
    if 300 <= response.status_code < 400 and location:
        return {"status": response.status_code, "location": location, "notices": notices}
    return {"status": 303, "location": _back(request), "notices": notices}


def _replay(request: Request, row: FormRow, outcome: dict[str, Any]) -> Response:
    from readablestem.web.deps import SESSION_FLASH

    notices = [n for n in outcome.get("notices") or [] if isinstance(n, dict)]
    if notices:
        request.session[SESSION_FLASH] = (_flash_list(request) + notices)[-5:]
    log_event(logger, "request_replayed", form=row.key)
    status = outcome.get("status")
    status = status if isinstance(status, int) and 300 <= status < 400 else 303
    return RedirectResponse(str(outcome.get("location") or "/app"), status_code=status)


def _cut_off(request: Request, row: FormRow) -> Response:
    """The answer to a repeat whose first request saved something and never said what: the page
    the form was on, as it is now, and nothing is run again."""
    from readablestem.web.deps import flash

    flash(request, CUT_OFF, undo=False, kind="warning")
    log_event(logger, "request_cut_off", logging.WARNING, form=row.key)
    # The page that chooses the parts of a file does not show a part that was started and not noted.
    back = "/app" if row.key == "upload.parts" else _back(request)
    return RedirectResponse(back, status_code=303)


def _store(factory: sessionmaker[Session], row_id: str, outcome: dict[str, Any] | None) -> None:
    """Keep the answer on the row; None: the request failed, so the row goes."""
    with session_scope(factory) as session:
        if outcome is None:
            session.execute(delete(RequestToken).where(RequestToken.id == row_id))
        else:
            found = session.get(RequestToken, row_id)
            if found is not None:
                found.outcome = outcome


async def _submitted(request: Request, from_form: bool) -> str | None:
    """What a repeat of this submit has in common with it: the form's token and everything sent
    with it. The same form sent again with another answer (Back, then another button) is not a
    repeat. An upload, whose handler reads the body itself, has only its token."""
    value: object = request.query_params.get(REQUEST_TOKEN_FIELD)
    sent: list[tuple[str, str]] = []
    if value is None and from_form:
        content_type = request.headers.get("content-type", "")
        if content_type.startswith(("application/x-www-form-urlencoded", "multipart/form-data")):
            form = await request.form()
            value = form.get(REQUEST_TOKEN_FIELD)
            sent = [
                (k, v if isinstance(v, str) else v.filename or "") for k, v in form.multi_items()
            ]
    if not isinstance(value, str) or not _TOKEN.fullmatch(value):
        return None
    return hashlib.sha256(json.dumps([value, sent]).encode()).hexdigest() if sent else value


Handler = Callable[..., Any]


def mark_of(*saved: str | None) -> str:
    """A short mark of the text a form was drawn with. The form sends it back as `was`."""
    return hashlib.sha256(json.dumps([text or "" for text in saved]).encode()).hexdigest()[:16]


def changed_since(was: str, *saved: str | None) -> bool:
    """Whether the stored text is another one than when the form was drawn (a second tab), so
    that saving would replace a newer text nobody was shown. A form without a mark is taken."""
    return bool(was) and was != mark_of(*saved)


def submit_once(key: str, *, from_form: bool = True) -> Callable[[Handler], Handler]:
    """Wrap the handler of the form `key` in the rule (module docstring). `from_form` False:
    the handler reads the body itself (the upload), so the token comes in the action's
    query string, where the macro puts it for that form."""
    row = form_row(key)

    def decorate(handler: Handler) -> Handler:
        is_async = inspect.iscoroutinefunction(handler)

        async def call(kwargs: dict[str, Any]) -> Response:
            if is_async:
                return await handler(**kwargs)
            return await run_in_threadpool(functools.partial(handler, **kwargs))

        @functools.wraps(handler)
        async def endpoint(**kwargs: Any) -> Response:
            request: Request = kwargs["request"]
            token = await _submitted(request, from_form)
            if token is None:
                return await call(kwargs)
            return await _once(request, row, token, lambda: call(kwargs))

        # FastAPI reads the parameters from here; the handler's module resolves the
        # annotations (they are strings there), not this one.
        endpoint.__signature__ = inspect.signature(handler, eval_str=True)  # ty: ignore[missing-attribute]
        return endpoint

    return decorate


async def _once(
    request: Request, row: FormRow, token: str, run: Callable[[], Awaitable[Response]]
) -> Response:
    from readablestem.web.deps import current_user, get_ctx

    factory = get_ctx(request).factory
    user = await run_in_threadpool(current_user, request)
    if user is None:
        # Signed out: only the account deletion's own repeat, in the browser it was made in.
        if request.session.get(SESSION_GONE) == token:
            found = await run_in_threadpool(_lookup, factory, None, token)
            if found is not None and found.outcome is not None:
                return _replay(request, row, found.outcome)
        return await run()
    key = (user.id, token)
    if not await _LOCKS.acquire(key):
        raise _still_saving()
    try:
        found = await _settled(factory, user.id, token)
        if found is not None:
            if found.outcome is None:
                return _cut_off(request, row)
            return _replay(request, row, found.outcome)
        return await _first(request, row, token, user.id, run)
    finally:
        _LOCKS.release(key)


def _still_saving() -> Exception:
    from readablestem.web.deps import PageError

    return PageError(*STILL_SAVING)


async def _first(
    request: Request,
    row: FormRow,
    token: str,
    user_id: str,
    run: Callable[[], Awaitable[Response]],
) -> Response:
    from readablestem.web.deps import SESSION_CSRF, get_ctx

    factory = get_ctx(request).factory
    gone = row.key == "account.delete"  # the user row goes in the same transaction
    claim = _Claim(None if gone else user_id, token, row.key)
    flashes = len(_flash_list(request))
    csrf = request.session.get(SESSION_CSRF)
    reset = _CLAIM.set(claim)
    try:
        response = await run()
    except IntegrityError:
        if not claim.lost:
            raise
        found = await _settled(factory, user_id, token)
        if found is None:
            raise _still_saving() from None
        if found.outcome is None:
            return _cut_off(request, row)
        return _replay(request, row, found.outcome)
    except (DBAPIError, SATimeoutError):
        raise  # what it had saved stays, and so does its row: a repeat must not save it twice
    except BaseException:
        if claim.attached:
            await run_in_threadpool(_store, factory, claim.row_id, None)
        raise
    finally:
        _CLAIM.reset(reset)
    if not claim.attached:
        return response  # nothing was written: a repeat may run again
    if response.status_code >= 400:
        await run_in_threadpool(_store, factory, claim.row_id, None)
        return response
    notices = _flash_list(request)[flashes:] if not gone else _flash_list(request)
    outcome = _outcome(request, response, notices)
    try:
        await run_in_threadpool(_store, factory, claim.row_id, outcome)
    except (DBAPIError, SATimeoutError) as exc:  # the action is saved, so this is still its answer
        log_exception(logger, "request_answer_not_kept", exc, form=row.key)
    if gone and request.session.get(SESSION_CSRF) is None and isinstance(csrf, str):
        # Signed out now; the repeat of this click still carries the page's CSRF token.
        request.session[SESSION_CSRF] = csrf
        request.session[SESSION_GONE] = token
    return response


# --------------------------------------------------------------------------- clean-up


def forget_user(session: Session, user_id: str) -> None:
    """The person's session ended (sign-out, blocked, removed): their rows go, in the
    caller's transaction."""
    session.execute(delete(RequestToken).where(RequestToken.user_id == user_id))


def purge(session: Session, now: datetime) -> int:
    """Rows older than a session can live (`app.SESSION_MAX_AGE_S`), the account deletion's
    included. Returns how many went."""
    from readablestem.web.app import SESSION_MAX_AGE_S

    cutoff = now - timedelta(seconds=SESSION_MAX_AGE_S)
    result = session.execute(delete(RequestToken).where(RequestToken.created_at < cutoff))
    return int(getattr(result, "rowcount", 0) or 0)
