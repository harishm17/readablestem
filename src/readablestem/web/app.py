"""The FastAPI application: `create_app(settings=None, *, converter=None, client_factory=None)`.

Server-rendered Jinja pages (autoescape on) that work without JavaScript; htmx (vendored,
same-origin) only adds live status updates. One process serves the pages and, when
RUN_WORKER is on, runs the background worker threads (`web.worker.Workers`, started and stopped
with the app's lifespan).

Run locally: `readablestem serve --reload` (see docs/web.md).
"""

from __future__ import annotations

import functools
import gc
import logging
import re
import secrets
from collections.abc import AsyncGenerator, Callable, Iterable
from contextlib import asynccontextmanager
from datetime import datetime
from html import escape as html_escape
from pathlib import Path
from typing import Any

import itsdangerous
import jinja2
from fastapi import APIRouter, FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from itsdangerous.exc import BadSignature
from jinja2 import pass_context
from jinja2.runtime import Context
from markupsafe import Markup
from pydantic import ValidationError
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as SATimeoutError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import HTMLResponse
from starlette.routing import BaseRoute, Mount
from starlette.types import ASGIApp, Receive, Scope, Send

from readablestem.config import ConfigError, Settings, get_settings
from readablestem.core import sandbox
from readablestem.core.types import DocumentResult
from readablestem.observability.logging import RequestLoggingMiddleware, configure_logging
from readablestem.ops.launch import launch_blockers
from readablestem.pipeline import checked_words, language
from readablestem.web import (
    dev_only,
    forms,
    output,
    poll,
    probe_child,
    seo,
    strings,
    warm,
)
from readablestem.web.assets import CachedStaticFiles, static_url
from readablestem.web.auth import make_oauth, seed_admins
from readablestem.web.auth import router as auth_router
from readablestem.web.bundle import limit as zip_limit
from readablestem.web.database import prepare_database
from readablestem.web.dates import format_day, format_when, time_tag
from readablestem.web.db import make_engine, make_sessionmaker
from readablestem.web.deps import (
    SESSION_FLASH,
    SESSION_USER,
    AppContext,
    CsrfFailed,
    LoginRequired,
    PageError,
    current_section,
    current_user,
    render,
)
from readablestem.web.exam import EXAM_WORDS, NAME_WORDS
from readablestem.web.exam import word_in as exam_word_in
from readablestem.web.health import stop_worker_on_sigterm
from readablestem.web.listen import speakable
from readablestem.web.logsafe import log_event, log_exception
from readablestem.web.outcome import NEWER_VERSION
from readablestem.web.quota import allowance_phrase, pages_today
from readablestem.web.reread import SHARED_NOTE as REREAD_SHARED_NOTE
from readablestem.web.return_to import (
    about_question,
    build_pages,
    form_link,
    remember_return,
    signed_out_htmx,
    signed_out_page,
)
from readablestem.web.routes import (
    account,
    admin,
    batch,
    bundle,
    courses,
    demo_compare,
    dev,
    discovery,
    edits,
    exports,
    feedback,
    files,
    job_settings,
    jobs,
    listen,
    pages,
    parts,
    record,
    reports,
    review,
    sample,
    sharing,
    split,
    uploads,
)
from readablestem.web.sandbox_status import run_probe
from readablestem.web.security import (
    CompressionMiddleware,
    OneProtocolMiddleware,
    RequestSizeLimitMiddleware,
    SafeErrorMiddleware,
    SecurityHeadersMiddleware,
)
from readablestem.web.seo import CrawlerRequestsMiddleware
from readablestem.web.spend import DbSpendGuard, conversion_headroom_usd
from readablestem.web.uploads import FORM_OVERHEAD_BYTES, UploadGate, checks_at_once
from readablestem.web.view_pictures import Rights
from readablestem.web.worker import (
    ClientFactory,
    Converter,
    Worker,
    Workers,
    default_client_factory,
    default_converter,
)

logger = logging.getLogger(__name__)

WEB_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = WEB_DIR / "templates"
STATIC_DIR = WEB_DIR / "static"

