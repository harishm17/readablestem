"""Security headers and privacy-safe error handling (pure ASGI middleware).

Headers: a strict Content-Security-Policy on every app page (no inline script, and no inline
style but the review screen's one element, allowed by its hash: `csp_with_style`, so injected
markup cannot run), nosniff, same-origin referrers, no framing,
`Cache-Control: no-store` on everything that is not a static asset (pages show document
content), and HSTS in production. A route that sets its own CSP keeps it: the converted
document is served under a `sandbox` policy instead (`VIEW_CSP`).

Size: every request body except the upload is capped at 1 MiB while it streams in
(`RequestSizeLimitMiddleware`), before any form is parsed.

Errors: Starlette's own error middleware re-raises after responding, so the server would
log the exception message, which can contain document text. `SafeErrorMiddleware` sits
inside it, logs only the exception type and code location, and answers with a plain 500
page.

Compression: `CompressionMiddleware` gzips text answers. The CSRF token on a page is masked
anew for each answer (`deps.csrf_token`), so its size gives nothing away. The compressed copy is
kept for the next visitor only of an answer marked `public`, which is never one person's.
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import logging
import threading
from collections.abc import Callable

from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.responses import HTMLResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from readablestem.web.logsafe import log_exception

logger = logging.getLogger(__name__)

APP_CSP = "; ".join(
    [
        "default-src 'self'",
        "img-src 'self' data:",
        "style-src 'self'",
        "script-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "frame-ancestors 'none'",
        # The sign-in buttons are forms whose answer redirects to Google or Microsoft, and
        # browsers apply form-action to that redirect too.
        "form-action 'self' https://accounts.google.com https://login.microsoftonline.com",
    ]
)


def csp_with_style(css: str) -> str:
    """`APP_CSP` for one answer whose page has these rules in a `<style>` element: the hash allows
    that exact text and no other inline style, so markup that got into the page still has none."""
    digest = base64.b64encode(hashlib.sha256(css.encode("utf-8")).digest()).decode("ascii")
    return APP_CSP.replace("style-src 'self'", f"style-src 'self' 'sha256-{digest}'")


# The converted document (and the demo) may carry inline styles and data: images, and is
# shown from our origin, so it runs sandboxed: no scripts, no forms, no same-origin access.
VIEW_CSP = "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"


def view_csp(pictures: str) -> str:
    """`VIEW_CSP` for a page whose pictures have addresses of their own (`web.view_pictures`):
    those under `pictures`, one document's for one answer, and nothing else of ours."""
    return VIEW_CSP.replace("img-src data:", f"img-src data: {pictures}")


# The same document as the job page's own picture of it (`/jobs/{id}/preview`): only our pages may
# frame it, and it still runs nothing.
PREVIEW_HEADERS = {
    "Content-Security-Policy": f"{VIEW_CSP}; frame-ancestors 'self'",
    "X-Frame-Options": "SAMEORIGIN",
}

HSTS = "max-age=31536000; includeSubDomains"

BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
    "Cross-Origin-Opener-Policy": "same-origin",
    # No other site may embed our pages, images or the converted document. The one exception is
    # `routes.files.view_picture`, whose page has no origin that could be the same.
    "Cross-Origin-Resource-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
}


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts: bool = False) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_static = str(scope.get("path", "")).startswith("/static/")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("Content-Security-Policy", APP_CSP)
                for name, value in BASE_HEADERS.items():
                    headers.setdefault(name, value)
                if not is_static:
                    headers.setdefault("Cache-Control", "no-store")
                if self.hsts:
                    headers.setdefault("Strict-Transport-Security", HSTS)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class OneProtocolMiddleware:
    """An answer to a request that asks to switch protocols (`Upgrade`, `CONNECT`) ends its
    connection: the site has no second protocol. Goes around every other layer, so that it
    covers every answer."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or not (
            scope["method"] == "CONNECT" or "upgrade" in Headers(scope=scope)
        ):
            await self.app(scope, receive, send)
            return

        async def last_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Connection"] = "close"
            await send(message)

        await self.app(scope, receive, last_send)


# Every form in the app except the upload is a few kilobytes.
DEFAULT_MAX_BODY_BYTES = 1024 * 1024


class BodyTooLarge(HTTPException):
    """Raised while reading a request body that passes the size limit (answered as 413)."""

    def __init__(self) -> None:
        super().__init__(status_code=413)


class RequestSizeLimitMiddleware:
    """Cap request bodies before any form parsing happens.

    Starlette's multipart parser puts no limit on file parts, and every POST route parses
    its form before it can check the CSRF token, so without this cap anyone could stream
    an unbounded body into, say, /logout. The upload route is exempt: it enforces its own,
    larger limit while streaming and answers with a helpful page.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        max_bytes: int = DEFAULT_MAX_BODY_BYTES,
        exempt: frozenset[tuple[str, str]] = frozenset({("POST", "/jobs")}),
    ) -> None:
        self.app = app
        self.max_bytes = max_bytes
        self.exempt = exempt

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (scope.get("method"), scope.get("path")) in self.exempt:
            await self.app(scope, receive, send)
            return
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdecimal() and int(declared) > self.max_bytes:
            await HTMLResponse(_TOO_LARGE, status_code=413)(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise BodyTooLarge()
            return message

        await self.app(scope, limited_receive, send)


_TOO_LARGE = (
    "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
    "<title>Request too large | ReadableSTEM</title></head><body><main>"
    "<h1>Request too large</h1><p>That request was larger than this page accepts. "
    "Go back to <a href='/'>the home page</a>.</p></main></body></html>"
)


class SafeErrorMiddleware:
    """Turn any unhandled exception into a 500 page without logging its message."""

    def __init__(self, app: ASGIApp, *, error_page: Callable[[], Response] | None = None) -> None:
        self.app = app
        self.error_page = error_page or _plain_500

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            route = getattr(scope.get("route"), "path", "unmatched")
            log_exception(logger, "request_failed", exc, method=scope.get("method"), route=route)
            if not started:
                await self.error_page()(scope, receive, send)


def _plain_500() -> Response:
    return HTMLResponse(
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Something went wrong | ReadableSTEM</title></head><body><main>"
        "<h1>Something went wrong</h1><p>The error has been recorded without any of your "
        "document's content. Please try again, or go back to <a href='/'>the home page</a>."
        "</p></main></body></html>",
        status_code=500,
    )


# --------------------------------------------------------------------------- compression

# What is worth compressing: text. Pictures, fonts, zip, Word, EPUB and PDF files are
# already compressed, and gzip makes them no smaller.
COMPRESSED_TYPES = frozenset(
    {
        "text/html",
        "text/css",
        "text/plain",
        "text/xml",
        "text/javascript",
        "application/javascript",
        "application/json",
        "application/xml",
        "image/svg+xml",
    }
)
COMPRESS_MIN_BYTES = 1024
# Held in memory while it is compressed; a bigger answer (by its `Content-Length`) is sent as it is.
COMPRESS_MAX_BYTES = 8 * 1024 * 1024
# What the kept copies may hold together. The demo, the public pages, the stylesheets and the
# scripts are under 1 MB.
KEPT_COPIES_BYTES = 4 * 1024 * 1024


class CompressionMiddleware:
    """gzip for text answers of 1 KB or more, when the browser asks for it.

    Left alone: a download (`Content-Disposition: attachment`), a file type that is already
    compressed, a streamed answer (no `Content-Length`), a partial answer and a 304.

    An answer with `Cache-Control: public` is the same for everyone until a deploy or a setting
    changes it, so it is compressed once, however many ask at the same moment. Its copy is found
    by the hash of the bytes to send: a changed page is another copy, never an old one."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._kept: dict[bytes, bytes] = {}
        self._making = threading.Lock()

    def _compressed(self, body: bytes, public: bool) -> bytes:
        if not public:
            return gzip.compress(body, 6, mtime=0)
        name = hashlib.sha256(body).digest()
        if (packed := self._kept.get(name)) is not None:
            return packed
        with self._making:
            if (packed := self._kept.get(name)) is None:
                packed = gzip.compress(body, 6, mtime=0)
                held = sum(map(len, self._kept.values())) + len(packed)
                while self._kept and held > KEPT_COPIES_BYTES:
                    held -= len(self._kept.pop(next(iter(self._kept))))  # the oldest
                if held <= KEPT_COPIES_BYTES:
                    self._kept[name] = packed
        return packed

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("method") == "HEAD":
            await self.app(scope, receive, send)
            return
        wants_gzip = "gzip" in Headers(scope=scope).get("accept-encoding", "").lower()
        held: Message | None = None
        body = bytearray()

        async def compressing_send(message: Message) -> None:
            nonlocal held
            if message["type"] == "http.response.start":
                if _compressible(message):
                    MutableHeaders(scope=message).add_vary_header("Accept-Encoding")
                    if wants_gzip:
                        held = message
                        return
                await send(message)
                return
            if held is None:
                await send(message)
                return
            if message["type"] != "http.response.body":  # e.g. a file the server sends itself
                start, held = held, None
                await send(start)
                await send(message)
                return
            body.extend(message.get("body", b""))
            if message.get("more_body", False):  # a file comes in 64 KB pieces
                return
            start, held = held, None
            headers = MutableHeaders(scope=start)
            public = "public" in headers.get("cache-control", "")
            packed = await run_in_threadpool(self._compressed, bytes(body), public)
            if len(packed) < len(body):
                headers["Content-Encoding"] = "gzip"
                headers["Content-Length"] = str(len(packed))
                tag = headers.get("etag")
                if tag and not tag.startswith("W/"):  # the bytes changed: no longer a strong tag
                    headers["ETag"] = "W/" + tag
                await send(start)
                await send({"type": "http.response.body", "body": packed})
                return
            await send(start)
            await send({"type": "http.response.body", "body": bytes(body)})

        await self.app(scope, receive, compressing_send)


def _compressible(start: Message) -> bool:
    """Is this answer one to compress (the class's list of what is left alone)?"""
    if start["status"] != 200:
        return False
    headers = Headers(raw=start["headers"])
    length = headers.get("content-length", "")
    return (
        "content-encoding" not in headers
        and "attachment" not in headers.get("content-disposition", "").lower()
        and headers.get("content-type", "").partition(";")[0].strip().lower() in COMPRESSED_TYPES
        and length.isdecimal()
        and COMPRESS_MIN_BYTES <= int(length) <= COMPRESS_MAX_BYTES
    )
