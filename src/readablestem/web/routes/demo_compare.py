"""The demo beside its PDF (`GET /demo/compare`, public): a few pages of the stored demo's PDF,
each next to what it became and the questions a person would be asked about them. Before them,
what a screen reader says for the numbered equations, the figures and one heading.

Everything on it comes from the three files of `web/demo/` (`report.json`, `index.html`,
`source.pdf`); no model is asked and nothing is stored. `PAGES` says which pages
are shown. After the demo is converted again a page may no longer be in it: it is left out, and
`tests/test_demo_compare.py` fails until the choice is changed.

- **What a page became** is the demo file's own HTML between two page breaks, under the demo
  file's own stylesheet held to that box (`document_css`), so it looks as it does at `/demo`.
  Two things differ: headings are written at a lower level, so this page keeps one outline
  (they look as they do in the document), and a link to a part that is not shown goes to `/demo`.
- **Pictures** are drawn while the image is built (`write_pictures`), with the same code and
  MuPDF that would draw them here, so they cannot be older than either. One that is not there is
  drawn by the first request for it and kept (`_picture_bytes`). Only the pictures the page
  itself shows have an address, so a visitor cannot make the server draw anything else, or the
  same thing twice.
- **The first visitors after a start** wait while the page's parts are made, once for all of
  them (`web.once`). The page is then kept for everyone who is signed out (`public_page`).
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from markupsafe import Markup

from readablestem.core import triage
from readablestem.core.types import DocumentResult, Element, Fix, Kind
from readablestem.pipeline.speech import refresh_readings
from readablestem.web import listen, page_images, script_table
from readablestem.web.compare import region_pixels
from readablestem.web.deps import render
from readablestem.web.mathml import try_sanitize_mathml
from readablestem.web.once import made_once
from readablestem.web.page_cut import blocks
from readablestem.web.review import GROUP_KINDS, item_labels
from readablestem.web.routes.pages import hero, public_page
from readablestem.web.routes.review import LOOKS_RIGHT, pages_phrase, reject_words, why_asked
from readablestem.web.routes.split import render_item_region
from readablestem.web.sample import DEMO_DIR

router = APIRouter()

# What is shown side by side: pages of the PDF (from 1).
PAGES = (3, 8, 9)

PICTURES = "/demo/compare/pictures/"
# The addresses carry the version of the demo's files, so a new demo has new addresses.
CACHE_CONTROL = "public, max-age=86400"
# A picture of part of a page is shown at this many CSS pixels to the PDF's point.
SHOWN_PX_PER_PT = 1.6
# Written by the image build (`readablestem ops demo-pictures`), never committed.
PICTURES_DIR = DEMO_DIR / "pictures"
ROW_PX = 288  # a picture in the table is at most this wide
HEADING_BASE = 4  # the converted headings start here: the page has h1, h2 and h3 above them


@dataclass(frozen=True)
class Picture:
    url: str
    width: int
    height: int


@dataclass(frozen=True)
class Question:
    """One question of the review screen, as this page shows it."""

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
class Comparison:
    pages: list[ShownPage]
    rows: list[dict[str, Any]]  # `web/script_table.py`
    credit: dict[str, str]
    version: str
    css: str
    # The pictures of the page, by name: the page of the PDF, and the item on it if it is one.
    pictures: dict[str, tuple[int, str | None]]
    result: DocumentResult
    pdf: bytes


@made_once
def comparison() -> Comparison | None:
    """What the page shows of the stored demo; None when its files are not in this build."""
    files = [DEMO_DIR / name for name in ("report.json", "index.html", "source.pdf")]
    if not all(file.is_file() for file in files):
        return None
    raw = [file.read_bytes() for file in files]
    report, document = json.loads(raw[0]), raw[1].decode("utf-8")
    result = DocumentResult.model_validate({**report["result"], "html": ""})
    refresh_readings(result)
    version = hashlib.sha256(b"".join(raw)).hexdigest()[:12]
    builder = _Builder(result, version)
    converted = converted_pages(document)
    shown = [n for n in PAGES if n in converted and n - 1 in result.page_sizes]
    return Comparison(
        pages=builder.pages(shown, converted),
        rows=builder.rows(),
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

    def rows(self) -> list[dict[str, Any]]:
        """Every numbered equation, every figure, and the landing page's heading, with what is
        read of each."""
        found = [
            (element, fix)
            for fix in self.result.fixes
            if (element := self.elements.get(fix.element_id)) is not None
        ]
        equations = [self._equation_row(e, f) for e, f in found if e.equation_label]
        figures = [self._figure_row(e, f) for e, f in found if f.figure is not None]
        rows = [row for row in (*equations, *figures) if row is not None]
        return rows + hero()["rows"][-1:]

    def _equation_row(self, element: Element, fix: Fix) -> dict[str, Any] | None:
        if fix.equation is None:
            return None
        hear = listen.hear_for(
            "equation",
            speech=fix.equation.speech,
            text_layer=(element.text or "").strip(),
            mathml=fix.equation.mathml,
            text_unknown=listen.text_layer_unknown(element, fix),
        )
        mathml = try_sanitize_mathml(fix.equation.mathml)
        if hear is None or not hear.b or mathml is None:
            return None
        return {
            "label": f"Equation {element.equation_label}, page {element.page + 1}",
            "mathml": mathml,
            "pdf": [hear.b],
            "web": script_table.said_parts(hear.a),
            "note": "",
        }

    def _figure_row(self, element: Element, fix: Fix) -> dict[str, Any] | None:
        number = re.match(r"Figure [\d.]+", element.caption or "")
        name = number[0] if number else "A figure"
        picture = self._row_picture(element, fix, f"{name} as printed.")
        if fix.figure is None or picture is None:
            return None
        table = fix.figure.data_table
        return {
            "label": f"{name}, page {element.page + 1}",
            "picture": picture,
            "pdf": ["Nothing. The picture has no description."],
            "web": [(fix.figure.alt, False)],
            "note": script_table.points_note(table) if table else "",
        }

    def _row_picture(self, element: Element, fix: Fix, alt: str) -> dict[str, Any] | None:
        picture = self._item_picture(element, fix)
        if picture is None:
            return None
        height = round(picture.height * min(1.0, ROW_PX / picture.width))
        width = min(ROW_PX, picture.width)
        return {"src": picture.url, "width": width, "height": height, "alt": alt}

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
        """The questions about something on this page; one that covers several of the pages
        shown is asked once."""
        out = []
        waiting = triage.units(f for f in self._by_kind() if f.pending)
        for unit in sorted(waiting, key=self._kind_and_risk):
            here = [f for f in unit if self.elements[f.element_id].page + 1 == number]
            if here and unit[0].element_id not in asked:
                asked.add(unit[0].element_id)
                out.append(self._question(here[0], unit))
        return out

    def _by_kind(self) -> list[Fix]:
        """The items by kind, in the order the review ranks the kinds, each in reading order."""

        def place(fix: Fix) -> tuple[int, int, int]:
            element = self.elements[fix.element_id]
            return GROUP_KINDS.index(fix.kind), element.page, element.order

        return sorted((f for f in self.result.fixes if f.kind in GROUP_KINDS), key=place)

    @staticmethod
    def _kind_and_risk(unit: list[Fix]) -> tuple[int, int]:
        return GROUP_KINDS.index(unit[0].kind), triage.risk_rank(unit[0])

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
                f"Keep as a heading at level {fix.heading.level}",
                "A screen reader lists it with the other headings.",
            )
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
        """The optional items of a page; those with the same reason are named together."""
        named: dict[str, list[str]] = {}
        for f in self._by_kind():
            if f.optional_note and self.elements[f.element_id].page + 1 == number:
                named.setdefault(why_asked(f) or "", []).append(self._named(f))
        return [(" and ".join(names), why) for why, names in named.items()]


# --------------------------------------------------------------------------- the converted page

HEADING = re.compile(r"<(/?)h([1-6])(?=[\s>])")


def _lower_headings(html: str) -> str:
    """The page's HTML with its headings from `HEADING_BASE` down, none more than one level
    below the one before. `data-level` keeps the level of the document (`document_css`)."""
    levels = [int(level) for closes, level in HEADING.findall(html) if not closes]
    low, previous = min(levels, default=1), HEADING_BASE - 1
    lowered = []
    for level in levels:
        previous = min(HEADING_BASE + level - low, previous + 1, 6)
        lowered.append(previous)
    starts, ends = iter(lowered), iter(lowered)  # a heading holds no heading: same order

    def tag(mark: re.Match[str]) -> str:
        if mark[1]:
            return f"</h{next(ends)}"
        return f'<h{next(starts)} data-level="{mark[2]}"'

    return HEADING.sub(tag, html)


def converted_pages(document: str) -> dict[int, str]:
    """What each page of the PDF became, by page number: the HTML of a converted document
    between its page breaks. A paragraph or list that runs on is with the page it starts on."""
    pages: dict[int, list[str]] = {}
    for block in blocks(document):
        if block.last and not block.is_furniture and not block.is_break:
            pages.setdefault(block.first or block.last, []).append(block.html)
    return {number: _lower_headings("\n".join(parts)) for number, parts in pages.items()}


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

_DRAWN: dict[str, bytes] = {}
# One for each picture, so that whoever waits, waits for the picture they asked for.
_LOCKS: dict[str, threading.Lock] = {}
_ONE_AT_A_TIME = threading.Lock()


def _picture_bytes(shown: Comparison, name: str) -> bytes:
    """The picture, read or drawn by the first request for it and kept for the process. A
    finished one is handed out at once. Those the image build did not write are drawn one at a
    time, and requests for the same one wait for the one that draws it."""
    key = f"{shown.version}/{name}"
    if (png := _DRAWN.get(key)) is not None:
        return png
    with _LOCKS.setdefault(key, threading.Lock()):
        if key not in _DRAWN:
            try:
                _DRAWN[key] = _file(shown, name).read_bytes()
            except OSError:
                _DRAWN[key] = _draw(shown, name)
        return _DRAWN[key]


def _draw(shown: Comparison, name: str) -> bytes:
    page, element_id = shown.pictures[name]
    fix = shown.result.fix_for(element_id) if element_id else None
    with _ONE_AT_A_TIME, page_images.render_slot("demo-compare"):
        if fix is None:
            return page_images.render_page(shown.pdf, page)
        element = next(e for e in shown.result.elements if e.id == element_id)
        return render_item_region(shown.pdf, element, fix, shown.result.page_sizes.get(page))


def _file(shown: Comparison, name: str) -> Path:
    return PICTURES_DIR / shown.version / f"{name}.png"


def write_pictures() -> int:
    """Draw every picture of the page into `PICTURES_DIR`, for the image build; how many. One that
    fails is drawn once more, then an error names it: it could not be drawn for a visitor
    either."""
    shown = comparison()
    if shown is None:
        return 0
    for name in shown.pictures:
        file = _file(shown, name)
        file.parent.mkdir(parents=True, exist_ok=True)
        try:
            png = _draw(shown, name)
        except page_images.RenderFailed:  # a busy builder, perhaps: one bad moment stops no release
            try:
                png = _draw(shown, name)
            except page_images.RenderFailed as exc:
                raise RuntimeError(f"the demo's picture {name} was not drawn: {exc}") from exc
        file.write_bytes(png)
    return len(shown.pictures)


# --------------------------------------------------------------------------- routes


@router.get("/demo/compare")
def demo_compare(request: Request) -> Response:
    shown = comparison()
    if shown is None:
        return render(request, "demo_pending.html")
    return public_page(request, "demo_compare.html", {"shown": shown}, fixed=True)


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
        png = _picture_bytes(shown, name)
    except page_images.RenderFailed:
        raise HTTPException(status_code=503) from None
    return Response(png, media_type="image/png", headers={"Cache-Control": CACHE_CONTROL})