SESSION_COOKIE = "readablestem_session"
# In production the cookie is named with the __Host- prefix: browsers then refuse it unless it
# is Secure, has Path=/ and no Domain, so a sibling subdomain cannot plant or replace it.
HOST_PREFIX = "__Host-"
SESSION_MAX_AGE_S = 7 * 24 * 60 * 60
MIN_SESSION_SECRET_CHARS = 32

WORKER_STOP_S = 3.0


def _no_op() -> None:
    return None


ERROR_TEXT = {
    400: ("Something was wrong with that request", "Please go back and try again."),
    401: ("Please sign in", "Sign in to continue."),
    403: ("Not allowed", "You do not have access to this page."),
    404: ("Page not found", "There is nothing at this address. Check the link."),
    405: ("Not allowed", "That action is not available at this address."),
    413: ("Request too large", "That request was larger than this page accepts."),
    500: (
        "Something went wrong",
        "The error has been recorded without any of your document's content. Please try again "
        "in a moment.",
    ),
    502: ("Not available right now", "The service is restarting. Please try again in a minute."),
    503: (
        "Not available right now",
        "The service is busy or restarting. Please try again in a minute or two.",
    ),
    504: ("That took too long", "The request timed out. Please try again."),
}


# --------------------------------------------------------------------------- templates


def _utc_text(value: datetime | None) -> str:
    return format_when(value, "short")


def _allowance(
    used: int, total: int | None, unit: str, resets_at: datetime | None = None
) -> Markup:
    """`quota.allowance_phrase` for a template: the reset is written as a `<time>`."""
    return Markup(allowance_phrase(used, total, unit, _utc(resets_at) if resets_at else None))


@pass_context
def _pages_today(
    context: Context, covered: int | None, quota: int | None, left: int | None, resets_at: datetime
) -> str:
    """`quota.pages_today` for a template: the reset is written as a `<time>`, and the rule is the
    page's own (`pages_rule`, `deps.render`)."""
    return pages_today(covered, quota, left, _utc(resets_at), context["pages_rule"])


def _speakable(text: str | None) -> str:
    """A spoken reading to show, or "" when the text is not one (LaTeX that stood in for a
    reading must never be presented as what a person hears). One rule, in `web.listen`,
    shared with the listening transcript."""
    return speakable(text)


def _utc(value: datetime | None) -> Markup:
    """The `utc` template filter: a time for the page body as a `<time>` (`web.dates`)
    (UX review MF16)."""
    return time_tag(value)


def _utc_short(value: datetime | None) -> Markup:
    """The `utc_short` filter: the day and time alone, for a table column (`web.dates`)."""
    return time_tag(value, form="short")


_BREAK_AFTER = re.compile(r"([@._-])")


def _breakable(text: str | None) -> Markup:
    """A long value (an address, a file name) with places it may wrap, after the characters
    @ . _ and -, so it never breaks in the middle of a word."""
    return Markup(_BREAK_AFTER.sub(r"\1<wbr>", str(Markup.escape(text or ""))))


def _attrs(values: dict[str, object]) -> Markup:
    """The `attrs` template filter: a dict as HTML attributes, each with a space before it.
    `True` writes the bare name (`novalidate`, `autofocus`: jinja's `xmlattr` writes
    `autofocus="True"`, which is not a valid boolean attribute); `None` and `False` leave the
    attribute out."""
    return Markup("").join(
        Markup(" {}").format(name) if value is True else Markup(' {}="{}"').format(name, value)
        for name, value in values.items()
        if value is not None and value is not False
    )


def _usd(value: float | None) -> str:
    return f"${(value or 0):.4f}" if (value or 0) < 0.01 else f"${(value or 0):.2f}"


