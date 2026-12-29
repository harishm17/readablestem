"""One OpenStax page printed as a plain PDF: the document the public demo converts.

The page's XHTML comes from OpenStax's archive, and only from a book that is CC BY in both the
archive and the CMS and still live: the demo republishes the page, so this is a license
requirement. Headless Chromium prints it (it draws MathML Core natively).

The print deliberately leaves the answers out: images get `alt=""`, the PDF is untagged, and no
MathML annotation is kept, so the pipeline cannot copy OpenStax's alt text or MathML back out of
the file.

Endpoints (none needs a key), where {site} is https://openstax.org and {archive} is {site} +
release.json["archiveUrl"]:

| What | URL |
|---|---|
| Books: slug, UUID, state, license | {site}/apps/cms/api/v2/pages/?type=books.Book&fields=... |
| Current archive, book default versions | {site}/rex/release.json |
| Book metadata, contents, license | {archive}/contents/{book_uuid}@{version}.json |
| One page (XHTML in "content") | {archive}/contents/{book_uuid}@{version}:{page_uuid}.json |

Playwright is imported lazily so the module works without the `browser` dependency group.
"""

from __future__ import annotations

import base64
import difflib
import hashlib
import html
import json
import re
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urljoin

import defusedxml.ElementTree as SafeET

from readablestem.core.mathchars import styled_char

OPENSTAX = "https://openstax.org"
RELEASE_URL = f"{OPENSTAX}/rex/release.json"
CMS_BOOKS_URL = (
    f"{OPENSTAX}/apps/cms/api/v2/pages/?type=books.Book"
    "&fields=title,cnx_id,book_state,license_name,license_url,authors&limit=250"
)
USER_AGENT = "readablestem-demo-builder/0.1 (one page; low request rate)"
CC_BY_URL = re.compile(r"^https?://creativecommons\.org/licenses/by/\d+(\.\d+)?/?$")
Paper = Literal["Letter", "A4"]


class OpenStaxError(RuntimeError):
    """The page cannot be had from OpenStax: not found, not CC BY, not live, or no answer."""


class RenderError(RuntimeError):
    """Input that cannot be rendered (bad MathML, page XHTML missing, image refused)."""


# ----------------------------------------------------------------------------- HTTP


class Fetcher(Protocol):
    def get_json(self, url: str) -> Any: ...


class HttpFetcher:
    """Small JSON fetcher: polite delay, retries, and an on-disk cache for archive URLs.

    Only versioned archive URLs (/apps/archive/<version>/...) are cached, since they never
    change. release.json and the CMS list are always fetched fresh.
    """

    def __init__(
        self,
        cache_dir: Path | None = None,
        delay_seconds: float = 0.5,
        timeout: float = 30.0,
        retries: int = 2,
    ) -> None:
        self.cache_dir = cache_dir
        self.delay_seconds = delay_seconds
        self.timeout = timeout
        self.retries = retries
        self.requests_made = 0
        self._last_request = 0.0

    def _cache_path(self, url: str) -> Path | None:
        if self.cache_dir is None or "/apps/archive/" not in url:
            return None
        return self.cache_dir / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def get_json(self, url: str) -> Any:
        cache_path = self._cache_path(url)
        if cache_path is not None and cache_path.exists():
            return json.loads(cache_path.read_text(encoding="utf-8"))

        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            wait = self.delay_seconds - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            request = urllib.request.Request(
                url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"}
            )
            try:
                self._last_request = time.monotonic()
                self.requests_made += 1
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    body = response.read().decode("utf-8")
                break
            except urllib.error.HTTPError as exc:
                last_error = exc
                if exc.code < 500 and exc.code != 429:
                    raise OpenStaxError(f"GET {url} failed: HTTP {exc.code}") from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
            time.sleep(2**attempt)
        else:
            raise OpenStaxError(f"GET {url} failed after retries: {last_error}")

        if cache_path is not None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(body, encoding="utf-8")
        return json.loads(body)


# ------------------------------------------------------------------------------ the page


