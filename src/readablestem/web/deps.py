"""Per-app state, the signed-in user, CSRF tokens, flash messages and page rendering.

Everything a route needs hangs off one `AppContext` on `app.state`, so tests can build
several independent apps (each with its own database) in one process.
"""

from __future__ import annotations

import base64
import hmac
import logging
import re
import secrets
import threading
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from fastapi import Depends, Request
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from starlette.responses import Response

from readablestem.config import Settings
from readablestem.core.types import ModelCall
from readablestem.ops import limits as spend_limits
from readablestem.source import intake as source_intake
from readablestem.source import pandoc as pandoc_step
from readablestem.web import (
    bulk_accept,
    dev_only,
    office_convert,
    provider_health,
    recipients,
    report_item,
    retention,
    seo,
    signin_words,
    uploads,
)
from readablestem.web.abuse import RateLimiter, client_ip
from readablestem.web.database import utc_today
from readablestem.web.db import User, session_scope
from readablestem.web.logsafe import log_event
from readablestem.web.provider_health import HEALTH, ProviderHealth
from readablestem.web.quota import retry_after, spent_today
from readablestem.web.sandbox_status import SandboxStatus
from readablestem.web.spend import DbSpendGuard
from readablestem.web.uploads import UploadGate
from readablestem.web.view_pictures import Holder, Rights
from readablestem.web.worker import ClientFactory, Converter, Workers

CSRF_FIELD = "csrf_token"
SESSION_USER = "uid"
SESSION_VERSION = "sv"  # users.session_version when the session was signed in
SESSION_VERIFIED = "ev"  # this sign-in proved the account's own address (shares need it)
SESSION_CSRF = "csrf"
PRINTED_CSRF = "printed_csrf"  # `request.state`: this answer's masked token
SESSION_FLASH = "flash"
NOTICE_NOTES = "notice_notes"  # `request.state`: sentences for the next notice, said once

logger = logging.getLogger(__name__)

JOB_ID = re.compile(r"^[0-9a-f]{32}$")
ELEMENT_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


@dataclass
class FixedPages:
    """Pages that are the same for every signed-out visitor until the server restarts, made by the
    first request for each and kept (`/demo`, and `pages.public_page` with `fixed`)."""

    pages: dict[str, bytes] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


@dataclass
class AppContext:
    settings: Settings
    engine: Engine
    factory: sessionmaker[Session]
    templates: Jinja2Templates
    converter: Converter
    client_factory: ClientFactory
    guard: DbSpendGuard
    # Who may see a picture of a student page, in its address (`web.view_pictures`).
    picture_rights: Rights
    oauth: Any | None = None  # Authlib registry when Google or Microsoft sign-in is set up
    worker: Workers | None = None
    # Below this much headroom under the daily cap, new uploads are turned away and the
    # worker claims nothing: not even the largest single model call would fit
    # (`spend.largest_reservation_usd`).
    min_headroom_usd: float = 0.0
    # Uploads in progress (total and per user); `create_app` sizes it from settings.
    uploads: UploadGate = field(default_factory=lambda: UploadGate(limit=3))
    # Attempts per address and person on sign-in, upload and cron (`web.abuse`).
    limiter: RateLimiter = field(default_factory=RateLimiter)
    # The last sandbox probe of this process (`web.sandbox_status`): LaTeX source needs a PASS.
    sandbox: SandboxStatus = field(default_factory=SandboxStatus)
    fixed_pages: FixedPages = field(default_factory=FixedPages)

    def provider_health(self) -> ProviderHealth:
        """The model provider as the worker's recent requests saw it (this process's own
        memory: the workers are threads here)."""
        return HEALTH

    def record_provider_call(self, call: ModelCall) -> None:
        """A model request made in this (web) process ended: a reread. `HEALTH` is the
        very memory the status page reads."""
        HEALTH.record(call)

    @property
    def dev_login_enabled(self) -> bool:
        return self.settings.dev_login_enabled and dev_only.available(self.settings)

    @property
    def latex_source_on(self) -> bool:
        """The pages offer LaTeX source (.tex, a project zip): the flag is on and the sandbox
        passed, or its probe still runs and an upload waits for it."""
        return self.settings.feature_latex_source and self.sandbox.offers_source()

    @property
    def word_source_on(self) -> bool:
        """A `.docx` is read from the file itself and kept as uploaded (`routes.jobs._place_word`):
        the flag is on, pandoc is installed and the sandbox passed or is still being probed."""
        return (
            self.settings.feature_word_source
            and bool(pandoc_step.installed())
            and self.sandbox.offers_source()
        )

    def wake_worker(self) -> None:
        """A job was queued: the workers look for it now, not at their next poll."""
        if self.worker is not None:
            self.worker.wake()

    def accepted_types(self, *, revision: bool = False) -> office_convert.AcceptedTypes:
        """What this installation takes, worded once (`office_convert.accepted_types`): the Office
        kinds LibreOffice converts, and a Word file when it is read from the file itself
        (`word_source_on`). `revision`: a revised version takes no LaTeX source, and its Word file
        is not read from the file itself (`routes.jobs._place_word`)."""
        kinds = office_convert.input_kinds(self.settings)
        if self.word_source_on and not revision and "docx" not in kinds:
            kinds = ("docx", *kinds)
        return office_convert.accepted_types(
            kinds,
            self.latex_source_on and not revision,
            image_pages=self.settings.feature_image_pages,
        )

    @property
    def model_vendor(self) -> str:
        """The company that gets pictures of equations and figures, from the same list the
        privacy page is written from (`web.recipients`)."""
        return recipients.model_vendor(self.settings)

    def sign_in_client(self, name: str) -> Any | None:
        """The Authlib client "google" or "microsoft", or None when it is not set up."""
        return None if self.oauth is None else self.oauth.create_client(name)