def make_templates(site_url: str = "") -> Jinja2Templates:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(TEMPLATES_DIR),
        autoescape=True,  # every template, whatever its extension
        undefined=jinja2.StrictUndefined,  # a missing variable is a bug, not a blank
        trim_blocks=True,
        lstrip_blocks=True,
        bytecode_cache=warm.CompiledTemplates(),
    )
    env.filters["utc"] = _utc
    env.filters["utc_short"] = _utc_short
    env.filters["day"] = format_day
    env.globals["zip_limit"] = zip_limit  # ty: ignore[invalid-assignment]
    env.globals["allowance"] = _allowance  # ty: ignore[invalid-assignment]
    env.globals["pages_today"] = _pages_today  # ty: ignore[invalid-assignment]
    env.globals["strings"] = strings  # ty: ignore[invalid-assignment]
    # Beside a button that starts a model read, for a person the document was shared with.
    env.globals["REREAD_SHARED_NOTE"] = REREAD_SHARED_NOTE  # ty: ignore[invalid-assignment]
    env.filters["utc_text"] = _utc_text
    env.filters["breakable"] = _breakable
    env.filters["attrs"] = _attrs
    env.filters["usd"] = _usd
    env.filters["speakable"] = _speakable
    # /static/app.<hash>.css, cached for a year (jinja2 types `globals` as its own defaults)
    env.globals["poll_trigger"] = poll.TRIGGER  # ty: ignore[invalid-assignment]
    env.globals["static_url"] = static_url  # ty: ignore[invalid-assignment]
    # Absolute address for link previews (og:image and og:url must be absolute); empty in
    # tests, where the tags fall back to relative addresses.
    env.globals["site_url"] = site_url.rstrip("/")  # ty: ignore[invalid-assignment]
    # Every sentence about what was converted, checked or reviewed (SW7): templates print
    # these, read from a `pipeline.checked.CheckedSummary`, and compose none of their own.
    env.globals["checked_words"] = checked_words  # ty: ignore[invalid-assignment]
    # The upload form's "Language of the document" choices: the same tags and names as the job
    # page's language control, by name.
    env.globals["language_options"] = sorted(  # ty: ignore[invalid-assignment]
        language.LANGUAGE_NAMES.items(), key=lambda item: item[1]
    )
    # The exam choice's words (web/exam.py), the same on every page that says it.
    env.globals["exam_words"] = EXAM_WORDS  # ty: ignore[invalid-assignment]
    # The exam word a document's title or file name holds, for the job page's hint.
    env.globals["exam_word"] = exam_word_in  # ty: ignore[invalid-assignment]
    env.globals["exam_name_words"] = NAME_WORDS  # ty: ignore[invalid-assignment]
    # Structured data for the public pages (web.seo), with the same absolute address.
    env.globals["json_ld"] = functools.partial(  # ty: ignore[invalid-assignment]
        seo.page_json_ld, site_url.rstrip("/")
    )
    # The LaTeX classes and packages refused at upload by name (`source.support`), so the
    # upload help and /limits name what is not taken from the same lists the check uses.
    from readablestem.source.support import SUPPORT

    env.globals["refused_classes"] = ", ".join(sorted(SUPPORT.classes.refused))  # ty: ignore[invalid-assignment]
    env.globals["refused_packages"] = ", ".join(sorted(SUPPORT.packages.refused))  # ty: ignore[invalid-assignment]
    # The one submit rule (SW43): the `form(key)` macro looks its key up, mints a request
    # token per drawn form and writes the busy label (`web.forms`).
    env.globals["form_row"] = forms.form_row  # ty: ignore[invalid-assignment]
    env.globals["mark_of"] = forms.mark_of  # ty: ignore[invalid-assignment]
    env.globals["mint_request_token"] = forms.mint_token  # ty: ignore[invalid-assignment]
    env.globals["busy_label"] = forms.busy_label  # ty: ignore[invalid-assignment]
    env.globals["request_token_field"] = forms.REQUEST_TOKEN_FIELD  # ty: ignore[invalid-assignment]
    return Jinja2Templates(env=env)


# --------------------------------------------------------------------------- errors


def _error_page(
    request: Request,
    status: int,
    title: str,
    message: str,
    back_href: str | None = None,
    back_label: str | None = None,
) -> Response:
    context = {"title": title, "message": message, "status": status, "job_id": None}
    context |= {"back_href": back_href, "back_label": back_label}
    return render(request, "error.html", context, status_code=status)


def _on_page_error(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, PageError)
    if _is_htmx(request):  # e.g. the job was deleted in another tab: reload to show why
        return Response(status_code=exc.status_code, headers={"HX-Refresh": "true"})
    context: dict[str, Any] = {"title": exc.title, "message": exc.message, "job_id": None}
    context |= {"status": exc.status_code} | exc.context
    return render(request, exc.template, context, status_code=exc.status_code, headers=exc.headers)