@dataclass
class PageSource:
    """One OpenStax page: its archive XHTML plus what the attribution needs."""

    book_slug: str
    book_title: str
    page_slug: str
    page_title: str
    page_url: str
    content_url: str
    license_name: str
    license_url: str
    xhtml: str
    authors: list[str] = field(default_factory=list)

    @property
    def license_short(self) -> str:
        match = re.search(r"/licenses/([a-z-]+)/(\d+(?:\.\d+)?)", self.license_url)
        return f"CC {match.group(1).upper()} {match.group(2)}" if match else self.license_name


def is_cc_by(license_url: str | None) -> bool:
    """True only for plain CC BY (any version); BY-SA, BY-NC, BY-NC-SA and so on are False."""
    return bool(license_url and CC_BY_URL.match(license_url.strip()))


def find_page(book_slug: str, page_slug: str, fetcher: Fetcher) -> PageSource:
    """Look a page up in the current archive: refused unless its book is CC BY and live."""
    items = fetcher.get_json(CMS_BOOKS_URL).get("items", [])
    by_slug = {item["meta"]["slug"]: item for item in items if item.get("meta")}
    item = by_slug.get(book_slug)
    if item is None:
        close = difflib.get_close_matches(book_slug, list(by_slug), n=5)
        hint = f" Did you mean: {', '.join(close)}?" if close else ""
        raise OpenStaxError(f"No OpenStax book with slug {book_slug!r}.{hint}")
    uuid = item.get("cnx_id")
    release = fetcher.get_json(RELEASE_URL)
    entry = release.get("books", {}).get(uuid) if uuid else None
    if not entry:
        raise OpenStaxError(f"{book_slug!r} (uuid {uuid}) is not in the current archive release.")
    contents = f"{OPENSTAX}{release['archiveUrl']}/contents/{uuid}@{entry['defaultVersion']}"
    book = fetcher.get_json(f"{contents}.json")
    archive_license = book.get("license") or {}
    if not (is_cc_by(archive_license.get("url")) and is_cc_by(item.get("license_url"))):
        raise OpenStaxError(
            f"{book_slug!r} is not CC BY (archive: {archive_license.get('url')}; "
            f"cms: {item.get('license_url')}). The demo only takes CC BY books."
        )
    if item.get("book_state") != "live":
        raise OpenStaxError(
            f"{book_slug!r} has OpenStax state {item.get('book_state')!r}, not 'live'."
        )
    leaf = next((n for n in _leaves(book.get("tree", {})) if n.get("slug") == page_slug), None)
    if leaf is None:
        raise OpenStaxError(f"Unknown page slug: {page_slug}")
    content_url = f"{contents}:{leaf['id'].split('@', 1)[0]}.json"
    return PageSource(
        book_slug=book_slug,
        book_title=book.get("title") or item.get("title", book_slug),
        page_slug=page_slug,
        page_title=_plain_title(leaf.get("title", "")),
        page_url=f"{OPENSTAX}/books/{book_slug}/pages/{page_slug}",
        content_url=content_url,
        license_name=archive_license.get("name") or "",
        license_url=archive_license.get("url") or "",
        xhtml=fetcher.get_json(content_url)["content"],
        authors=[
            a["value"]["name"]
            for a in item.get("authors") or []
            if a.get("value", {}).get("senior_author") and a["value"].get("name")
        ],
    )


def _leaves(node: dict) -> list[dict]:
    """The pages of a book's contents tree, in reading order."""
    children = node.get("contents")
    return [leaf for child in children for leaf in _leaves(child)] if children else [node]


