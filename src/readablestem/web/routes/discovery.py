"""Files for search engines and AI crawlers (robots.txt, sitemap.xml, llms.txt, the
favicon), where to report a vulnerability, and where the addresses of the old showcase lead."""

from __future__ import annotations

import datetime
import json

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, Response

from readablestem.web import seo, signin_words
from readablestem.web.assets import STATIC_DIR, fixed_file, static_url
from readablestem.web.deps import get_ctx

router = APIRouter()

# Crawl files change only with a deploy.
CRAWL_MAX_AGE = 3600
CRAWL_CACHE = f"public, max-age={CRAWL_MAX_AGE}"

# RFC 9116 asks for a date after which the file is not to be trusted, less than a year ahead.
SECURITY_TXT_LIFE = datetime.timedelta(days=180)


def _site(request: Request) -> str:
    return get_ctx(request).settings.base_url.rstrip("/")


@router.get("/robots.txt")
def robots(request: Request) -> Response:
    return PlainTextResponse(seo.robots_txt(_site(request)), headers={"Cache-Control": CRAWL_CACHE})


@router.get("/.well-known/security.txt")
def security_txt(request: Request) -> Response:
    settings = get_ctx(request).settings
    expires = datetime.datetime.now(datetime.UTC) + SECURITY_TXT_LIFE
    lines = [f"Contact: {settings.source_url}/security/advisories/new"]
    if settings.contact_email:
        lines.append(f"Contact: mailto:{settings.contact_email}")
    lines += [
        f"Expires: {expires:%Y-%m-%dT00:00:00Z}",
        "Preferred-Languages: en",
        f"Canonical: {_site(request)}/.well-known/security.txt",
        f"Policy: {settings.source_url}/blob/main/SECURITY.md",
    ]
    return PlainTextResponse("\n".join(lines) + "\n", headers={"Cache-Control": CRAWL_CACHE})


@router.get("/sitemap.xml")
def sitemap(request: Request) -> Response:
    body = seo.sitemap_xml(_site(request))
    return Response(body, media_type="application/xml", headers={"Cache-Control": CRAWL_CACHE})


@router.get("/llms.txt")
def llms(request: Request) -> Response:
    ctx = get_ctx(request)
    words = signin_words.sign_in_words(
        google=ctx.sign_in_client("google") is not None,
        microsoft=ctx.sign_in_client("microsoft") is not None,
    )
    body = seo.llms_txt(_site(request), sign_in=words or "Google")
    return PlainTextResponse(body, headers={"Cache-Control": CRAWL_CACHE})


@router.get("/favicon.ico")
def favicon(request: Request) -> Response:
    return fixed_file(request, STATIC_DIR / "favicon.ico", cache_control="public, max-age=86400")


@router.get("/apple-touch-icon.png")
def apple_touch_icon(request: Request) -> Response:
    """iOS and some browsers ask for the home-screen icon at the root whatever the page links."""
    return fixed_file(
        request, STATIC_DIR / "apple-touch-icon.png", cache_control="public, max-age=86400"
    )


# The page background in light mode: `--bg` in static/tokens.css (the manifest has one color
# for each, so it takes the light one; `base.html` gives the browser both modes).
THEME_LIGHT = "#ffffff"


@router.get("/site.webmanifest")
def web_manifest() -> Response:
    """The web app manifest: the name and icons a browser or phone offers when a person adds the
    site to the home screen. It opens as a normal page (`display` is not `standalone`)."""
    manifest = {
        "name": "ReadableSTEM",
        "short_name": "ReadableSTEM",
        "start_url": "/",
        "scope": "/",
        "display": "minimal-ui",
        "theme_color": THEME_LIGHT,
        "background_color": THEME_LIGHT,
        "icons": [
            {"src": static_url("icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": static_url("icon-512.png"), "sizes": "512x512", "type": "image/png"},
        ],
    }
    return Response(
        json.dumps(manifest),
        media_type="application/manifest+json",
        headers={"Cache-Control": "public, max-age=86400"},
    )


# --------------------------------------------------------------------------- old addresses

# Where the pages of the static showcase went (removed in December 2026), by their address
# under /showcase/ without the last slash. Any other address there goes to `SHOWCASE_NOW`.
SHOWCASE_NOW = "/demo/compare"
OLD_SHOWCASE = {
    "attribution": "/demo/compare#credit",
    "before-after": "/demo/compare#read-aloud",
    "examples/fixture-lecture-notes/listen.html": "/demo/listen",
    "examples/physics-2-1/listen.html": "/demo/listen",
    "examples/physics-2-2/listen.html": "/demo/listen",
    "examples/physics-2-3/converted.html": "/demo",
    "examples/physics-2-3/listen.html": "/demo/listen",
    "method": "/limits#accuracy",
    "stemcheck": "/limits#stemcheck",
}


@router.get("/showcase")
@router.get("/showcase/{rel:path}")
def old_showcase(rel: str = "") -> Response:
    target = OLD_SHOWCASE.get(rel.removesuffix("index.html").rstrip("/"), SHOWCASE_NOW)
    return Response(status_code=301, headers={"Location": target, "Cache-Control": CRAWL_CACHE})