def _on_unreadable(request: Request, exc: Exception) -> Response:
    """A stored result holds a value this version does not know (an element kind, a page route):
    a newer release stored it and the tool was rolled back. The routes that need the result (the
    review, the settings, the record) say so and lead back to the document's page, which serves
    the stored file. Any other model that does not validate is a fault, as before."""
    assert isinstance(exc, ValidationError)
    if exc.title != DocumentResult.__name__:
        raise exc
    log_event(logger, "stored_result_unreadable", route=route_of(request))
    context = {"job_id": request.path_params.get("job_id")}
    said = PageError(409, "Converted by a newer version", NEWER_VERSION, context=context)
    return _on_page_error(request, said)


def _is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def _on_login_required(request: Request, exc: Exception) -> Response:
    if _is_htmx(request):  # a background poll: the whole page goes, and comes back after
        return signed_out_htmx(request)
    # Signing in comes back to the page, or to the decision posted (web.return_to).
    if request.method in {"GET", "HEAD"}:
        remember_return(request)
        return RedirectResponse("/login", status_code=303)
    return signed_out_page(request, status_code=401)


def _on_draft_confirm(request: Request, exc: Exception) -> Response:
    """A draft asked for without the draft page's confirm (`web.output.check`): the page asks
    first, so a typed or bookmarked address cannot skip the question."""
    assert isinstance(exc, output.DraftConfirm)
    return RedirectResponse(exc.url, status_code=303)


def _on_csrf_failed(request: Request, exc: Exception) -> Response:
    log_event(logger, "csrf_rejected", logging.WARNING)
    if current_user(request) is None:  # the session ended and took the form's token with it
        return signed_out_page(request, status_code=403)
    back, label = form_link(request), None
    message = "For your security, forms stop working when you sign in again or after a while. "
    if back is None:
        message += "Go back, reload the page and try again."
    elif about_question(request):
        message += "Go back to the question and choose again."
    else:
        message += "Go back to the page and try again."
        label = "Back to the page"
    return _error_page(
        request, 403, "This form has expired", message, back_href=back, back_label=label
    )


# How the parts of an address that `error.html` and `base.html` look at begin. With the section
# (`current_section`) they are all a signed-out visitor's error page takes from the address.
_PARTS_READ = ("/courses", "/jobs", "/uploads", "/app/batch", "/login", "/dev-login")


def _shared_page_key(request: Request, status: int) -> tuple[int, str, str] | None:
    """What a signed-out visitor's error page depends on; None when the page is this visitor's
    own (someone signed in, a notice waiting to be shown) or prints its address."""
    path, session = request.url.path, request.session
    if SESSION_USER in session or SESSION_FLASH in session or seo.is_indexable(path):
        return None
    part = next((part for part in _PARTS_READ if path.startswith(part)), "")
    return status, current_section(path), part


async def _on_http_error(request: Request, exc: Exception) -> Response:
    """Mostly the 404s of scanners, up to 2,000 a minute. The page is the same for every
    signed-out visitor, so it is drawn once for each kind of address (`_shared_page_key`: some
    tens at most, however many addresses are asked for) and sent from here, without one of the
    threads that make the real pages."""
    assert isinstance(exc, StarletteHTTPException)
    status = exc.status_code
    kept: dict[tuple[int, str, str], bytes] = request.app.state.error_pages
    key = _shared_page_key(request, status)
    if key in kept:
        return HTMLResponse(kept[key], status_code=status)
    title, message = ERROR_TEXT.get(status, ("Something went wrong", "Please try again."))
    response = await run_in_threadpool(_error_page, request, status, title, message)
    if key is not None:
        kept[key] = bytes(response.body)
    return response


def _on_validation_error(request: Request, exc: Exception) -> Response:
    # FastAPI's default echoes the submitted values back; they may be document text.
    return _error_page(request, 400, *ERROR_TEXT[400])