def get_ctx(request: Request) -> AppContext:
    return request.app.state.ctx


@dataclass(frozen=True)
class CurrentUser:
    id: str
    email: str
    name: str | None
    is_admin: bool
    # "invited" or "open" (`web.access`): which daily limits and spend pool apply.
    access_tier: str = "invited"
    # This session's sign-in proved the address above: Google said it was verified, or the
    # Microsoft directory did (`xms_edov`). Only then does a share naming it apply
    # (`web.shares`): `preferred_username` and the email-link sign-in do not count.
    email_verified: bool = False


class PageError(Exception):
    """Render an error page (status, title, message) instead of the normal response."""

    def __init__(
        self,
        status_code: int,
        title: str,
        message: str,
        *,
        template: str = "error.html",
        context: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(title)
        self.status_code = status_code
        self.title = title
        self.message = message
        self.template = template
        self.context = context or {}
        self.headers = headers


class LoginRequired(Exception):
    """No signed-in, allowed user: browsers are sent to the sign-in page."""


class CsrfFailed(Exception):
    pass


# --------------------------------------------------------------------------- user


def current_user(request: Request) -> CurrentUser | None:
    """The signed-in user, if they are still allowed (`users.is_allowed`, checked on every
    request, so removing or blocking someone takes effect immediately) and the session is
    not older than their last sign-out (`users.session_version`), so a copied cookie stops
    working when its owner signs out."""
    if hasattr(request.state, "user"):
        return request.state.user
    user: CurrentUser | None = None
    uid = request.session.get(SESSION_USER)
    # Sessions signed in before the version existed carry none: version 0, still valid.
    version = request.session.get(SESSION_VERSION, 0)
    if isinstance(uid, str):
        verified = request.session.get(SESSION_VERIFIED) is True
        with session_scope(get_ctx(request).factory) as session:
            user = user_of(session, Holder(uid, version, verified))
        if user is None:  # deleted, removed from the allowlist, blocked or signed out since
            request.session.pop(SESSION_USER, None)
    request.state.user = user
    return user


def user_of(session: Session, holder: Holder) -> CurrentUser | None:
    """The person of a session (`current_user`), or None when it no longer stands for them."""
    row = session.scalar(select(User).where(User.id == holder.user_id, User.is_allowed.is_(True)))
    if row is None or row.session_version != holder.session_version:
        return None
    return CurrentUser(
        id=row.id,
        email=row.email,
        name=row.name,
        is_admin=row.is_admin,
        access_tier=row.access_tier,
        email_verified=holder.email_verified,
    )


def picture_right(request: Request, job_id: str, user: CurrentUser) -> str:
    """The right to the pictures of `job_id` for `user`, whose request this is."""
    holder = Holder(user.id, request.session.get(SESSION_VERSION, 0), user.email_verified)
    return get_ctx(request).picture_rights.give(job_id, holder)


def require_user(request: Request) -> CurrentUser:
    user = current_user(request)
    if user is None:
        raise LoginRequired()
    return user


def require_admin(request: Request) -> CurrentUser:
    user = require_user(request)
    if not user.is_admin:
        raise PageError(403, "Admins only", "This page is only for the people who run the beta.")
    return user


UserDep = Annotated[CurrentUser, Depends(require_user)]
AdminDep = Annotated[CurrentUser, Depends(require_admin)]


def start_session(
    request: Request, user_id: str, session_version: int = 0, email_verified: bool = False
) -> None:
    """Rotate the session on sign-in (drops any pre-login state, issues a new CSRF token)."""
    request.session.clear()
    request.session[SESSION_USER] = user_id
    request.session[SESSION_VERSION] = session_version
    request.session[SESSION_VERIFIED] = email_verified
    request.session[SESSION_CSRF] = secrets.token_urlsafe(32)
    if hasattr(request.state, "user"):  # drop the cached anonymous lookup
        del request.state.user


# --------------------------------------------------------------------------- CSRF


def session_secret(request: Request) -> str:
    """The session's CSRF secret, made when it is first needed. A page prints `csrf_token`,
    never this."""
    token = request.session.get(SESSION_CSRF)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        request.session[SESSION_CSRF] = token
    return token


def csrf_token(request: Request) -> str:
    """The token a form carries: the session's secret under a mask made for this answer, so
    no two answers print the same one. A token that stayed the same could be guessed from the
    sizes of compressed answers (BREACH), and the hosting edge compresses every page."""
    secret = session_secret(request).encode()
    printed = getattr(request.state, PRINTED_CSRF, None)
    if printed is None:
        mask = secrets.token_bytes(len(secret))
        printed = base64.urlsafe_b64encode(mask + _xor(secret, mask)).decode()
        setattr(request.state, PRINTED_CSRF, printed)
    return printed


def _xor(data: bytes, mask: bytes) -> bytes:
    return bytes(a ^ b for a, b in zip(data, mask, strict=True))


class LazyCsrfToken:
    """The page's CSRF token, made only when a template prints it. A page with no form never
    asks, so it makes no session and sets no cookie (the second cookie of the site is the
    time zone's)."""

    def __init__(self, request: Request) -> None:
        self._request = request

    def __str__(self) -> str:
        return csrf_token(self._request)


def csrf_valid(request: Request, submitted: object) -> bool:
    expected = request.session.get(SESSION_CSRF)
    if not isinstance(expected, str) or not expected or not isinstance(submitted, str):
        return False
    # A form drawn by 0.5.41 or before carries the secret itself: remove after 2027-01-31.
    if hmac.compare_digest(expected.encode(), submitted.encode()):
        return True
    try:
        sent = base64.urlsafe_b64decode(submitted.encode())
    except ValueError:
        return False
    half = len(sent) // 2
    if len(sent) != 2 * half:
        return False
    return hmac.compare_digest(expected.encode(), _xor(sent[half:], sent[:half]))


async def require_csrf(request: Request) -> None:
    """Dependency for every state-changing POST that uses a normal form body."""
    form = await request.form()
    if not csrf_valid(request, form.get(CSRF_FIELD)):
        raise CsrfFailed()


# --------------------------------------------------------------------------- spend


def pages_covered(ctx: AppContext, session: Session, user: CurrentUser) -> int | None:
    """About how many ordinary pages what is left of a new account's share of today's money pays
    for (None: an account with no share of its own). Shown before the page limit wherever the app
    states one."""
    if user.access_tier != "open":
        return None
    share = ctx.settings.open_tier_user_daily_spend_cap_usd
    left = share - spent_today(session, user.id, utc_today())
    return _pages_for(ctx, left, spend_limits.TYPICAL_PAGE_USD)


def conversions_closed(
    ctx: AppContext, user: CurrentUser, held: Session | None = None
) -> str | None:
    """Why no new conversion can start for `user` today, or None while one can: "daily"
    (the day's spend cap is used up: for everybody) or "open" (the pool for new accounts
    is, and the day's cap is not: only for open-tier accounts, `web.spend`) or "person" (this
    new account has used its own share of the pool). `held`: the session the caller has open, if
    it has one (`db.read_scope`)."""
    snapshot = ctx.guard.snapshot(held)
    headroom = ctx.min_headroom_usd
    if snapshot.remaining_usd is not None and snapshot.remaining_usd <= headroom:
        return "daily"
    pool_left = snapshot.open_remaining_usd
    if user.access_tier == "open" and pool_left is not None and pool_left <= headroom:
        return "open"
    if user.access_tier == "open" and ctx.guard.used_share(user.id, headroom, held):
        return "person"
    return None


def _pages_for(ctx: AppContext, usd: float, page_usd: float) -> int:
    """How many pages at `page_usd` each `usd` of a new account's share pays for. Reading stops
    when less than one call's worth is left; the second look adds its own part to each page."""
    second = spend_limits.SECOND_LOOK_USD_PER_PAGE if ctx.settings.feature_second_look else 0.0
    return int(max(0.0, usd - ctx.min_headroom_usd) / (page_usd + second))


def open_allowance(ctx: AppContext) -> dict[str, Any]:
    """About how many pages a new account's daily share pays for (`_new_account_pages.html`): it
    runs out long before the page limit. None without such a share."""
    share = ctx.settings.open_tier_user_daily_spend_cap_usd
    if share is None:
        return {"open_user_pages": None, "open_user_dense_pages": None}
    return {
        "open_user_pages": _pages_for(ctx, share, spend_limits.TYPICAL_PAGE_USD),
        "open_user_dense_pages": _pages_for(ctx, share, spend_limits.DENSE_PAGE_USD[1]),
    }


# --------------------------------------------------------------------------- rate limits


def enforce(
    request: Request, rule_name: str, key: str | None = None, *, limit: int | None = None
) -> None:
    """Count one attempt against `rule_name` (for this address, or `key`); 429 page when
    the allowance is used up. `limit`: this key's allowance when it is not the rule's own (a
    tier's, `access.uploads_per_window`). Logs the rule name only, never the address."""
    ctx = get_ctx(request)
    if not ctx.settings.rate_limits_enabled:
        return
    key = key or client_ip(request, ctx.settings.trusted_proxy_hops)
    wait = ctx.limiter.check(rule_name, key, limit)
    if wait is None:
        return
    log_event(logger, "rate_limited", logging.WARNING, rule=rule_name)
    again = retry_after(wait)  # the wait the limiter knows, said and sent as one number
    title, what, context = REFUSAL_WORDS.get(
        rule_name, ("Too many attempts", "There have been too many attempts.", {})
    )
    rule = ctx.limiter.rules[rule_name]
    what = what.format(limit=rule.limit if limit is None else limit, minutes=rule.window_s // 60)
    raise PageError(
        429,
        title,
        f"{what} Try again {again.words}. Nothing was changed.",
        context=context,
        headers={"Retry-After": again.header},
    )


def give_back(request: Request, rule_name: str, key: str, count: int = 1) -> None:
    """Take `count` attempts back from `rule_name` for `key`: a request that was refused
    used none of the allowance of a rule that counts accepted work only."""
    ctx = get_ctx(request)
    if ctx.settings.rate_limits_enabled and count > 0:
        ctx.limiter.give_back(rule_name, key, count)


# What each limited action says when its allowance is used up, so a person knows which one
# they hit and when it clears. The sign-in rules link back to /login.
_SIGN_IN_BACK = {"back_href": "/login", "back_label": "Back to sign-in"}
_SIGN_IN_LIMITED = (
    "Too many sign-in attempts",
    "There have been several sign-in attempts from this network.",
    _SIGN_IN_BACK,
)
REFUSAL_WORDS: dict[str, tuple[str, str, dict[str, Any]]] = {
    "login_google": _SIGN_IN_LIMITED,
    "login_microsoft": _SIGN_IN_LIMITED,
    "login_dev": _SIGN_IN_LIMITED,
    "callback": _SIGN_IN_LIMITED,
    "signup": (
        "Too many new accounts",
        "This network has made several new accounts in the last hour. An existing account "
        "can still sign in.",
        _SIGN_IN_BACK,
    ),
    # The rule and its numbers: `{limit}` and `{minutes}` are the person's own (`enforce`).
    "upload_user": (
        "Too many uploads",
        "Each account can upload {limit} files every {minutes} minutes, and this account has "
        "reached that. Files already uploaded keep converting.",
        {},
    ),
    "zip_user": (
        "Too many zip downloads",
        "Several zip files of your documents were made in the last few minutes.",
        {},
    ),
    "report": (
        "Too many reports",
        "Several reports were sent from this account in the last few minutes.",
        {},
    ),
}


def limited(rule_name: str) -> Any:
    """A route dependency: `dependencies=[limited("login")]` counts the call per address."""

    def dependency(request: Request) -> None:
        enforce(request, rule_name)

    return Depends(dependency)


# --------------------------------------------------------------------------- flash


def flash(
    request: Request,
    message: str,
    *,
    element_id: str | None = None,
    undo: bool = True,
    edit: bool = False,
    kind: Literal["info", "success", "warning"] = "info",
) -> None:
    """One-time notice for the next page. Content-free: it lives in the session cookie.
    `kind` is what the notice says (`components/notices.html`): `success` for something saved
    or done, `warning` for a refusal or something that was left as it was and needs a look,
    `info` for anything else (a thank-you, a repeat that changed nothing).
    `undo` False: the notice is not about a review write, so the review screen offers no
    Undo under it (Undo would take back the write before, which the notice is not about).
    `edit`: the write was a change to a page, not a decision, so the notice does not speak of
    decisions and its Undo is "Undo this change"."""
    items = list(request.session.get(SESSION_FLASH, []))
    # An action that restarted the deletion clock says the new time in its first notice
    # (`say_also`, web/retention.py).
    message = " ".join([message, *getattr(request.state, NOTICE_NOTES, [])])
    setattr(request.state, NOTICE_NOTES, [])
    entry: dict[str, Any] = {"message": message, "element_id": element_id}
    if not undo:
        entry["undo"] = False
    if edit:
        entry["edit"] = True
    if kind != "info":
        entry["kind"] = kind
    items.append(entry)
    request.session[SESSION_FLASH] = items[-5:]


def say_also(request: Request, note: str) -> None:
    """Hand a sentence to the notice this request flashes next: the new deletion time
    (`retention.restart_clock_and_say`), a statement the change took back. A download has no
    notice, so its sentence is never used."""
    if note:
        setattr(request.state, NOTICE_NOTES, [*getattr(request.state, NOTICE_NOTES, []), note])


def pop_flash(request: Request) -> list[dict[str, Any]]:
    items = request.session.pop(SESSION_FLASH, [])
    return items if isinstance(items, list) else []


# --------------------------------------------------------------------------- section

# Which part of the site a path belongs to, for the navigation's and the footer's current-page
# mark (`aria-current="page"` in `base.html`). A path belongs to the longest prefix here that it
# equals or continues after a "/"; a path in no section marks nothing. Pages inside a document
# (its page, review, share, Listen, record, draft, an upload) are "My documents".
SECTIONS: dict[str, str] = {
    "/": "home",
    "/app": "app",
    "/jobs": "app",
    "/uploads": "app",
    "/courses": "courses",
    "/account": "account",
    "/admin": "admin",
    "/demo": "demo",
    "/help": "help",
    "/help/review": "help-review",
    "/help/latex": "help-latex",
    "/help/posting": "posting",
    "/status": "status",
    "/privacy": "privacy",
    "/terms": "terms",
    "/limits": "limits",
    "/pricing": "pricing",
    "/security": "security",
    "/for-accessibility-offices": "offices",
    seo.GUIDES_INDEX: "guides",
    seo.ADA_GUIDE: "guide-ada",
    seo.COMPARE_GUIDE: "guide-compare",
    "/style": "style",
}


def current_section(path: str) -> str:
    """The section of the site `path` belongs to ("" when it belongs to none)."""
    if path == "/":
        return SECTIONS["/"]
    best = ""
    for prefix in SECTIONS:
        if prefix != "/" and (path == prefix or path.startswith(prefix + "/")):
            best = max(best, prefix, key=len)
    return SECTIONS.get(best, "")


# --------------------------------------------------------------------------- render


def render(
    request: Request,
    template: str,
    context: dict[str, Any] | None = None,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> Response:
    ctx = get_ctx(request)
    base: dict[str, Any] = {
        "user": current_user(request),
        "active": current_section(request.url.path),  # the nav's and footer's current page
        "csrf_token": LazyCsrfToken(request),
        "csrf_field": CSRF_FIELD,
        "flash": pop_flash(request),
        "source_url": ctx.settings.source_url,
        "contact_email": ctx.settings.contact_email,
        "feedback_url": ctx.settings.feedback_url,  # the footer's Feedback link
        # "Report this item" on a review card and the stopped document's report link: the
        # app's own form, with the job and item ids.
        "report_url": report_item.item_url,
        "report_job_url": report_item.job_url,
        "google_login": ctx.sign_in_client("google") is not None,
        "microsoft_login": ctx.sign_in_client("microsoft") is not None,
        "dev_login": ctx.dev_login_enabled,
        # The methods in words, from one place (`web.signin_words`).
        "sign_in_words": signin_words.sign_in_words(
            google=ctx.sign_in_client("google") is not None,
            microsoft=ctx.sign_in_client("microsoft") is not None,
        ),
        # One statement of what is accepted, and who receives the pictures (the upload form,
        # the landing page, /limits and the guides read these).
        "accepted": ctx.accepted_types(),
        "accepted_revision": ctx.accepted_types(revision=True),
        "model_vendor": ctx.model_vendor,
        # What is sent to the model, from one list (web/recipients.py `sent_material`): the
        # vendor line, the upload form's scanned-pages box and the deletion notes read it.
        **recipients.material_context(ctx.settings),
        "recipients": recipients.recipients(ctx.settings),
        "max_upload_mb": ctx.settings.max_upload_mb,
        "max_pages": ctx.settings.max_pages_per_job,
        # The two sizes an upload is held to, each with one name (`web.uploads`).
        "one_document": uploads.one_document(ctx.settings),
        "one_file": uploads.one_file(ctx.settings),
        # What a LaTeX project zip may be, and how many characters of LaTeX count as a page.
        "project_zip": uploads.zip_limits(),
        **uploads.latex_limits(),
        "chars_per_page": f"{source_intake.CHARS_PER_PAGE:,}",
        "retention_hours": ctx.settings.retention_hours,
        "week_days": retention.WEEK_DAYS,
        # How many documents a bulk-accept page lists, and the span the status page counts.
        "bulk_page_size": bulk_accept.PAGE_SIZE,
        "provider_window_minutes": int(provider_health.WINDOW_S // 60),
        "retention_rules": retention.rules_line(ctx.settings),
        "opt_in_days": ctx.settings.opt_in_retention_days,
        # Sign-up mode and the limits of the open tier, for the pages whose words differ
        # (docs/web.md "Sign-up modes").
        "signup_open": ctx.settings.signup_open,
        "open_page_quota": ctx.settings.open_tier_daily_page_quota,
        **open_allowance(ctx),
        "open_rereads": ctx.settings.open_tier_daily_rereads,
        # Search engines: only the public pages are indexed (web.seo).
        "indexable": seo.is_indexable(request.url.path),
        # Signed-in pages (everything that is not a public page) get the compact footer.
        "compact_footer": current_user(request) is not None
        and not seo.is_indexable(request.url.path),
    }
    return ctx.templates.TemplateResponse(
        request, template, base | (context or {}), status_code=status_code, headers=headers
    )


async def form_fields(request: Request) -> frozenset[str]:
    """The names of the fields a form sent, an empty one included. FastAPI gives a field sent
    empty its default (None), as if it was not sent; a route where an emptied box means
    "remove it" (a figure's long description, a table's cell) asks this which it was."""
    return frozenset((await request.form()).keys())


SentFields = Annotated[frozenset[str], Depends(form_fields)]
