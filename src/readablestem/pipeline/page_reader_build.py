"""The page reader's answer as one page of elements and fixes (`image_page.Built`).

`page_reader_answer` gives the answer as nodes; this module lands them where an image page's
blocks land today, through the same builder (`image_page._Builder`) and the same checks, so
everything after it (the equation step reading each display equation's crop, the heading
step, the review) is unchanged:

- headings, paragraphs and list items become elements with the image-page tier
  (`image_page._prose_fix`); a list item's printed marker (`data-label`) is its `list_marker`,
  any other block's `data-label` is put back at the start of its text; `pre` is a preformatted
  paragraph; `aside` a paragraph with the role "aside"; a theorem, definition or proof block
  is its own paragraphs (its label is in their text);
- maths is converted by the existing path (`equation_step`): `\\( \\)` is an inline equation
  element in the text, `\\[ \\]` on its own is a display equation element (read again from its
  crop like every image-page equation), `\\cancel` and `\\boxed` stay in the LaTeX;
- a table is a grid through `table_step.grid_from_output` and its structure checks
  (`image_page._add_table`); a cell that is all maths or mixes words and maths keeps the maths
  as maths (a mixed cell is one LaTeX line with `\\text{}` around its words);
- a figure is today's `FigureFix`: the summary is the alt text, the long description and the
  facts are its long description (a formula in them is read as its speech text), `table.data`
  is its data table; `data-enough="no"` is a decision (`description_not_enough`);
- text marks: `del` and `\\cancel` are the struck run, `strong`, `em`, `code`, `mark`, `br`,
  `blank` and `checkbox` are runs of their kinds; `data-medium` is pushed down to the elements
  of the block it is on (`Element.medium`); `data-src` is kept on the element as a hint, and
  places it (a box in the page picture, or the boxes of the text-layer lines it names);
- doubts: `\\unsure{best}{other}` in maths becomes the symbol's alternatives
  (`reading_alternatives`, widened to the whole number or symbol) when it can be placed; a
  `mark.unsure` in text is an "unsure" run with the other reading. A doubt with no other
  reading (the reader said the writing is unclear), one that cannot be placed and one over
  the cap is a required decision on its element (`reader_doubt`), never dropped; and a doubt
  on an element whose fix is made later (a heading, a display equation) is carried as
  `DOUBT_REASON` for `add_doubt_checks` to turn into that decision;
- transcriber's notes: a `span.tn` in a paragraph, list item or text cell is an anchored note
  of its element or cell (`Element.notes`, `TableCell.notes`: the words stay out of its text);
  one standing alone after a heading, `pre`, display maths, a glossary entry, a table or a figure
  is that block's note at its end (the first block of the page, when it comes first); `data-kind`
  "look" or else "slip" (`core.types.Note`); the renderer writes them (`inline_text`,
  `assemble`). `left_out` and the rest of the report stay in the report; each `unreadable` entry
  is a figure element with the same required decision as a region of ink nothing accounts for;
- `data-medium` on words inside a block of another medium is an inline `handwritten` run; on a
  block (or on all of one block's words) it is the element's `medium`; `pre data-kind` is
  `Element.code_kind` ("algorithm" or "program", none: program).

All counts are numbers (`Built.record.reader`); no text of the page is in them.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from readablestem.core import triage
from readablestem.core.types import (
    BBox,
    Check,
    CropRead,
    Element,
    Fact,
    FigureFix,
    Fix,
    ImagePageRecord,
    Kind,
    ReadingAlternatives,
    Note,
    Run,
    Status,
    TableGrid,
    TYPE_OF_ROLE,
    inline_marker,
)
from readablestem.pipeline import (
    equation_step,
    figure_details,
    image_page,
    inline_text,
    layout,
    reading_alternatives,
    table_step,
)
from readablestem.pipeline.image_page import Block, Built, _Builder
from readablestem.pipeline.page_reader import LayerLine, ReaderPage
from readablestem.pipeline.page_reader_answer import Answer, Node, Report
from readablestem.pipeline.page_reader_figures import Look
from readablestem.pipeline.validate import check_alt, clean_alt, has_errors

DOUBT_REASON = "page_reader_doubt"
DOUBT_CHECK = "page_reader.doubt"
DOUBT_CODE = "reader_doubt"
NOT_ENOUGH_CHECK = figure_details.NOT_ENOUGH_CHECK
NOT_ENOUGH_CODE = figure_details.NOT_ENOUGH_CODE
MAX_TEXT_DOUBTS = 6  # doubts on one block's words that stay runs; the rest are a decision
MAX_SOURCE_HINT = 120

_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_INLINE = frozenset({"em", "strong", "span", "mark", "del", "code", "br"})
_MATH = re.compile(r"\\\((.+?)\\\)|\\\[(.+?)\\\]", re.DOTALL)
_STYLE_RUNS = {"strong": "strong", "em": "emphasis", "code": "code", "mark": "highlight"}


# --------------------------------------------------------------------------- the pieces


@dataclass
class Piece:
    """One answer and the request it answered (a page read whole is one piece; a page read in
    two halves is two, top first)."""

    answer: Answer
    request: ReaderPage
    # The answer's own text (the figure call quotes each figure as the answer wrote it).
    text: str = ""
    # What the figure call did for each figure of the answer, by the node that stands in it
    # (`page_reader_figures.refine`).
    looks: dict[int, Look] = field(default_factory=dict)


@dataclass
class PageReport:
    """What the reader said about the page besides its content, in memory (the texts are the
    model's own words about the page; the record carries only their counts)."""

    page_label: str | None = None
    left_out: list[dict[str, str]] = field(default_factory=list)
    unreadable: list[dict[str, str]] = field(default_factory=list)
    too_dense: list[dict[str, str]] = field(default_factory=list)
    logical_pages: list[dict[str, str]] = field(default_factory=list)
    continues_from_previous: bool = False
    continues_to_next: bool = False
    reviewer_notes: list[str] = field(default_factory=list)


def _holds_notes(element: Element) -> bool:
    """A block of the page's content (not an inline formula, not the region standing for the
    page's own picture or one it left out)."""
    return (
        element.display != "inline"
        and not image_page.is_original(element)
        and image_page.IMAGE_PAGE_OMISSION_REASON not in element.reasons
    )


def inline_hosts(element: Element) -> bool:
    """Is a note of this element anchored in its words (`inline_text.hosts_notes`)?"""
    return inline_text.hosts_notes(element)


def merged_report(pieces: Sequence[Piece]) -> PageReport:
    """The reports of a page's pieces as one (a page's top half says whether it continues from
    the previous page, its bottom half whether it continues to the next)."""
    out = PageReport()
    for index, piece in enumerate(pieces):
        report: Report = piece.answer.report
        out.page_label = out.page_label or report.page_label
        out.left_out += report.left_out
        out.unreadable += report.unreadable
        out.too_dense += report.too_dense
        out.logical_pages += report.logical_pages
        out.reviewer_notes += report.reviewer_notes
        if index == 0:
            out.continues_from_previous = report.continues_from_previous
        if index == len(pieces) - 1:
            out.continues_to_next = report.continues_to_next
    return out


# ------------------------------------------------------------------------------ placing

_BOX = re.compile(
    r"box:\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)"
)
_LINE = re.compile(r"L(\d+)(?:\s*-\s*L?(\d+))?")


def _units_of_box(
    box: tuple[float, float, float, float], piece: Piece
) -> tuple[int, int, int, int] | None:
    """A box in the picture the model saw, as thousandths of the whole page's picture."""
    width, height = piece.request.whole_size
    if width <= 0 or height <= 0:
        return None
    x0, y0, x1, y1 = box
    y0, y1 = y0 + piece.request.offset_y, y1 + piece.request.offset_y
    units = (
        round(x0 / width * 1000),
        round(y0 / height * 1000),
        round(x1 / width * 1000),
        round(y1 / height * 1000),
    )
    return units


def _units_of_lines(
    numbers: list[int], layer: Sequence[LayerLine], frame: BBox
) -> tuple[int, int, int, int] | None:
    by_number = {line.number: line for line in layer}
    lines = [by_number[n] for n in numbers if n in by_number]
    fx0, fy0, fx1, fy1 = frame
    if not lines or fx1 <= fx0 or fy1 <= fy0:
        return None
    x0 = min(line.bbox[0] for line in lines)
    y0 = min(line.bbox[1] for line in lines)
    x1 = max(line.bbox[2] for line in lines)
    y1 = max(line.bbox[3] for line in lines)
    return (
        round((x0 - fx0) / (fx1 - fx0) * 1000),
        round((y0 - fy0) / (fy1 - fy0) * 1000),
        round((x1 - fx0) / (fx1 - fx0) * 1000),
        round((y1 - fy0) / (fy1 - fy0) * 1000),
    )


def place(src: str | None, piece: Piece, frame: BBox) -> tuple[int, int, int, int] | None:
    """Where a block says it came from (`data-src`), as a box in thousandths of the page, or
    None when it names nothing that can be found (the block then has the page's box)."""
    if not src:
        return None
    box = _BOX.search(src)
    if box is not None:
        x0, y0, x1, y1 = (float(v) for v in box.groups())
        return _units_of_box((x0, y0, x1, y1), piece)
    numbers: list[int] = []
    for part in src.split(","):
        found = _LINE.fullmatch(part.strip())
        if found is None:
            continue
        first = int(found.group(1))
        last = int(found.group(2)) if found.group(2) else first
        if 0 < first <= last <= first + 500:
            numbers.extend(range(first, last + 1))
    return _units_of_lines(numbers, piece.request.layer, frame) if numbers else None


# ------------------------------------------------------------------------------- maths


@dataclass
class _Doubt:
    symbol: str
    alt: str
    start: int  # where `symbol` starts in the clean LaTeX


def _group(text: str, at: int) -> tuple[str, int] | None:
    """The balanced `{...}` group that opens at `text[at]`: its inside and the index after it."""
    if at >= len(text) or text[at] != "{":
        return None
    depth = 0
    for index in range(at, len(text)):
        char = text[index]
        if char == "\\":
            continue
        if char == "{" and (index == 0 or text[index - 1] != "\\"):
            depth += 1
        elif char == "}" and text[index - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[at + 1 : index], index + 1
    return None


def strip_unsure(latex: str) -> tuple[str, list[_Doubt]]:
    r"""`latex` without its `\unsure{best}{other}` marks (the best reading stays) and the doubts
    they were, with where each best reading starts in the clean string."""
    out: list[str] = []
    doubts: list[_Doubt] = []
    at = 0
    length = 0
    while True:
        found = latex.find("\\unsure", at)
        if found < 0:
            out.append(latex[at:])
            break
        out.append(latex[at:found])
        length += found - at
        first = _group(latex, found + len("\\unsure"))
        second = _group(latex, first[1]) if first else None
        if first is None or second is None:
            out.append("\\unsure")  # not a mark: left as written (the converter refuses it)
            length += len("\\unsure")
            at = found + len("\\unsure")
            continue
        best, inner = strip_unsure(first[0])
        for doubt in inner:
            doubts.append(_Doubt(doubt.symbol, doubt.alt, doubt.start + length))
        other, _ = strip_unsure(second[0])
        doubts.append(_Doubt(best, other.strip(), length))
        out.append(best)
        length += len(best)
        at = second[1]
    return "".join(out), doubts


def _widened(clean: str, doubt: _Doubt) -> _Doubt:
    """A doubt about one digit of a number is about the whole number, one about a letter is
    about the letter with its subscript or prime: the other reading is then the whole other
    number or symbol."""
    start, end = doubt.start, doubt.start + len(doubt.symbol)
    if not doubt.alt or not doubt.symbol:
        return doubt
    if re.fullmatch(r"[0-9.]+", doubt.symbol):
        left, right = start, end
        while left > 0 and clean[left - 1] in "0123456789.":
            left -= 1
        while right < len(clean) and clean[right] in "0123456789.":
            right += 1
        if (left, right) != (start, end):
            return _Doubt(clean[left:right], clean[left:start] + doubt.alt + clean[end:right], left)
        return doubt
    if re.fullmatch(r"[A-Za-z]|\\[A-Za-z]+", doubt.symbol):
        tail = re.match(r"(?:_\{[^{}]*\}|_[A-Za-z0-9]|'+)+", clean[end:])
        if tail:
            return _Doubt(doubt.symbol + tail.group(), doubt.alt + tail.group(), start)
    return doubt


def _occurrence(clean: str, doubt: _Doubt) -> int:
    found = 1
    while (span := reading_alternatives.find_symbol(clean, doubt.symbol, found)) is not None:
        if span[0] == doubt.start:
            return found
        found += 1
    return 0


def _alternatives(
    stored: str, clean: str, doubts: list[_Doubt], display: Literal["inline", "block"]
) -> tuple[ReadingAlternatives | None, int]:
    """The alternatives of a reading made from `clean` and stored as `stored`, and how many
    of the doubts they hold."""
    named = [
        reading_alternatives.Doubt(w.symbol, _occurrence(clean, w), [w.alt])
        for w in (_widened(clean, d) for d in doubts if d.alt and d.symbol)
    ]
    named = [d for d in named if d.occurrence]
    result = reading_alternatives.resolve_doubts(stored, named, display)
    return result, (len(result.symbols) if result else 0)


def _carrier(units: tuple[int, int, int, int] | None = None, **fields: object) -> Block:
    """A `Block` used only to hand a box, a label and a grid to the image-page builder's own
    functions (its schema is the model's output schema of the image-page path; nothing here
    changes it)."""
    x0, y0, x1, y1 = units or (0, 0, 0, 0)
    base: dict[str, object] = {
        "kind": "paragraph",
        "x0": x0,
        "y0": y0,
        "x1": x1,
        "y1": y1,
        "confidence": "high",
        "level": 0,
        "marker": "",
        "runs": [],
        "latex": "",
        "label": "",
        "description": "",
        "caption": "",
        "rows": [],
    }
    base.update(fields)
    return Block.model_validate(base)


# ------------------------------------------------------------------------------ the text


@dataclass
class _Text:
    """The words of a block: its text (inline equations as markers), the runs on it, the
    inline equation elements and what became of its doubts."""

    text: str = ""
    runs: list[Run] = field(default_factory=list)
    equations: list[Element] = field(default_factory=list)
    invalid: int = 0
    doubts: int = 0  # asked about in words or maths
    landed: int = 0
    decided: int = 0  # doubts that must be a decision on this block
    medium: str | None = None
    context: str | None = None  # the medium of the block the words are in
    notes: list[Note] = field(default_factory=list)  # anchored in `text` as it grows
    unconverted: int = 0
    raw: bool = False  # code: whitespace is kept as printed

    def add(self, piece: str) -> None:
        if not piece:
            return
        if not self.raw and piece[0].isspace() and (not self.text or self.text[-1].isspace()):
            piece = piece.lstrip()
        self.text += piece

    def run(self, kind: str, start: int, alt: str = "") -> None:
        end = len(self.text)
        if end > start:
            self.runs.append(Run(kind=kind, start=start, end=end, alt=alt))  # ty: ignore[invalid-argument-type]


class _Walker:
    def __init__(self, builder: _Builder, pieces: Sequence[Piece], counts: Counter[str]) -> None:
        self.builder = builder
        self.pieces = list(pieces)
        self.counts = counts
        self.piece = self.pieces[0]
        # Notes of a block that holds nothing else, before any block of the page has come:
        # they go on the first block. Every other note is placed by the block it is found in,
        # which passes a list of its own to whatever reads the words under it (`plain`), so
        # no note waits in a list that only some blocks empty.
        self.leading: list[tuple[str, str]] = []

    # -- inline -----------------------------------------------------------------------

    def inline(self, children: Sequence[Node | str], parent_id: str, box: BBox, out: _Text) -> None:
        for child in children:
            if isinstance(child, str):
                self._words(child, parent_id, box, out)
            else:
                self._inline_node(child, parent_id, box, out)

    def _words(self, text: str, parent_id: str, box: BBox, out: _Text) -> None:
        at = 0
        for found in _MATH.finditer(text):
            self._plain(text[at : found.start()], out)
            self._math(
                found.group(1) if found.group(1) is not None else found.group(2),
                parent_id,
                box,
                out,
            )
            at = found.end()
        self._plain(text[at:], out)

    def _plain(self, text: str, out: _Text) -> None:
        out.add(image_page.scrub(text) if out.raw else re.sub(r"\s+", " ", image_page.scrub(text)))

    def _math(self, latex: str, parent_id: str, box: BBox, out: _Text) -> None:
        clean, doubts = strip_unsure(latex)
        element = image_page._inline_equation(clean, parent_id, box, self.builder, _carrier())
        out.doubts += len(doubts)
        if element is None:
            out.invalid += 1
            out.unconverted += 1
            out.decided += len(doubts)
            literal = image_page._clean_literal(clean)
            out.add(f"[{literal}]" if literal else "")
            return
        fix = self.builder.fixes[element.id]
        assert fix.equation is not None
        alternatives, placed = (
            _alternatives(fix.equation.latex, clean, doubts, "inline") if doubts else (None, 0)
        )
        if alternatives is not None:
            element = element.model_copy(update={"alternatives": alternatives})
        out.landed += placed
        if len(doubts) > placed:
            fix.checks = [*fix.checks, _doubt_check()]
            fix.status = Status.NEEDS_REVIEW
            triage.ask_if_checked(fix)
            out.decided += len(doubts) - placed
        out.equations.append(element)
        out.add(inline_marker(element.id))

    def _inline_node(self, node: Node, parent_id: str, box: BBox, out: _Text) -> None:
        tag = node.tag
        if tag == "br":
            start = len(out.text)
            out.add(" ")
            out.run("break", start)
            return
        if tag in {"span", "p"} and "tn" in node.classes:
            if found := self._note_of(node):
                out.notes.append(Note(at=len(out.text), text=found[1], kind=found[0]))  # ty: ignore[invalid-argument-type]
            return
        if tag == "span" and "blank" in node.classes:
            self._mark_gap(out, "blank", "____")
            return
        if tag == "span" and "checkbox" in node.classes:
            self._mark_gap(out, "checkbox", "☐")
            return
        start = len(out.text)
        if tag == "mark" and "unsure" in node.classes:
            self.inline(node.children, parent_id, box, out)
            out.doubts += 1
            alt = image_page._clean_literal(node.attrs.get("data-alt", ""))
            out.run("unsure", start, alt)
            if len(out.text) > start:
                out.landed += 1
            else:
                out.decided += 1
            return
        self.inline(node.children, parent_id, box, out)
        if tag == "del":
            out.run("deleted", start)
        elif tag in _STYLE_RUNS:
            out.run(_STYLE_RUNS[tag], start)
        if node.attrs.get("data-medium") == "handwritten" and out.context != "handwritten":
            out.run("handwritten", start)

    def _mark_gap(self, out: _Text, kind: str, glyph: str) -> None:
        if out.text and not out.text[-1].isspace():
            out.add(" ")
        start = len(out.text)
        out.text += glyph
        out.run(kind, start)

    def _note_of(self, node: Node) -> tuple[str, str] | None:
        """A transcriber's note's kind ("slip", unless `data-kind` says "look") and words, or
        None when it has none. A note inside it is part of it: one note, all its words."""
        text = image_page._clean_literal("".join(self.plain(c) for c in node.children))
        if not text:
            return None
        return ("look" if node.attrs.get("data-kind") == "look" else "slip"), text

    def _counted(self, kind: str, host: str) -> None:
        self.counts["notes"] += 1
        self.counts[f"notes_{kind}"] += 1
        self.counts[f"notes_on_{host}"] += 1

    def _hang(self, notes: Sequence[tuple[str, str]]) -> None:
        """Notes that stand alone: the note of the block before them, at its end (of the
        first block of the page when none is before)."""
        if not notes:
            return
        elements = self.builder.elements
        at = next((i for i in range(len(elements) - 1, -1, -1) if _holds_notes(elements[i])), None)
        if at is None:
            self.leading.extend(notes)
            return
        host = elements[at]
        end = len(host.text or "") if inline_hosts(host) else 0
        for kind, _ in notes:
            self._counted(kind, host.kind.value)
        elements[at] = host.model_copy(
            update={
                "notes": [
                    *host.notes,
                    *(Note(at=end, text=t, kind=k) for k, t in notes),  # ty: ignore[invalid-argument-type]
                ]
            }
        )

    def place_leading(self) -> None:
        """Notes found before any block of the page: the first block's, at its start."""
        if not self.leading:
            return
        elements = self.builder.elements
        at = next((i for i, e in enumerate(elements) if _holds_notes(e)), None)
        if at is None:
            self.counts["notes_unplaced"] += len(self.leading)
            return
        host = elements[at]
        for kind, _ in self.leading:
            self._counted(kind, host.kind.value)
        elements[at] = host.model_copy(
            update={
                "notes": [
                    *(Note(at=0, text=t, kind=k) for k, t in self.leading),  # ty: ignore[invalid-argument-type]
                    *host.notes,
                ]
            }
        )

    def notes_in(self, node: Node, sink: list[tuple[str, str]]) -> None:
        """Every note under a node (or the node), outermost only, onto `sink`: for words that
        no block reads (what a tag the builder has no block for holds)."""
        if _is_note(node):
            if found := self._note_of(node):
                sink.append(found)
            return
        for child in node.children:
            if isinstance(child, Node):
                self.notes_in(child, sink)

    def plain(
        self, node: Node | str, sink: list[tuple[str, str]] | None = None, *, maths: bool = False
    ) -> str:
        """The words under a node with maths as its speech (for text that has no place for a
        formula: a note). With `maths` (a figure's description) a formula that converts stays
        as `\\( \\)` LaTeX, which the page writes as maths (`figure_details`). A note under
        it goes onto `sink`, for the block that reads these words to place; with no `sink`
        (the words of a note itself) it is words like the rest."""
        if isinstance(node, str):
            return self._kept(node) if maths else self._spoken(node)
        if sink is not None and _is_note(node):
            if found := self._note_of(node):
                sink.append(found)
            return ""
        if node.tag == "br":
            return " "
        return "".join(self.plain(c, sink, maths=maths) for c in node.children)

    def _spoken(self, text: str) -> str:
        pieces: list[str] = []
        at = 0
        for found in _MATH.finditer(text):
            pieces.append(text[at : found.start()])
            latex = found.group(1) if found.group(1) is not None else found.group(2)
            clean, doubts = strip_unsure(latex)
            cleaned = equation_step.read_latex(clean)
            mathml, _ = equation_step._convert(cleaned, "inline")
            speech = equation_step._speech(mathml)[0] if mathml is not None else ""
            self.counts["description_maths"] += 1
            self.counts["description_doubts"] += len(doubts)
            pieces.append(f" {speech or image_page._clean_literal(clean)} ")
            at = found.end()
        pieces.append(text[at:])
        return "".join(pieces)

    def _kept(self, text: str) -> str:
        """Words of a figure's description with each formula kept as maths: `\\(LaTeX\\)`
        read as an inline formula is (`equation_step.inline_reading`); one that does not
        convert stays as its LaTeX (counted, as an unconverted formula is)."""
        pieces: list[str] = []
        at = 0
        for found in _MATH.finditer(text):
            pieces.append(text[at : found.start()])
            latex = found.group(1) if found.group(1) is not None else found.group(2)
            clean, doubts = strip_unsure(latex)
            reading = equation_step.inline_reading(clean)
            self.counts["description_maths"] += 1
            self.counts["description_doubts"] += len(doubts)
            if reading is None:
                self.counts["unconverted"] += 1
                self.counts["description_unconverted"] += 1
            kept = reading[0] if reading is not None else image_page._clean_literal(clean)
            pieces.append(f" \\({kept}\\) " if kept else " ")
            at = found.end()
        pieces.append(text[at:])
        return "".join(pieces)

    # -- blocks -----------------------------------------------------------------------

    def blocks(self, children: Sequence[Node | str], ctx: _Ctx) -> None:
        pending: list[Node | str] = []
        for child in children:
            if isinstance(child, str) or child.tag in _INLINE:
                pending.append(child)
                continue
            self._loose(pending, ctx)
            pending = []
            self.block(child, ctx)
        self._loose(pending, ctx)

    def _loose(self, pending: list[Node | str], ctx: _Ctx) -> None:
        """Words that stand between blocks: a paragraph of their own."""
        has_words = any(c.strip() if isinstance(c, str) else c.tag != "br" for c in pending)
        if has_words:
            self.text_block(Node("p", children=list(pending)), Kind.PARAGRAPH, ctx)

    def block(self, node: Node, ctx: _Ctx) -> None:
        medium = node.attrs.get("data-medium") or ctx.medium
        inner = _Ctx(medium, ctx.level, ctx.role)
        tag = node.tag
        if tag in _HEADINGS:
            self.text_block(node, Kind.HEADING, inner, level=int(tag[1]))
        elif tag == "p":
            if "tn" in node.classes:
                if found := self._note_of(node):
                    self._hang([found])
            else:
                self.paragraph(node, inner)
        elif tag in {"ul", "ol"}:
            self.list_block(node, inner, ordered=tag == "ol")
        elif tag == "li":
            self.list_item(node, inner, ordered=False, index=1)
        elif tag == "table":
            self.table(node, inner)
        elif tag == "pre":
            self.pre(node, inner)
        elif tag == "aside":
            self.blocks(node.children, _Ctx(medium, ctx.level, "aside"))
        elif tag == "figure":
            self.figure(node, inner)
        elif tag == "dl":
            self.definitions(node, inner)
        elif tag in {"div", "details", "thead", "tbody", "tr", "td", "th", "dd", "dt", "summary"}:
            children = self._labelled(node)
            self.blocks(children, inner)
        else:  # (`caption` and `figcaption` outside what holds them, and every other tag, hold
            # no block; a note in one is the note of the block before it)
            found: list[tuple[str, str]] = []
            self.notes_in(node, found)
            self._hang(found)

    def _labelled(self, node: Node) -> list[Node | str]:
        """The children of a block whose printed label (`data-label`) is put back at the start
        of its first text."""
        label = image_page._clean_literal(node.attrs.get("data-label", ""))
        if not label:
            return list(node.children)
        children = list(node.children)
        for child in children:
            if isinstance(child, Node) and child.tag not in _INLINE:
                child.children.insert(0, f"{label} ")
                return children
        return [f"{label} ", *children]

    # -- text blocks ------------------------------------------------------------------

    def _place(self, node: Node) -> tuple[BBox, bool, str | None]:
        src = node.attrs.get("data-src")
        units = place(src, self.piece, self.builder.box)
        box, usable = self.builder.bbox_units(units)
        hint = image_page._clean_literal(src)[:MAX_SOURCE_HINT] if src else None
        return box, usable, hint or None

    def text_block(
        self,
        node: Node,
        kind: Kind,
        ctx: _Ctx,
        *,
        level: int = 0,
        extra: dict[str, object] | None = None,
        children: Sequence[Node | str] | None = None,
    ) -> Element | None:
        box, _, hint = self._place(node)
        element_id = self.builder.new_id()
        out = _Text(context=ctx.medium)
        label = image_page._clean_literal(node.attrs.get("data-label", ""))
        if label and kind is not Kind.LIST_ITEM:
            out.add(f"{label} ")
        self.inline(node.children if children is None else children, element_id, box, out)
        out.text = out.text.rstrip()
        out.runs = [r for r in out.runs if r.end <= len(out.text)]
        if not re.sub(r"\s", "", re.sub(r"⟦[^⟧]*⟧", "x", out.text)):
            self.builder.next_index -= 1 + len(out.equations)
            self.builder.fixes = {
                k: v
                for k, v in self.builder.fixes.items()
                if k not in {e.id for e in out.equations}
            }
            self._hang([(n.kind, n.text) for n in out.notes])  # words that are only notes
            return None
        whole = [
            r
            for r in out.runs
            if r.kind == "handwritten" and (r.start, r.end) == (0, len(out.text))
        ]
        if whole:  # all the block's words: the block is handwritten
            out.runs = [r for r in out.runs if r not in whole]
            out.medium = "handwritten"
        self.counts["handwritten_runs"] += sum(1 for r in out.runs if r.kind == "handwritten")
        for note in out.notes:
            self._counted(note.kind, kind.value)
        self._text_doubts(out)
        medium = out.medium or ctx.medium
        reasons = [image_page.IMAGE_PAGE_REASON]
        if kind is Kind.HEADING:
            reasons.append(f"{layout.REASON_IMAGE_HEADING}{min(6, max(1, level or 1))}")
        if out.decided and kind is Kind.HEADING:
            reasons.append(DOUBT_REASON)  # its fix is made by the heading step: see below
        fields: dict[str, object] = dict(extra or {})
        if kind is Kind.PARAGRAPH and ctx.role == "aside":
            fields["role"] = "aside"
        element = Element(
            id=element_id,
            kind=kind,
            page=self.builder.page,
            bbox=box,
            order=0,
            text=out.text,
            reasons=reasons,
            image_confidence="high",
            runs=out.runs,
            notes=[n.model_copy(update={"at": min(n.at, len(out.text))}) for n in out.notes],
            medium=medium,  # ty: ignore[invalid-argument-type]
            source_hint=hint,
            **fields,  # ty: ignore[invalid-argument-type]
        )
        self.builder.add(element)
        for equation in out.equations:
            self.builder.add(equation.model_copy(update={"medium": medium}))
        illegible = image_page.count_illegible(out.text)
        self.builder.illegible += illegible
        if kind is not Kind.HEADING:
            fix = image_page._prose_fix(element, _carrier(), illegible, out.invalid)
            if out.decided:
                fix.checks = [*fix.checks, _doubt_check()]
                fix.status = Status.NEEDS_REVIEW
                triage.ask_if_checked(fix)
            self.builder.fixes[element_id] = fix
        self._tally(out, medium)
        return element

    def _text_doubts(self, out: _Text) -> None:
        """More "unsure" runs than a block's cap: the surplus is a decision (all stay runs)."""
        unsure = sum(1 for r in out.runs if r.kind == "unsure")
        if unsure > MAX_TEXT_DOUBTS:
            out.landed -= unsure - MAX_TEXT_DOUBTS
            out.decided += unsure - MAX_TEXT_DOUBTS

    def _tally(self, out: _Text, medium: str | None) -> None:
        self.counts["doubts"] += out.doubts
        self.counts["doubts_landed"] += out.landed
        self.counts["doubts_decided"] += out.decided
        self.counts["unconverted"] += out.unconverted
        self.counts["inline_maths"] += len(out.equations)
        if medium:
            self.counts["handwritten_blocks"] += 1

    def paragraph(self, node: Node, ctx: _Ctx) -> None:
        """A paragraph; one that holds maths on its own line is split around it."""
        segments: list[tuple[str, list[Node | str] | str]] = []
        words: list[Node | str] = []
        for child in node.children:
            if isinstance(child, str) and "\\[" in child:
                at = 0
                for found in re.finditer(r"\\\[(.+?)\\\]", child, re.DOTALL):
                    words.append(child[at : found.start()])
                    segments.append(("words", words))
                    segments.append(("display", found.group(1)))
                    words = []
                    at = found.end()
                words.append(child[at:])
            else:
                words.append(child)
        segments.append(("words", words))
        if not any(kind == "display" for kind, _ in segments):
            self.text_block(node, Kind.PARAGRAPH, ctx)
            return
        label = image_page._clean_literal(node.attrs.get("data-label", ""))
        for kind, value in segments:
            if kind == "display":
                assert isinstance(value, str)
                self.display(value, node, ctx, label)
                label = ""
            elif any(c.strip() if isinstance(c, str) else True for c in value):
                assert not isinstance(value, str)
                part = Node("p", {k: v for k, v in node.attrs.items() if k != "data-label"})
                part.children = value
                self.text_block(part, Kind.PARAGRAPH, ctx)

    def display(self, latex: str, node: Node, ctx: _Ctx, label: str) -> None:
        clean, doubts = strip_unsure(latex)
        units = place(node.attrs.get("data-src"), self.piece, self.builder.box)
        src = node.attrs.get("data-src")
        hint = (image_page._clean_literal(src)[:MAX_SOURCE_HINT] or None) if src else None
        before = len(self.builder.elements)
        image_page._add_equation(
            _carrier(units, kind="equation", latex=clean, label=label), self.builder
        )
        self.counts["doubts"] += len(doubts)
        if len(self.builder.elements) == before:  # nothing to write
            self.counts["display_empty"] += 1
            self.counts["doubts_decided"] += len(doubts)
            return
        element = self.builder.elements[-1]
        self.counts["display_maths"] += 1
        update: dict[str, object] = {"medium": ctx.medium, "source_hint": hint}
        placed = 0
        if element.page_latex is None:
            self.counts["unconverted"] += 1
        elif doubts:
            alternatives, placed = _alternatives(element.page_latex, clean, doubts, "block")
            if alternatives is not None:
                update["alternatives"] = alternatives
        pending = len(doubts) - placed
        if pending:
            fix = self.builder.fixes.get(element.id)
            if fix is not None:  # no box: the reading is the proposal, its fix is here
                fix.checks = [*fix.checks, _doubt_check()]
                fix.status = Status.NEEDS_REVIEW
                triage.ask_if_checked(fix)
            else:
                update["reasons"] = [*element.reasons, DOUBT_REASON]
        self.counts["doubts_landed"] += placed
        self.counts["doubts_decided"] += pending
        if ctx.medium:
            self.counts["handwritten_blocks"] += 1
        self.builder.elements[-1] = element.model_copy(update=update)

    # -- lists ------------------------------------------------------------------------

    def list_block(self, node: Node, ctx: _Ctx, *, ordered: bool) -> None:
        deeper = _Ctx(ctx.medium, ctx.level + 1, ctx.role)
        index = 0
        for child in node.children:
            if isinstance(child, Node) and child.tag == "li":
                index += 1
                self.list_item(child, deeper, ordered=ordered, index=index)
            elif isinstance(child, Node) and child.tag in {"ul", "ol"}:  # a list in a list
                self.list_block(child, deeper, ordered=child.tag == "ol")
            elif isinstance(child, Node):  # no item: a note in it is the previous block's
                found: list[tuple[str, str]] = []
                self.notes_in(child, found)
                self._hang(found)

    def list_item(self, node: Node, ctx: _Ctx, *, ordered: bool, index: int) -> None:
        medium = node.attrs.get("data-medium") or ctx.medium
        ctx = _Ctx(medium, max(1, ctx.level), ctx.role)
        words: list[Node | str] = []
        nested: list[Node] = []
        for child in node.children:
            if isinstance(child, Node) and child.tag in {"ul", "ol"}:
                nested.append(child)
            elif isinstance(child, Node) and child.tag == "p" and "tn" not in child.classes:
                words.extend([*child.children, " "])
            else:
                words.append(child)
        label = image_page._clean_literal(node.attrs.get("data-label", ""))
        marker = label or (f"{index}." if ordered else "•")
        extra: dict[str, object] = {
            "list_marker": marker,
            "list_ordered": ordered,
            "list_level": min(4, max(1, ctx.level)),
        }
        self.text_block(node, Kind.LIST_ITEM, ctx, extra=extra, children=words)
        for child in nested:
            self.list_block(child, _Ctx(ctx.medium, ctx.level, ctx.role), ordered=child.tag == "ol")

    def definitions(self, node: Node, ctx: _Ctx) -> None:
        """A definition list: each term with its definition as one paragraph (a glossary
        entry), a definition with no term alone."""
        term: Node | None = None
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if child.tag not in {"dt", "dd"}:
                found: list[tuple[str, str]] = []
                self.notes_in(child, found)
                self._hang(found)
            elif child.tag == "dt":
                if term is not None:
                    self.text_block(term, Kind.PARAGRAPH, ctx)
                term = child
            elif child.tag == "dd":
                joined = Node(
                    "p",
                    dict(child.attrs),
                    children=[*(term.children if term else []), " ", *child.children],
                )
                end = len(term.text()) if term is not None else None
                element = self.text_block(joined, Kind.PARAGRAPH, ctx)
                if element is not None and end:
                    at = next(i for i, e in enumerate(self.builder.elements) if e.id == element.id)
                    self.builder.elements[at] = element.model_copy(update={"term_end": end})
                term = None
        if term is not None:
            self.text_block(term, Kind.PARAGRAPH, ctx)

    # -- code -------------------------------------------------------------------------

    def pre(self, node: Node, ctx: _Ctx) -> None:
        box, _, hint = self._place(node)
        element_id = self.builder.new_id()
        out = _Text(raw=True, context=ctx.medium)
        self.inline(node.children, element_id, box, out)
        out.text = out.text.strip("\n").rstrip()
        if not out.text.strip():
            self.builder.next_index -= 1 + len(out.equations)
            self._hang([(n.kind, n.text) for n in out.notes])
            return
        medium = out.medium or ctx.medium
        for note in out.notes:
            self._counted(note.kind, "paragraph")
        kind = "algorithm" if node.attrs.get("data-kind") == "algorithm" else "program"
        element = Element(
            id=element_id,
            kind=Kind.PARAGRAPH,
            page=self.builder.page,
            bbox=box,
            order=0,
            text=out.text,
            preformatted=True,
            code_kind=kind,
            notes=[n.model_copy(update={"at": min(n.at, len(out.text))}) for n in out.notes],
            reasons=[image_page.IMAGE_PAGE_REASON],
            image_confidence="high",
            medium=medium,  # ty: ignore[invalid-argument-type]
            source_hint=hint,
        )
        self.builder.add(element)
        for equation in out.equations:
            self.builder.add(equation.model_copy(update={"medium": medium}))
        fix = image_page._prose_fix(element, _carrier(), 0, out.invalid)
        if out.decided:
            fix.checks = [*fix.checks, _doubt_check()]
            fix.status = Status.NEEDS_REVIEW
            triage.ask_if_checked(fix)
        self.builder.fixes[element_id] = fix
        self.counts["code_blocks"] += 1
        self.counts[f"code_{kind}"] += 1
        self._tally(out, medium)

    # -- tables -----------------------------------------------------------------------

    def _cell(self, cell: Node) -> tuple[str, str, list[Note]]:
        """A cell's text, LaTeX and notes: words alone are text, one formula alone is LaTeX,
        words and maths together are one LaTeX line with the words in `\\text{}`. A note is
        anchored in the text as the words before it make it."""
        pieces: list[tuple[str, str]] = []
        notes: list[Note] = []

        def walk(children: Sequence[Node | str]) -> None:
            for child in children:
                if isinstance(child, str):
                    at = 0
                    for found in _MATH.finditer(child):
                        pieces.append(("text", child[at : found.start()]))
                        latex = found.group(1) if found.group(1) is not None else found.group(2)
                        clean, doubts = strip_unsure(latex)
                        self.counts["doubt_pending"] += len(doubts)
                        pieces.append(("math", clean))
                        at = found.end()
                    pieces.append(("text", child[at:]))
                elif child.tag in {"span", "p"} and "tn" in child.classes:
                    if found := self._note_of(child):
                        so_far = image_page.scrub("".join(p for k, p in pieces if k == "text"))
                        notes.append(
                            Note(at=len(" ".join(so_far.split())), text=found[1], kind=found[0])  # ty: ignore[invalid-argument-type]
                        )
                elif child.tag == "br":
                    pieces.append(("text", " "))
                else:
                    if child.tag == "mark" and "unsure" in child.classes:
                        self.counts["doubt_pending"] += 1
                    walk(child.children)

        walk(cell.children)
        text = " ".join(image_page.scrub("".join(p for k, p in pieces if k == "text")).split())
        maths = [p for k, p in pieces if k == "math" and p.strip()]
        if not maths:
            return text, "", notes
        if len(maths) == 1 and not text:
            return "", maths[0].strip(), notes
        parts: list[str] = []
        for kind, value in pieces:
            if kind == "math":
                parts.append(value.strip())
            elif value.strip():
                escaped = re.sub(
                    r"([%#&_$])", r"\\\1", re.sub(r"[\\{}^~]", " ", " ".join(value.split()))
                )
                parts.append(f"\\text{{{escaped} }}")
        return text, " ".join(parts), notes

    def _rows(
        self, table: Node, held: list[tuple[str, str]]
    ) -> tuple[list[image_page.Row], str | None, dict[tuple[int, int], list[Note]]]:
        """The table's rows, its caption and the notes of its cells by (row, column). A note
        anywhere else in it (the caption, between rows) goes onto `held`: the table's own."""
        caption: str | None = None
        rows: list[image_page.Row] = []
        cell_notes: dict[tuple[int, int], list[Note]] = {}
        for child in table.children:
            if not isinstance(child, Node):
                continue
            if child.tag == "caption":
                caption = image_page._clean_literal(self.plain(child, held)) or None
                continue
            groups = [child] if child.tag in {"thead", "tbody"} else []
            for group in groups or [Node("tbody", children=[child])]:
                for other in (c for c in group.children if isinstance(c, Node) and c.tag != "tr"):
                    self.notes_in(other, held)
                for row in (c for c in group.children if isinstance(c, Node) and c.tag == "tr"):
                    cells: list[image_page.Cell] = []
                    for other in (
                        c for c in row.children if isinstance(c, Node) and c.tag not in {"td", "th"}
                    ):
                        self.notes_in(other, held)
                    for cell in (
                        c for c in row.children if isinstance(c, Node) and c.tag in {"td", "th"}
                    ):
                        text, latex, noted = self._cell(cell)
                        if noted:
                            cell_notes[(len(rows), len(cells))] = noted
                        header: Literal["col", "row", "none"] = "none"
                        if cell.tag == "th":
                            header = "col" if group.tag == "thead" or not rows else "row"
                        cells.append(
                            image_page.Cell(
                                text=text, latex=latex, header=header, row_span=1, col_span=1
                            )
                        )
                    if cells:
                        rows.append(image_page.Row(cells=cells))
        return rows, caption, cell_notes

    def table(self, node: Node, ctx: _Ctx) -> None:
        held: list[tuple[str, str]] = []  # the table's own notes: its caption's, and any lost
        rows, caption, cell_notes = self._rows(node, held)
        if not rows:
            self.counts["table_empty"] += 1
            self._hang(held)
            return
        src = node.attrs.get("data-src")
        units = place(src, self.piece, self.builder.box)
        hint = (image_page._clean_literal(src)[:MAX_SOURCE_HINT] or None) if src else None
        pending_before = self.counts["doubt_pending"]
        before = len(self.builder.elements)
        image_page._add_table(
            _carrier(units, kind="table", caption=caption or "", rows=rows), self.builder
        )
        element = self.builder.elements[before]
        fix = self.builder.fixes.get(element.id)
        grid = fix.table.grid if fix is not None and fix.table is not None else None
        for (row, col), notes in cell_notes.items():
            target = (
                next((c for c in grid.cells if (c.row, c.col) == (row, col)), None)
                if grid
                else None
            )
            if target is None:
                held.extend((n.kind, n.text) for n in notes)
                continue
            target.notes = notes
            for note in notes:
                self._counted(note.kind, "cell")
        for kind, _ in held:
            self._counted(kind, "table")
        self.builder.elements[before] = element.model_copy(
            update={
                "medium": ctx.medium,
                "source_hint": hint,
                "notes": [Note(at=0, text=t, kind=k) for k, t in held],  # ty: ignore[invalid-argument-type]
            }
        )
        doubts = self.counts["doubt_pending"] - pending_before
        self.counts["doubts"] += doubts
        self.counts["doubts_decided"] += doubts
        fix = self.builder.fixes.get(element.id)
        if doubts and fix is not None:
            fix.checks = [*fix.checks, _doubt_check()]
            fix.status = Status.NEEDS_REVIEW
            triage.ask_if_checked(fix)
        if fix is not None and fix.table is not None:
            self.counts["unconverted"] += sum(
                1 for c in fix.table.grid.cells if c.latex and c.mathml is None
            )
        self.counts["tables"] += 1
        if ctx.medium:
            self.counts["handwritten_blocks"] += 1

    # -- figures ----------------------------------------------------------------------

    def _figure_content(self, node: Node, held: list[tuple[str, str]]) -> _FigureContent:
        """What a `<figure>` holds: its caption, summary, long description, facts and data
        table; its notes onto `held`."""
        content = _FigureContent()
        long_parts: list[str] = []
        for child in node.children:
            if not isinstance(child, Node):
                continue
            if _is_note(child):
                self.notes_in(child, held)
            elif child.tag == "figcaption":
                content.caption = image_page._clean_literal(self.plain(child, held)) or None
            elif child.tag == "p" and "summary" in child.classes:
                content.summary = image_page._clean_literal(self.plain(child, held))
            elif child.tag == "div" and "long" in child.classes:
                long_parts.append(self._lines(child, held))
            elif child.tag == "ul" and "facts" in child.classes:
                for li in child.find("li"):
                    if text := image_page._clean_literal(self.plain(li, held, maths=True)):
                        content.facts.append(
                            Fact(
                                text=text,
                                kind=li.attrs.get("data-kind"),  # ty: ignore[invalid-argument-type]
                                basis=li.attrs.get("data-basis"),  # ty: ignore[invalid-argument-type]
                            )
                        )
            elif child.tag == "table":
                rows, _, noted_cells = self._rows(child, held)
                for noted in noted_cells.values():
                    held.extend((n.kind, n.text) for n in noted)
                if rows:
                    output = table_step.TableOutput(
                        is_data_table=True, caption="", rows=image_page._grid_rows(rows)
                    )
                    content.data_table = table_step.grid_from_output(output, caption=None)
            elif child.tag == "p":
                long_parts.append(image_page._clean_literal(self.plain(child, held, maths=True)))
            else:  # (words no part of a figure holds are left out; a note in them is kept)
                self.notes_in(child, held)
        content.long_text = "\n".join(p for p in long_parts if p).strip() or None
        return content

    @staticmethod
    def _figure_fields(node: Node, content: _FigureContent) -> FigureFix:
        role = node.attrs.get("data-role", "")
        return FigureFix(
            **({"role": role} if role in TYPE_OF_ROLE else {}),  # ty: ignore[invalid-argument-type]
            alt=clean_alt(content.summary),
            needs=image_page._clean_literal(node.attrs.get("data-needs", "")) or None,
            enough=node.attrs.get("data-enough", "yes") != "no",
            long_description=content.long_text,
            facts=content.facts,
            data_table=content.data_table,
            data_basis="estimated" if content.data_table is not None else None,
        )

    def _first_reading(self, node: Node) -> FigureFix:
        """The reader's own figure as it was before the close-up call replaced it: the same
        fields the shipped one has, for whoever compares the two. Nothing it reads is counted
        again (the figure on the page is the one that counts)."""
        saved = Counter(self.counts)
        try:
            return self._figure_fields(node, self._figure_content(node, []))
        finally:
            self.counts.clear()
            self.counts.update(saved)

    def figure(self, node: Node, ctx: _Ctx) -> None:
        box, _, hint = self._place(node)
        pending_before = self.counts["doubt_pending"]
        held: list[tuple[str, str]] = []  # the figure's notes: wherever they stand in it
        content = self._figure_content(node, held)
        caption = content.caption
        alt = clean_alt(content.summary)
        illegible = image_page.count_illegible(alt)
        self.builder.illegible += illegible
        role = node.attrs.get("data-role", "")
        enough = node.attrs.get("data-enough", "yes") != "no"
        doubts = self.counts["doubt_pending"] - pending_before
        self.counts["doubts"] += doubts
        self.counts["doubts_decided"] += doubts
        element_id = self.builder.new_id()
        element = Element(
            id=element_id,
            kind=Kind.FIGURE,
            page=self.builder.page,
            bbox=box,
            order=0,
            caption=caption,
            notes=[Note(at=0, text=t, kind=k) for k, t in held],  # ty: ignore[invalid-argument-type]
            reasons=[image_page.IMAGE_PAGE_REASON],
            image_confidence="high",
            medium=node.attrs.get("data-medium") or ctx.medium,  # ty: ignore[invalid-argument-type]
            source_hint=hint,
        )
        for kind, _ in held:
            self._counted(kind, "figure")
        self.builder.add(element)
        checks = check_alt(alt, decorative=False, caption=caption)
        tier, required = image_page._tier_checks(Kind.FIGURE, "high", illegible)
        extra: list[Check] = []
        if doubts:
            extra.append(_doubt_check())
        if not enough:
            extra.append(
                Check(name=NOT_ENOUGH_CHECK, passed=False, severity="warning", code=NOT_ENOUGH_CODE)
            )
        figure = self._figure_fields(node, content)
        look = self.piece.looks.get(id(node))
        if look is not None:
            self.counts[f"figure_close_up_{look.outcome}"] += 1
            figure.crop = CropRead(
                outcome=look.outcome, dpi=look.dpi, width=look.width, height=look.height
            )
            if look.first is not None:
                figure.first_reading = self._first_reading(look.first)
        fix = Fix(
            element_id=element_id,
            kind=Kind.FIGURE,
            status=Status.ACCEPTED,
            confidence=image_page.CONFIDENCE_VALUE["high"],
            figure=figure,
            checks=[*checks, *tier, *extra],
            calls=look.calls if look is not None else [],
            review="optional",
        )
        if has_errors(checks) or not alt or required:
            fix.status = Status.NEEDS_REVIEW
            fix.review = "required"
        triage.ask_if_checked(fix)
        if fix.review != "required" and fix.status is Status.ACCEPTED:
            fix.review = "optional"
        self.builder.fixes[element_id] = fix
        self.counts["figures"] += 1
        if not enough:
            self.counts["figures_not_enough"] += 1
        if node.attrs.get("data-needs"):
            self.counts["figures_with_needs"] += 1
        if role == "decoration":
            self.counts["figures_decoration"] += 1
        if element.medium:
            self.counts["handwritten_blocks"] += 1

    def _lines(self, node: Node, held: list[tuple[str, str]]) -> str:
        """A description's words, a paragraph or a list item to a line, its maths kept as
        maths: a bulleted item starts "• " and a numbered one "1. ", so the structure is
        stored with the words (`figure_details`); its notes onto `held`."""
        lines: list[str] = []
        loose: list[str] = []
        for child in node.children:
            if isinstance(child, Node) and child.tag in {"ul", "ol"}:
                items = [
                    t
                    for li in child.find("li")
                    if (t := image_page._clean_literal(self.plain(li, held, maths=True)))
                ]
                if child.tag == "ol" and len(items) > 1:
                    lines.extend(f"{n}. {t}" for n, t in enumerate(items, start=1))
                else:
                    lines.extend(f"{figure_details.LIST_MARK}{t}" for t in items)
            else:
                loose.append(self.plain(child, held, maths=True))
        head = image_page._clean_literal("".join(loose))
        return "\n".join(p for p in [head, *lines] if p)


def _is_note(node: Node) -> bool:
    return node.tag in {"span", "p"} and "tn" in node.classes


def count_notes(nodes: Sequence[Node | str]) -> int:
    """The notes with words in an answer: a note inside a note is one (the build's
    `notes_found`, which what it placed is checked against)."""
    found = 0
    for node in nodes:
        if isinstance(node, str):
            continue
        if _is_note(node):
            found += bool(image_page._clean_literal(node.text()))
        else:
            found += count_notes(node.children)
    return found


def count_placed(elements: Sequence[Element], fixes: dict[str, Fix]) -> int:
    """The notes the built blocks hold: on elements, and on the cells of their tables."""
    cells = sum(
        len(c.notes) for f in fixes.values() if f.table is not None for c in f.table.grid.cells
    )
    return cells + sum(len(e.notes) for e in elements)


@dataclass
class _FigureContent:
    caption: str | None = None
    summary: str = ""
    long_text: str | None = None
    facts: list[Fact] = field(default_factory=list)
    data_table: TableGrid | None = None


@dataclass
class _Ctx:
    medium: str | None = None
    level: int = 0
    role: str | None = None


def _doubt_check() -> Check:
    return Check(name=DOUBT_CHECK, passed=False, severity="warning", code=DOUBT_CODE)


# ------------------------------------------------------------------------------- the page


def build_page(
    page: int,
    pieces: Sequence[Piece],
    *,
    box: BBox,
    png: bytes | None,
    model: str | None,
    route: str = "page_reader",
) -> Built | None:
    """The page the answer (or the two halves' answers) makes, or None when nothing on it was
    usable. `png` is the whole page's picture the first request sent (it trims the boxes to
    the ink as the image-page path does)."""
    try:
        ink = image_page.Ink(png) if png else None
    except Exception:  # an unreadable picture only costs the trimming
        ink = None
    builder = _Builder(page, box, ink, model=model)
    builder.elements.append(image_page._original_figure(builder).model_copy(update={"order": 0}))
    counts: Counter[str] = Counter()
    walker = _Walker(builder, pieces, counts)
    for piece in pieces:
        walker.piece = piece
        walker.blocks(piece.answer.nodes, _Ctx())
        counts["attrs_dropped"] += sum(piece.answer.dropped.values())
        counts["tags_unwrapped"] += sum(piece.answer.unwrapped.values())
        counts["left_out"] += len(piece.answer.report.left_out)
        counts["page_label"] += bool(piece.answer.report.page_label)
        counts["too_dense"] += len(piece.answer.report.too_dense)
        counts["reviewer_notes"] += len(piece.answer.report.reviewer_notes)
        counts["notes_found"] += count_notes(piece.answer.nodes)
        for entry in piece.answer.report.unreadable:
            counts["unreadable"] += 1
            units = place(entry.get("where"), piece, box)
            bbox, _ = builder.bbox_units(units)
            image_page.add_omitted_region(builder, bbox)
    walker.place_leading()
    counts["notes_placed"] = count_placed(builder.elements, builder.fixes)
    counts["notes_lost"] = abs(counts["notes_found"] - counts["notes_placed"])
    builder.elements = [e.model_copy(update={"order": i}) for i, e in enumerate(builder.elements)]
    by_kind: Counter[str] = Counter()
    for element in builder.elements:
        if (
            image_page.is_original(element)
            or image_page.IMAGE_PAGE_OMISSION_REASON in element.reasons
            or element.display == "inline"
        ):
            continue
        by_kind[element.kind.value] += 1
    blocks = sum(by_kind.values())
    if blocks == 0:
        return None
    required = sum(1 for f in builder.fixes.values() if f.review == "required")
    optional = sum(1 for f in builder.fixes.values() if f.review == "optional")
    record = ImagePageRecord(
        page=page,
        outcome="converted",
        blocks=blocks,
        by_kind=dict(sorted(by_kind.items())),
        illegible=builder.illegible,
        omitted=builder.omitted,
        required=required,
        optional=optional,
        route=route,
        reader={k: v for k, v in sorted(counts.items()) if k != "doubt_pending"},
    )
    report = merged_report(pieces)
    built = Built(page, builder.elements, builder.fixes, record)
    built.reader_report = report
    return built


def add_doubt_checks(elements: Sequence[Element], fixes: dict[str, Fix]) -> int:
    """After the steps have made their fixes: the doubts the reader marked on an element whose
    fix did not exist at build (a heading, a display equation) become the decision they are
    (`reader_doubt`). Returns how many fixes were made to ask."""
    asked = 0
    for element in elements:
        fix = fixes.get(element.id)
        if DOUBT_REASON not in element.reasons or fix is None:
            continue
        if fix.status is Status.FAILED or any(c.name == DOUBT_CHECK for c in fix.checks):
            continue
        fix.checks = [*fix.checks, _doubt_check()]
        if fix.status is Status.ACCEPTED:
            fix.status = Status.NEEDS_REVIEW
        asked += triage.ask_if_checked(fix)
    return asked