def _plain_title(raw: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", raw or "")).split())


# --------------------------------------------------------------------------- MathML

# Presentation MathML only. Content MathML and annotations are dropped: Chromium does not
# draw them, and in a printed page they would only carry the answer key along.
MATHML_ELEMENTS = {
    "math", "mrow", "mi", "mn", "mo", "mtext", "ms", "mspace", "msub", "msup", "msubsup",
    "munder", "mover", "munderover", "mfrac", "msqrt", "mroot", "mstyle", "merror",
    "mpadded", "mphantom", "mfenced", "menclose", "mtable", "mtr", "mtd", "mlabeledtr",
    "mmultiscripts", "mprescripts", "none", "semantics", "maligngroup", "malignmark",
}  # fmt: skip
MATHML_ATTRS = {
    "display", "mathvariant", "mathsize", "mathcolor", "displaystyle", "scriptlevel",
    "linethickness", "notation", "fence", "separator", "stretchy", "symmetric", "largeop",
    "movablelimits", "accent", "accentunder", "form", "lspace", "rspace", "width",
    "height", "depth", "columnalign", "rowalign", "columnspacing", "rowspacing",
    "columnlines", "rowlines", "frame", "rowspan", "columnspan", "open", "close",
    "separators", "align", "minsize", "maxsize", "voffset",
}  # fmt: skip


def _local(tag: Any) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _clean_math_tree(elem: ET.Element) -> ET.Element | None:
    tag = _local(elem.tag)
    if tag not in MATHML_ELEMENTS:
        return None
    if tag == "semantics":  # render the presentation child only
        for child in elem:
            if _local(child.tag) in MATHML_ELEMENTS:
                return _clean_math_tree(child)
        return None
    attrs = {k: v for k, v in elem.attrib.items() if not k.startswith("{") and k in MATHML_ATTRS}
    out = ET.Element(tag, attrs)
    out.text = elem.text
    for child in elem:
        cleaned = _clean_math_tree(child)
        if cleaned is not None:
            cleaned.tail = child.tail
            out.append(cleaned)
        elif child.tail:  # keep text that followed a dropped element
            if len(out):
                out[-1].tail = (out[-1].tail or "") + child.tail
            else:
                out.text = (out.text or "") + child.tail
    return out


# MathML Core (what Chromium implements) only honours mathvariant="normal". OpenStax marks
# every vector as <mstyle mathvariant="bold">, which Chromium would draw as plain italic,
# so the page would lose a distinction the book makes. Resolve mathvariant (inherited, as
# MathML specifies) into Unicode mathematical alphanumerics instead: bold d becomes U+1D41D,
# which every math font draws bold.
_TOKEN_TAGS = {"mi", "mn", "mo", "mtext", "ms"}


def _apply_mathvariant(elem: ET.Element, inherited: str | None = None) -> None:
    """Push mathvariant down to tokens and rewrite their text as styled code points."""
    own = elem.attrib.pop("mathvariant", None)
    variant = own or inherited
    tag = _local(elem.tag)
    if tag in _TOKEN_TAGS:
        if variant == "normal" and tag == "mi":
            elem.set("mathvariant", "normal")  # the one value MathML Core supports
        elif variant and variant != "normal" and elem.text:
            elem.text = "".join(styled_char(ch, variant) for ch in elem.text)
        return
    for child in elem:
        _apply_mathvariant(child, variant)


def clean_math_element(elem: ET.Element) -> ET.Element:
    """Allowlisted copy of a parsed <math> tree: MathML elements and styling attributes only.

    Scripts, links, event handlers and foreign markup cannot survive this.
    `mathvariant` is resolved into Unicode math letters so Chromium draws it.
    """
    if _local(elem.tag) != "math":
        raise RenderError("not a <math> element")
    cleaned = _clean_math_tree(elem)
    if cleaned is None:  # pragma: no cover - <math> is always allowed
        raise RenderError("empty MathML")
    cleaned.tail = None
    _apply_mathvariant(cleaned)
    return cleaned


# --------------------------------------------------------------------------- browser


def _is_playwright_error(exc: BaseException) -> bool:
    try:
        from playwright.sync_api import Error as PlaywrightError
    except ImportError:  # pragma: no cover - depends on installed groups
        return False
    return isinstance(exc, PlaywrightError)


INSTALL_HINT = (
    ". The browser is not installed: run `uv run playwright install --with-deps chromium` "
    "and install the fonts (`fonts-noto-core fonts-liberation`; docs/development.md)"
)


def _is_missing_browser(exc: BaseException) -> bool:
    """Playwright's "Executable doesn't exist ... run playwright install" failure. Only this
    is recognised, and the message itself is not repeated (other Playwright messages can carry
    page content)."""
    text = str(exc)
    return "Executable doesn't exist" in text or "playwright install" in text


@contextmanager
def _chromium_errors(action: str) -> Generator[None]:
    """Playwright failures (a timeout, a browser that will not start) as RenderError, instead
    of a traceback."""
    try:
        yield
    except Exception as exc:
        if _is_playwright_error(exc):
            hint = INSTALL_HINT if _is_missing_browser(exc) else ""
            raise RenderError(f"Chromium could not {action} ({type(exc).__name__}){hint}") from exc
        raise


def print_to_pdf(page_html: str, *, paper: Paper, footer_html: str) -> bytes:
    """The page as headless Chromium prints it. JavaScript is off and the context is offline:
    the page is static and self-contained (images are inlined as data: URIs), so nothing can
    call out."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - depends on installed groups
        raise RenderError(
            "Playwright is not installed: uv sync --group browser && "
            "uv run playwright install chromium"
        ) from exc
    with _chromium_errors("print the page"), sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_context(java_script_enabled=False, offline=True).new_page()
            page.set_content(page_html, wait_until="load")
            page.emulate_media(media="print")
            return page.pdf(
                format=paper,
                print_background=True,
                margin={"top": "18mm", "bottom": "20mm", "left": "18mm", "right": "18mm"},
                display_header_footer=True,
                header_template="<span></span>",
                footer_template=footer_html,
                tagged=False,  # an untagged PDF, like most course PDFs (and no alt leak)
                outline=False,
            )
        finally:
            browser.close()


# --------------------------------------------------------------------------- images


def png_bytes(data: bytes, *, max_side_px: int = 2048) -> bytes:
    """Any raster PyMuPDF reads (JPEG, PNG, GIF...) -> PNG, long side capped, no alpha.

    The cap matches what `pdf_pages.crop` sends, so a figure costs what it does in a real
    document.
    """
    import pymupdf
    from PIL import Image as pil

    from readablestem.core.images import ImageTooLarge, open_within_budget

    # The size is read from the header first: a small file can hold a huge picture.
    try:
        open_within_budget(data).close()
    except (ImageTooLarge, pil.DecompressionBombError) as exc:
        raise RenderError("image is over the pixel budget") from exc
    except OSError:
        pass  # a format PIL does not read: PyMuPDF decides below
    try:
        pix = pymupdf.Pixmap(data)
    except Exception as exc:  # PyMuPDF raises its own types for unreadable images
        raise RenderError("image could not be decoded") from exc
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.n not in (1, 3):  # CMYK and friends -> RGB
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    longest = max(pix.width, pix.height)
    if longest > max_side_px:
        factor = longest / max_side_px
        pix = pymupdf.Pixmap(pix, int(pix.width / factor), int(pix.height / factor), None)
    return pix.tobytes("png")


Getter = Callable[[str], bytes]


def _http_get(url: str, timeout: float = 30.0, retries: int = 2) -> bytes:
    """GET with our user agent; retries timeouts and 5xx/429 with backoff."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code < 500 and exc.code != 429:
                break
        except (urllib.error.URLError, TimeoutError) as exc:
            last = exc
        if attempt < retries:
            time.sleep(2**attempt)
    name = type(last).__name__ if last else "unknown"
    raise RenderError(f"image download failed ({name})") from last


@dataclass
class ImageCache:
    """OpenStax figure images on disk, keyed by the SHA-256 of their URL.

    Only https://openstax.org/ URLs are fetched: a page's figures are there, and refusing
    anything else means a malformed page cannot make the build fetch arbitrary hosts.
    """

    cache_dir: Path
    get: Getter = _http_get

    def raw(self, url: str) -> bytes:
        if not url.startswith(f"{OPENSTAX}/"):
            raise RenderError("only openstax.org images are fetched")
        path = self.cache_dir / hashlib.sha256(url.encode("utf-8")).hexdigest()
        if path.exists():
            return path.read_bytes()
        data = self.get(url)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return data

    def png(self, url: str) -> bytes:
        return png_bytes(self.raw(url))

    def data_uri(self, url: str) -> str:
        return "data:image/png;base64," + base64.b64encode(self.png(url)).decode("ascii")


# Printable HTML: an allowlist transform of the archive XHTML.
BLOCK_KEEP = {"p", "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6", "table", "thead",
              "tbody", "tfoot", "tr", "th", "td", "caption", "blockquote", "pre", "dl",
              "dt", "dd"}  # fmt: skip
INLINE_KEEP = {"em", "strong", "b", "i", "u", "sub", "sup", "code", "br", "small"}
DROP = {"head", "script", "style", "iframe", "object", "embed", "video", "audio", "nav",
        "button", "input", "form", "select", "textarea", "noscript", "template"}  # fmt: skip
KEEP_ATTRS = {"colspan", "rowspan", "type", "start", "scope"}
BOX_TYPES = {"note", "example", "exercise", "injected-exercise", "solution", "problem",
             "commentary"}  # fmt: skip

PRINT_CSS = """
@page { margin: 18mm 18mm 20mm 18mm; }
html { background: #fff; color: #000; }
body { font-family: "Liberation Serif", "DejaVu Serif", serif; font-size: 11pt;
       line-height: 1.4; margin: 0; }
math { font-family: "Noto Sans Math", "STIX Two Math", "Latin Modern Math", math; }
h1 { font-size: 22pt; margin: 0 0 10pt; }
h2 { font-size: 18pt; margin: 14pt 0 8pt; }
h3 { font-size: 14pt; margin: 12pt 0 6pt; }
h4 { font-size: 12pt; margin: 10pt 0 4pt; }
h5, h6 { font-size: 11pt; margin: 8pt 0 4pt; }
h1, h2, h3, h4, h5, h6 { font-family: "Liberation Sans", "DejaVu Sans", sans-serif;
       font-weight: bold; break-after: avoid; }
p { margin: 0 0 6pt; }
.box { border: 0.75pt solid #555; padding: 4pt 8pt; margin: 8pt 0; break-inside: avoid; }
.equation { display: flex; align-items: center; justify-content: center; margin: 6pt 0; }
.equation .number { margin-left: 2em; }
figure { margin: 10pt 0; text-align: center; break-inside: avoid; }
figure img { max-width: 100%; max-height: 9cm; }
figcaption { text-align: left; font-size: 10pt; margin-top: 4pt; }
table { border-collapse: collapse; margin: 6pt 0; }
th, td { border: 0.5pt solid #777; padding: 2pt 6pt; vertical-align: top; }
.label { font-weight: bold; }
footer { margin-top: 18pt; border-top: 0.75pt solid #555; padding-top: 6pt;
         font-size: 9pt; }
"""

ImageResolver = Callable[[str], str | None]  # absolute image URL -> src (or None to omit)


def _append_text(parent: ET.Element, text: str | None) -> None:
    if not text:
        return
    if len(parent):
        last = parent[-1]
        last.tail = (last.tail or "") + text
    else:
        parent.text = (parent.text or "") + text


def _classes(elem: ET.Element) -> set[str]:
    return set((elem.get("class") or "").split())


class _Printer:
    """Walks archive XHTML and emits a plain printable tree (see `printable_html`)."""

    def __init__(self, content_url: str, resolve_image: ImageResolver) -> None:
        self.content_url = content_url
        self.resolve_image = resolve_image

    def children(self, src: ET.Element, out: ET.Element) -> None:
        _append_text(out, src.text)
        for child in src:
            self.node(child, out)
            _append_text(out, child.tail)

    def node(self, src: ET.Element, out: ET.Element) -> None:
        tag = _local(src.tag)
        if tag == "math":
            math = clean_math_element(src)
            out.append(math)
            return
        if tag in DROP or not tag:
            return
        if tag == "img":
            src_url = src.get("src")
            resolved = self.resolve_image(urljoin(self.content_url, src_url)) if src_url else None
            if resolved:
                # alt="" on purpose: the PDF must not carry OpenStax's alt text (the answer).
                ET.SubElement(out, "img", {"src": resolved, "alt": ""})
            return
        data_type = src.get("data-type") or ""
        classes = _classes(src)
        if tag == "figure" or (tag == "div" and "os-figure" in classes):
            figure = ET.SubElement(out, "figure")
            self.figure_body(src, figure)
            return
        if "os-caption-container" in classes or tag == "figcaption":
            caption = ET.SubElement(out, "figcaption")
            self.children(src, caption)
            return
        if data_type == "equation":
            box = ET.SubElement(out, "div", {"class": "equation"})
            self.children(src, box)
            return
        if "os-equation-number" in classes:
            number = ET.SubElement(out, "span", {"class": "number"})
            self.children(src, number)
            return
        if data_type == "title" and tag in {"div", "span"}:
            label = ET.SubElement(out, "p", {"class": "label"})
            self.children(src, label)
            return
        if tag in BLOCK_KEEP or tag in INLINE_KEEP:
            attrs = {k: v for k, v in src.attrib.items() if k in KEEP_ATTRS}
            new = ET.SubElement(out, tag, attrs)
            self.children(src, new)
            return
        if tag in {"div", "section", "aside", "article", "header", "footer"}:
            attrs = {"class": "box"} if data_type in BOX_TYPES else {}
            new = ET.SubElement(out, "div", attrs)
            self.children(src, new)
            return
        # span, a, q, cite, and anything unknown: keep the text, drop the element.
        self.children(src, out)

    def figure_body(self, src: ET.Element, figure: ET.Element) -> None:
        """os-figure wrappers and <figure> both become one <figure>; captions inside it."""
        _append_text(figure, src.text)
        for child in src:
            tag = _local(child.tag)
            if tag == "figure":
                self.figure_body(child, figure)
            else:
                self.node(child, figure)
            _append_text(figure, child.tail)


def _content_root(xhtml: str) -> ET.Element:
    try:
        root = SafeET.fromstring(xhtml)
    except Exception as exc:
        raise RenderError("page XHTML could not be parsed") from exc
    for elem in root.iter():
        if elem.get("data-type") == "page":
            return elem
    body = next((e for e in root.iter() if _local(e.tag) == "body"), None)
    if body is None:
        raise RenderError("page XHTML has no body")
    return body


def attribution_lines(page: PageSource) -> list[tuple[str, str | None]]:
    """(text, link) pairs for the footer: what OpenStax's CC BY terms ask for.

    They are printed on the page, so they are part of what the models are shown (and of the
    request keys of recorded answers).
    """
    authors = ", ".join(page.authors) if page.authors else "OpenStax authors"
    return [
        (f"“{page.page_title}” from {page.book_title} by {authors}, OpenStax.", None),
        (f"Licensed under {page.license_name} ({page.license_short}).", page.license_url),
        ("Original page:", page.page_url),
        ("Access for free at openstax.org.", None),
        (
            "Changes: reformatted as a printable page for evaluating ReadableSTEM; image alt "
            "text left out of this print; no wording edited.",
            None,
        ),
        ("ReadableSTEM is not affiliated with or endorsed by OpenStax.", None),
    ]


def printable_html(page: PageSource, resolve_image: ImageResolver) -> str:
    """A simple printable HTML version of an OpenStax page, with an attribution footer.

    Keeps headings (at their published levels), paragraphs, lists, tables, MathML,
    figures with captions, and note/example boxes. Drops scripts, styles, iframes and
    links (their text stays). Pure function: images come from `resolve_image`.
    """
    printer = _Printer(page.content_url, resolve_image)
    doc = ET.Element("html", {"lang": "en"})
    head = ET.SubElement(doc, "head")
    ET.SubElement(head, "meta", {"charset": "utf-8"})
    ET.SubElement(head, "title").text = page.page_title
    ET.SubElement(head, "style").text = PRINT_CSS
    body = ET.SubElement(doc, "body")
    main = ET.SubElement(body, "main")
    printer.children(_content_root(page.xhtml), main)
    footer = ET.SubElement(body, "footer")
    for text, link in attribution_lines(page):
        line = ET.SubElement(footer, "p")
        line.text = text
        if link:
            line.text += " "
            ET.SubElement(line, "a", {"href": link}).text = link
    return "<!doctype html>\n" + ET.tostring(doc, encoding="unicode", method="html")


def footer_template(page: PageSource) -> str:
    """Running footer on every printed page (OpenStax asks print copies to carry it)."""
    text = html.escape(
        f"Access for free at openstax.org. {page.book_title} (OpenStax), {page.license_short}."
    )
    return (
        '<div style="font-size:8px;width:100%;text-align:center;color:#333;">'
        f'{text} Page <span class="pageNumber"></span> of <span class="totalPages"></span>'
        "</div>"
    )


def page_pdf(page: PageSource, images: ImageCache, *, paper: Paper = "Letter") -> bytes:
    """Print a page: headings, paragraphs, MathML, figures, captions, attribution."""
    return print_to_pdf(
        printable_html(page, images.data_uri), paper=paper, footer_html=footer_template(page)
    )