def _static_error_page(
    name: str, status: int, contact_email: str | None, headers: dict[str, str] | None = None
) -> Response:
    """One of the fixed pages (500.html, 503.html), read as it is: they answer when the normal
    pages cannot, so no template is rendered and nothing is looked up. The only fill-in is
    the support link, from the settings."""
    html = (TEMPLATES_DIR / name).read_text(encoding="utf-8")
    support = (
        f'<li><a href="mailto:{html_escape(contact_email, quote=True)}">Email for help</a></li>'
        if contact_email
        else ""
    )
    return HTMLResponse(
        html.replace("<!--support-->", support), status_code=status, headers=headers
    )


def _plain_500_page_for(contact_email: str | None) -> Callable[[], Response]:
    return lambda: _static_error_page("500.html", 500, contact_email)


def _on_database_unavailable(request: Request, exc: Exception) -> Response:
    """The database does not answer (down, restarting, out of connections): a calm 503
    page from a static file, because the normal error page looks the signed-in user up in
    that database. Only the exception type is logged, never its message (it can hold the
    connection string)."""
    log_exception(logger, "database_unavailable", exc, route=route_of(request))
    contact = request.app.state.ctx.settings.contact_email
    return _static_error_page("503.html", 503, contact, headers={"Retry-After": "30"})


def route_of(request: Request) -> str:
    return getattr(request.scope.get("route"), "path", "unmatched")


# --------------------------------------------------------------------------- app


def first_parts(routes: Iterable[BaseRoute]) -> re.Pattern[str]:
    """Matches an address whose first part is the first part of one of `routes`, so any address
    one of them could take. A route that starts with a parameter takes every address."""
    firsts = {str(getattr(route, "path", "/{any}")).split("/")[1] for route in routes}
    names = "|".join("[^/]*" if "{" in first else re.escape(first) for first in sorted(firsts))
    return re.compile(rf"$|/(?:{names})(?:/|$)")


