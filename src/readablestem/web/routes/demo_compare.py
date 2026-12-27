"""The demo beside its PDF (`GET /demo/compare`, public): a few pages of the stored demo's PDF,
each next to what it became, the questions a person would be asked about them, and how a few
equations are read aloud from the PDF and from the converted page.

Everything on it comes from the three files of `web/demo/` (`report.json`, `index.html`,
`source.pdf`); no model is asked and nothing is stored. `PAGES` and `EQUATIONS` say which
parts are shown. After the demo is converted again an id here may no longer exist: the page
leaves that part out, and `tests/test_demo_compare.py` fails until the choice is changed.

- **What a page became** is the demo file's own HTML between two page breaks, under the demo
  file's own stylesheet held to that box (`document_css`), so it looks as it does at `/demo`.
  Two things differ: headings are written at a lower level, so this page keeps one outline
  (they look as they do in the document), and a link to a part that is not shown goes to `/demo`.
- **Pictures** are drawn once for the process and kept (`_draw`). Only the pictures the page
  itself shows have an address, so a visitor cannot make the server draw anything else, or
  the same thing twice.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass, field
from functools import cache
from html.parser import HTMLParser
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from markupsafe import Markup

from readablestem.core.types import DocumentResult, Element, Fix, Kind
from readablestem.pipeline.speech import refresh_readings
from readablestem.web import heading_groups, listen, page_images
from readablestem.web.compare import region_pixels
from readablestem.web.deps import render
from readablestem.web.mathml import try_sanitize_mathml
from readablestem.web.review import group_fixes, item_labels
from readablestem.web.routes.pages import public_page
from readablestem.web.routes.review import LOOKS_RIGHT, pages_phrase, reject_words, why_asked
from readablestem.web.routes.split import render_item_region
from readablestem.web.sample import DEMO_DIR

router = APIRouter()

# What is shown: pages of the PDF (from 1) and equations of the stored result (element ids).
PAGES = (4, 8, 9)
EQUATIONS = ("p3-e9", "p4-e6", "p8-e16")

PICTURES = "/demo/compare/pictures/"
# The addresses carry the version of the demo's files, so a new demo has new addresses.
CACHE_CONTROL = "public, max-age=86400"
# A picture of part of a page is shown at this many CSS pixels to the PDF's point.
SHOWN_PX_PER_PT = 1.6
HEADING_BASE = 4  # the converted headings start here: the page has h1, h2 and h3 above them


@dataclass(frozen=True)
class Picture:
    url: str
    width: int
    height: int


@dataclass(frozen=True)
class Question:
    """One decision the review screen would ask for, as this page shows it."""

    title: str
    where: str
    picture: Picture | None
    proposal: str
    mathml: Markup | None
    why: str
    answers: list[tuple[str, str]]  # what a person can answer, and what that does


@dataclass(frozen=True)
class ShownPage:
    number: int
    picture: Picture
    html: Markup
    questions: list[Question]
    notes: list[tuple[str, str]]  # optional items: what it is, why it is mentioned


@dataclass(frozen=True)
class Reading:
    element_id: str
    page: int
    picture: Picture
    mathml: Markup
    from_pdf: str
    from_page: str


@dataclass(frozen=True)
class Comparison:
    pages: list[ShownPage]
    readings: list[Reading]
    credit: dict[str, str]
    version: str
    css: str
    # The pictures of the page, by name: the page of the PDF, and the item on it if it is one.
    pictures: dict[str, tuple[int, str | None]]
    result: DocumentResult
    pdf: bytes


@cache
def comparison(
    folder: Path = DEMO_DIR,
    pages: tuple[int, ...] = PAGES,
    equations: tuple[str, ...] = EQUATIONS,
) -> Comparison | None:
    """What the page shows of a stored demo; None when its files are not in this build."""
    files = [folder / name for name in ("report.json", "index.html", "source.pdf")]
    if not all(file.is_file() for file in files):
        return None
    raw = [file.read_bytes() for file in files]
    report, document = json.loads(raw[0]), raw[1].decode("utf-8")
    result = DocumentResult.model_validate({**report["result"], "html": ""})
    refresh_readings(result)
    version = hashlib.sha256(b"".join(raw)).hexdigest()[:12]
    builder = _Builder(result, version)
    converted = converted_pages(document)
    shown = [n for n in pages if n in converted and n - 1 in result.page_sizes]
    return Comparison(
        pages=builder.pages(shown, converted),
        readings=builder.readings(equations),
        credit={key: str(value) for key, value in report["demo"].items() if value}
        | {"authors": ", ".join(report["demo"].get("authors") or [])},
        version=version,
        css=document_css(document),
        pictures=builder.pictures,
        result=result,
        pdf=raw[2],
    )


class _Builder:
    def __init__(self, result: DocumentResult, version: str) -> None:
        self.result = result
        self.version = version
        self.elements = {e.id: e for e in result.elements}
        self.labels = item_labels(result)
        self.pictures: dict[str, tuple[int, str | None]] = {}

    def pages(self, shown: list[int], converted: dict[int, str]) -> list[ShownPage]:
        html = _links_to_demo({n: converted[n] for n in shown})
        asked: set[str] = set()
        out = []
        for number in shown:
            width, height = self.result.page_sizes[number - 1]
            out.append(
                ShownPage(
                    number=number,
                    picture=self._picture(f"page-{number}", number - 1, None, width, height),
                    html=Markup(html[number]),  # our own committed demo file
                    questions=self._questions(number, asked),
                    notes=self._notes(number),
                )
            )
        return out

    def readings(self, equations: tuple[str, ...]) -> list[Reading]:
        out = []
        for element_id in equations:
            element, fix = self.elements.get(element_id), self.result.fix_for(element_id)
            if element is None or fix is None or fix.equation is None:
                continue
            hear = listen.hear_for(
                "equation",
                speech=fix.equation.speech,
                text_layer=(element.text or "").strip(),
                mathml=fix.equation.mathml,
                text_unknown=listen.text_layer_unknown(element, fix),
            )
            mathml = try_sanitize_mathml(fix.equation.mathml)
            picture = self._item_picture(element, fix)
            if hear is None or not hear.b or mathml is None or picture is None:
                continue
            out.append(Reading(element_id, element.page + 1, picture, mathml, hear.b, hear.a))
        return out

    def _picture(
        self, name: str, page: int, element_id: str | None, width: float, height: float
    ) -> Picture:
        self.pictures[name] = (page, element_id)
        url = f"{PICTURES}{name}.png?v={self.version}"
        return Picture(url, max(1, round(width)), max(1, round(height)))

    def _item_picture(self, element: Element, fix: Fix) -> Picture | None:
        size = self.result.page_sizes.get(element.page)
        pixels = region_pixels(element, fix.kind, size, max_side_px=page_images.REGION_MAX_SIDE_PX)
        if pixels is None or size is None:
            return None
        width, height = pixels
        # The picture is a clip of the page, drawn sharp: shown at one scale for them all.
        shown = (element.bbox[2] - element.bbox[0]) * SHOWN_PX_PER_PT
        scale = min(1.0, max(320.0, shown) / width)
        return self._picture(element.id, element.page, element.id, width * scale, height * scale)

    def _questions(self, number: int, asked: set[str]) -> list[Question]:
        """The decisions about something on this page; one that covers several of the pages
        shown is asked once."""
        out = []
        for group in group_fixes(self.result):
            for unit in group.units:
                here = [f for f in unit if self.elements[f.element_id].page + 1 == number]
                if here and unit[0].element_id not in asked:
                    asked.add(unit[0].element_id)
                    out.append(self._question(here[0], unit))
        return out

    def _question(self, fix: Fix, unit: list[Fix]) -> Question:
        element = self.elements[fix.element_id]
        words = reject_words(fix.kind, element, fix)
        title = self.labels.get(fix.element_id, "This item")
        proposal = ""
        accept = (LOOKS_RIGHT, "The student page keeps it as it is.")
        why = why_asked(fix) or ""
        if fix.kind is Kind.HEADING and fix.heading is not None:
            title = f"Is “{fix.heading.text}” a heading?"
            proposal = f"A heading at level {fix.heading.level}: “{fix.heading.text}”."
            accept = (
                f"Keep as {'headings' if len(unit) > 1 else 'a heading'} at level "
                f"{fix.heading.level}",
                "A screen reader lists it with the other headings.",
            )
            if len(unit) > 1:
                why = f"{why} {heading_groups.advice(self.result, unit).fact}".strip()
        elif fix.figure is not None:
            proposal = f"Alt text: “{fix.figure.alt}”"
        elif fix.equation is not None and (said := listen.speakable(fix.equation.speech)):
            proposal = f"Read aloud roughly as “{said}”."
        where = pages_phrase([self.elements[f.element_id].page + 1 for f in unit]) + "."
        return Question(
            title=title,
            where=f"{where} One answer covers them all." if len(unit) > 1 else where,
            picture=self._item_picture(element, fix),
            proposal=proposal,
            mathml=try_sanitize_mathml(fix.equation.mathml) if fix.equation else None,
            why=why,
            answers=[accept, (words.button, words.consequence)],
        )

    def _named(self, fix: Fix) -> str:
        """A heading by its words, which a reader can find on the page; else the label."""
        if fix.kind is Kind.HEADING and fix.heading is not None:
            return f"“{fix.heading.text}”"
        return self.labels.get(fix.element_id, "This item")

    def _notes(self, number: int) -> list[tuple[str, str]]:
        return [
            (self._named(f), why_asked(f) or "")
            for group in group_fixes(self.result)
            for f in group.optional
            if self.elements[f.element_id].page + 1 == number
        ]


# --------------------------------------------------------------------------- the converted page

VOID = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "wbr"})
# The document's own furniture between its pages: contents list, first notice, last section.
FURNITURE = frozenset({"pagebreak", "toc", "checked-notice", "about"})
PAGE_BREAK = re.compile(r"pagebreak-(\d+)")


@dataclass
class _Page:
    parts: list[str] = field(default_factory=list)
    levels: list[int] = field(default_factory=list)  # the levels of its headings, in order


class _Pages(HTMLParser):
    """The children of `<main>`, as written, under the page break they follow. A heading's
    tags are left as `{hN}` marks for `_lower_headings`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.pages: dict[int, _Page] = {}
        self._page: _Page | None = None
        self._depth = -1  # inside <main>: how many elements are open
        self._skip = False  # inside a piece of furniture

    def _write(self, text: str) -> None:
        if self._depth >= 0 and self._page is not None and not self._skip:
            self._page.parts.append(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "main":
            self._depth = 0
            return
        if self._depth < 0:
            return
        values = dict(attrs)
        if self._depth == 0:
            self._skip = bool(FURNITURE & set((values.get("class") or "").split()))
        if found := PAGE_BREAK.fullmatch(values.get("id") or ""):
            self._page = self.pages.setdefault(int(found[1]), _Page())
        text = (self.get_starttag_text() or "").replace("{", "&#123;")
        if re.fullmatch("h[1-6]", tag):
            if self._page is not None and not self._skip:
                self._page.levels.append(int(tag[1]))
            text = f'{{{tag}}} data-level="{tag[1]}"{text[3:]}'
        self._write(text)
        if tag not in VOID:
            self._depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._write(self.get_starttag_text() or "")

    def handle_endtag(self, tag: str) -> None:
        if self._depth < 0 or tag in VOID:
            return
        if self._depth == 0:  # </main>
            self._depth = -1
            return
        self._write(f"{{/{tag}}}" if re.fullmatch("h[1-6]", tag) else f"</{tag}>")
        self._depth -= 1

    def handle_data(self, data: str) -> None:
        # A brace of the document's text can never be read as a heading mark.
        self._write(data.replace("{", "&#123;"))

    def handle_entityref(self, name: str) -> None:
        self._write(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._write(f"&#{name};")


def _lower_headings(page: _Page) -> str:
    """The page's HTML with its headings from `HEADING_BASE` down, none more than one level
    below the one before. `data-level` keeps the level of the document (`document_css`)."""
    low = min(page.levels, default=1)
    levels, previous = [], HEADING_BASE - 1
    for level in page.levels:
        previous = min(HEADING_BASE + level - low, previous + 1, 6)
        levels.append(previous)
    starts, ends = iter(levels), iter(levels)  # a heading holds no heading: same order

    def tag(mark: re.Match[str]) -> str:
        return f"</h{next(ends)}>" if mark[1] else f"<h{next(starts)}"

    return re.sub(r"\{(/?)h[1-6]\}", tag, "".join(page.parts))


def converted_pages(document: str) -> dict[int, str]:
    """What each page of the PDF became, by page number: the HTML of a converted document
    between its page breaks. A paragraph or list that runs on is with the page it starts on."""
    parser = _Pages()
    parser.feed(document)
    parser.close()
    return {number: _lower_headings(page) for number, page in parser.pages.items()}


def _links_to_demo(pages: dict[int, str]) -> dict[int, str]:
    here = set(re.findall(r'\bid="([^"]+)"', "".join(pages.values())))

    def link(found: re.Match[str]) -> str:
        return found[0] if found[1] in here else f'href="/demo#{found[1]}"'

    return {n: re.sub(r'\bhref="#([^"]*)"', link, html) for n, html in pages.items()}


def document_css(document: str) -> str:
    """The converted document's own stylesheet, held to the `.converted` boxes of this page by
    CSS nesting: what it says of `body` is about the box, and what it says of a heading
    is about the heading's level in the document (`_lower_headings`)."""
    css = "\n".join(re.findall(r"<style>(.*?)</style>", document, re.S))
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"(?<![\w.#-])body(?=\s*\{)", "&", css)
    css = re.sub(r"(?<![\w.#-])h([1-6])(?=\s*[,{])", r'[data-level="\1"]', css)
    return f".converted {{\n{css}\n}}\n"


# --------------------------------------------------------------------------- the pictures

_LOCK = threading.Lock()
_DRAWN: dict[str, bytes] = {}


def _draw(shown: Comparison, name: str) -> bytes:
    """The picture, drawn by the first request for it and kept for the process. One at a
    time: requests that arrive together wait for the one that draws."""
    key = f"{shown.version}/{name}"
    with _LOCK:
        if key not in _DRAWN:
            page, element_id = shown.pictures[name]
            fix = shown.result.fix_for(element_id) if element_id else None
            with page_images.render_slot("demo-compare"):
                if fix is None:
                    _DRAWN[key] = page_images.render_page(shown.pdf, page)
                else:
                    element = next(e for e in shown.result.elements if e.id == element_id)
                    size = shown.result.page_sizes.get(page)
                    _DRAWN[key] = render_item_region(shown.pdf, element, fix, size)
        return _DRAWN[key]


# --------------------------------------------------------------------------- routes


@router.get("/demo/compare")
def demo_compare(request: Request) -> Response:
    shown = comparison()
    if shown is None:
        return render(request, "demo_pending.html")
    return public_page(request, "demo_compare.html", {"shown": shown})


@router.get("/demo/compare/document.css")
def demo_compare_css() -> Response:
    shown = comparison()
    if shown is None:
        raise HTTPException(status_code=404)
    return Response(shown.css, media_type="text/css", headers={"Cache-Control": CACHE_CONTROL})


@router.get("/demo/compare/pictures/{name}.png")
def demo_compare_picture(name: str) -> Response:
    """A picture the page shows; any other name is a 404 and draws nothing."""
    shown = comparison()
    if shown is None or name not in shown.pictures:
        raise HTTPException(status_code=404)
    try:
        png = _draw(shown, name)
    except page_images.RenderFailed:
        raise HTTPException(status_code=503) from None
    return Response(png, media_type="image/png", headers={"Cache-Control": CACHE_CONTROL})