class Site(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        # Starlette answers an error in one of our layers from outside all of them.
        return OneProtocolMiddleware(super().build_middleware_stack())


class UnknownAddressMiddleware:
    """Answers an address outside every part of the site (/wp-login.php) at once, with the 404 the
    router would come to. The router tries every route of the site twice first (the second time
    for a slash too many or too few), which costs more than all the rest of such an answer."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            site = scope["app"]
            known, count = site.state.known_addresses
            # Another count: a route was added that `known` has not seen, so ask the router.
            if not known.match(scope["path"]) and len(site.router.routes) == count:
                not_found = StarletteHTTPException(status_code=404)
                response = await _on_http_error(Request(scope, receive), not_found)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def check_web_secrets(settings: Settings) -> None:
    """Production start check for the secrets themselves, on top of `check_production`.

    `Settings.check_production` tests `value in (None, "")`, and a `SecretStr("")` (an
    empty SESSION_SECRET=, say) is not equal to "", so an empty secret passes it. Here an
    empty session secret would silently become a random one per process (users signed
    out on every restart, sign-in failing across instances).
    """
    if settings.env != "prod":
        return
    secrets_needed = {
        "SESSION_SECRET": settings.session_secret,
        "GOOGLE_CLIENT_SECRET": settings.google_client_secret,
        "ANTHROPIC_API_KEY": settings.anthropic_api_key,
    }
    empty = [
        name
        for name, value in secrets_needed.items()
        if value is None or not value.get_secret_value().strip()
    ]
    if empty:
        raise ConfigError("production start refused; empty: " + ", ".join(empty))
    session_secret = settings.session_secret.get_secret_value() if settings.session_secret else ""
    if len(session_secret) < MIN_SESSION_SECRET_CHARS:
        raise ConfigError(
            f"SESSION_SECRET must be at least {MIN_SESSION_SECRET_CHARS} characters in production"
        )
    if any(len(old) < MIN_SESSION_SECRET_CHARS for old in settings.previous_session_secrets):
        raise ConfigError(
            "every SESSION_SECRET_PREVIOUS entry must be at least "
            f"{MIN_SESSION_SECRET_CHARS} characters in production"
        )


class RotatingSigner:
    """Signs with the current secret, accepts a cookie signed by it or by an earlier one
    (`SESSION_SECRET_PREVIOUS`). Stands in for the middleware's single signer."""

    def __init__(self, current: str, previous: list[str]) -> None:
        self.current = itsdangerous.TimestampSigner(current)
        self.accepted = [self.current] + [
            itsdangerous.TimestampSigner(old) for old in previous if old != current
        ]

    def sign(self, value: bytes) -> bytes:
        return bytes(self.current.sign(value))

    def unsign(self, value: bytes, max_age: int | None = None) -> bytes:
        error: BadSignature | None = None
        for signer in self.accepted:
            try:
                return bytes(signer.unsign(value, max_age=max_age))
            except BadSignature as exc:
                error = exc
        raise error or BadSignature("bad signature")


class RotatingSessionMiddleware(SessionMiddleware):
    """Starlette's session middleware with `RotatingSigner` for the cookie signature."""

    def __init__(self, app: ASGIApp, *, previous: list[str], **kwargs: Any) -> None:
        super().__init__(app, **kwargs)
        self.signer = RotatingSigner(str(kwargs["secret_key"]), previous)  # type: ignore[assignment]


def _session_secret(settings: Settings) -> str:
    if settings.session_secret is not None and settings.session_secret.get_secret_value():
        return settings.session_secret.get_secret_value()
    if settings.env == "prod":  # check_web_secrets already refused this; never fall back
        raise ConfigError("SESSION_SECRET is required in production")
    # dev/test only: sessions end when the process restarts, which is fine locally.
    return secrets.token_urlsafe(32)


def served_app() -> FastAPI:
    """The app `readablestem serve` runs, its pages ready before the port opens."""
    app = create_app(child_waits=True)
    warm.warm(app)
    return app


def create_app(
    settings: Settings | None = None,
    *,
    converter: Converter | None = None,
    client_factory: ClientFactory | None = None,
    child_waits: bool = False,
) -> FastAPI:
    """Build the web app. Tests pass a fake converter and client factory. `child_waits`: while it
    runs, one child that reads PDFs is kept waiting for the next question (`web.probe_child`)."""
    settings = settings or get_settings()
    # Logging first, so the production profile's `profile_mismatch` lines (written by
    # `check_production`) come out in the service's own format.
    configure_logging(settings)
    settings.check_production()
    check_web_secrets(settings)
    engine = make_engine(settings.database_url)
    factory = make_sessionmaker(engine, course_grants=lambda: settings.feature_course_grants)
    secret = _session_secret(settings)
    forms.install(factory)  # a form's request token rides on its action's commit (SW43)
    ctx = AppContext(
        settings=settings,
        engine=engine,
        factory=factory,
        templates=make_templates(settings.base_url),
        converter=converter or default_converter(),
        client_factory=client_factory or default_client_factory,
        guard=DbSpendGuard(
            factory,
            settings.daily_spend_cap_usd,
            open_cap_usd=settings.open_tier_daily_spend_cap_usd,
            open_user_cap_usd=settings.open_tier_user_daily_spend_cap_usd,
        ),
        picture_rights=Rights([*settings.previous_session_secrets, secret]),
        oauth=make_oauth(settings),
        min_headroom_usd=conversion_headroom_usd(settings),
        uploads=UploadGate(
            limit=settings.max_concurrent_uploads,
            checks=checks_at_once(settings.max_concurrent_uploads),
            largest=settings.upload_limit_bytes + FORM_OVERHEAD_BYTES,
        ),
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        await run_in_threadpool(prepare_database, engine, settings)
        await run_in_threadpool(seed_admins, factory, settings.admin_email_list)
        restore_sigterm = _no_op
        if settings.env == "prod" and (blockers := launch_blockers(settings=settings)):
            # Not a refusal: a staging deploy runs as prod before the copy is final.
            log_event(logger, "launch_blockers", logging.WARNING, count=len(blockers))
        # A finished document is one 2.5 MB result of some 100,000 small objects that a review
        # click reads and writes whole. At the stock threshold (700) the collector keeps
        # passing over them: 115 of the 250 ms of an Accept on a 100-page file (writing the
        # result takes 18 ms with it off). Cycles still go, only less often.
        gc.set_threshold(20_000, 20, 50)
        sandbox.make_undumpable()  # TeX of the same user cannot read our /proc/<pid>/environ
        if settings.sandbox_probe_at_startup:
            # In the background: neither start-up nor /healthz waits for it.
            run_probe(ctx.sandbox, timeout_s=settings.sandbox_probe_timeout_s)
        if settings.run_worker:
            ctx.worker = Workers(
                lambda first: Worker(
                    settings,
                    factory,
                    converter=ctx.converter,
                    client_factory=ctx.client_factory,
                    guard=ctx.guard,
                    headroom_usd=ctx.min_headroom_usd,
                    purge=first,
                    sandbox=ctx.sandbox,
                ),
                settings.conversions_at_once,
            )
            ctx.worker.start()
            restore_sigterm = stop_worker_on_sigterm(ctx.worker)
        if child_waits:
            probe_child.WAITING.open()
        log_event(
            logger,
            "app_started",
            env=settings.env,
            worker=settings.run_worker,
            fake_models=settings.fake_models,
        )
        try:
            yield
        finally:
            restore_sigterm()
            if ctx.worker is not None:
                # The host kills the process soon after SIGTERM; uvicorn waits at most
                # `GRACEFUL_SHUTDOWN_S` for connections first (cli.serve), so keep this short.
                await run_in_threadpool(ctx.worker.stop, WORKER_STOP_S)
            await run_in_threadpool(probe_child.WAITING.close)
            engine.dispose()

    app = Site(
        title="ReadableSTEM",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.ctx = ctx

    app.state.error_pages = {}  # `_on_http_error`

    # Added inner-first: Compression > SecurityHeaders > SafeError > RequestSizeLimit >
    # Session > CrawlerRequests (HEAD, www and trailing-slash redirects) > UnknownAddress >
    # routes.
    app.add_middleware(UnknownAddressMiddleware)
    app.add_middleware(CrawlerRequestsMiddleware, base_url=settings.base_url)
    app.add_middleware(
        RotatingSessionMiddleware,
        secret_key=secret,
        previous=settings.previous_session_secrets,
        session_cookie=(HOST_PREFIX if settings.env == "prod" else "") + SESSION_COOKIE,
        max_age=SESSION_MAX_AGE_S,
        same_site="lax",
        https_only=settings.env == "prod",
    )
    app.add_middleware(RequestSizeLimitMiddleware)
    app.add_middleware(SafeErrorMiddleware, error_page=_plain_500_page_for(settings.contact_email))
    app.add_middleware(SecurityHeadersMiddleware, hsts=settings.env == "prod")
    app.add_middleware(CompressionMiddleware)
    # Outermost: logs method, route template, status and latency only (no query, headers).
    app.add_middleware(RequestLoggingMiddleware)

    app.add_exception_handler(PageError, _on_page_error)
    app.add_exception_handler(ValidationError, _on_unreadable)
    app.add_exception_handler(LoginRequired, _on_login_required)
    app.add_exception_handler(CsrfFailed, _on_csrf_failed)
    app.add_exception_handler(output.DraftConfirm, _on_draft_confirm)
    app.add_exception_handler(StarletteHTTPException, _on_http_error)
    app.add_exception_handler(RequestValidationError, _on_validation_error)
    for unavailable in (OperationalError, InterfaceError, SATimeoutError):
        app.add_exception_handler(unavailable, _on_database_unavailable)

    app.mount("/static", CachedStaticFiles(directory=STATIC_DIR), name="static")
    routers: list[APIRouter] = []
    for module in (
        pages,
        account,
        uploads,
        jobs,
        files,
        exports,
        parts,
        batch,
        bundle,
        sample,
        job_settings,
        split,
        review,
        sharing,
        edits,
        feedback,
        reports,
        admin,
        courses,
        record,
        listen,
        demo_compare,
        discovery,
    ):
        routers.append(module.router)
    routers.append(auth_router)
    if dev_only.available(settings):  # builder pages (web.dev_only): 404 in production
        routers.append(dev.router)
    for router in routers:
        app.include_router(router)
    mounts = [route for route in app.router.routes if isinstance(route, Mount)]
    known = first_parts([*mounts, *(route for router in routers for route in router.routes)])
    app.state.known_addresses = (known, len(mounts) + len(routers))
    app.state.return_pages = build_pages(routers)  # the pages sign-in comes back to
    return app
