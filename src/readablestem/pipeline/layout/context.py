"""The document context and the types every stage shares: `_Document` (what is known about the
document being read, and its budgets), the result types (`Layout`, `LayoutError`)
and the page guard that keeps one failing page from stopping a document. Part of
the layout package: docs/layout.md describes how a page is read.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator, Iterable, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

from readablestem.config import ConfigError
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import Element, Notice, PageRoute, PageStageFact
from readablestem.models.pricing import UnknownModelError
from readablestem.pipeline import page_type, reader_route, tables
from readablestem.pipeline.layout.ownership import PageLedger
from readablestem.pipeline.step_facts import PageTrace

log = logging.getLogger("readablestem.pipeline.layout")


@dataclass
class _Document:
    """What is known of the one document being read, made by `analyze` for one call and
    passed to every step that reads it (nothing of it is kept between documents).

    The fields are set by `_analyze_document` as it learns them, and a step that runs before
    that sees the default: a document that is none of these things.

    `tex_made`: the document was typeset by TeX (`page_type.producer_hint`): the conventions
    that come from what a TeX author types (an italic letter is `$x$`, the maths stops before
    a unit or a parenthesis of the sentence) apply only then; a Chromium print of MathML or a
    Word file is read as before.
    `slide_deck`: the document is a slide deck (`slides.detect`): the reading rules that suit
    a slide (a column of two lines is a column; a line of maths that ends a wrapped bullet is
    part of it) apply only then.
    `compounds`, `whole_words`: how the document spells its own compounds
    (`hyphens.document_spellings`), for the hyphen at the end of a line: pairs it hyphenates
    inside a line, words it writes whole.
    `link_cuts`: where the file's own link annotations run across a line break inside a printed
    address (`hyphens.link_cut`), for the join of that break (`hyphens.joins_inside_token`).
    `image_pages`: `analyze(image_pages=...)`, the job's choice of the image page pass: a
    paragraph does not go on over a page break from or onto a page the pass reads
    (`joins._join_page_splits`).
    `reader_takes`: `analyze(reader_takes=...)`, the job's choice when `FEATURE_PAGE_READER` is on:
    layout decides which pages the page reader takes (`reader_route`) before it joins paragraphs
    over page breaks, and leaves the breaks beside a page the reader takes open (the same rule as
    for an image page, whatever the page's kind: `PageBreak`). None: nothing is decided here.
    `trace`: the page trace (`step_facts.PageTrace`): the time of each step on each page.
    `ink`, `detector`: what the ink analysis (`page_type.InkBudget`) and the table detector
    (`tables.DetectorBudget`) may still spend on this document. Only `_read_page` and
    `_claim_tables` use them, and they take the document of the call."""

    tex_made: bool = False
    slide_deck: bool = False
    compounds: frozenset[str] = frozenset()
    whole_words: frozenset[str] = frozenset()
    link_cuts: frozenset[tuple[str, str]] = frozenset()
    image_pages: bool = False
    reader_takes: reader_route.Takes | None = None
    # Where each page's time goes. `analyze` makes one that times; the default times nothing.
    trace: PageTrace = field(default_factory=lambda: PageTrace(enabled=False))
    ink: page_type.InkBudget = field(default_factory=page_type.InkBudget)
    detector: tables.DetectorBudget = field(default_factory=tables.DetectorBudget)
    # Pages the table detector cannot read where they are (`access.hunt_failures`), each
    # with what it may read instead (`tables.DetectorSource`: "none").
    detector_sources: Mapping[int, tables.DetectorSource] = field(default_factory=dict)
    # What layout let go of on each page, written where it does (`ownership.PageLedger`).
    glyphs: dict[int, PageLedger] = field(default_factory=dict)

    def ledger(self, page: int) -> PageLedger:
        """The page's ledger of dropped glyphs."""
        return self.glyphs.setdefault(page, PageLedger())


class LayoutError(ValueError):
    """The PDF cannot be processed. `code` is a category, safe to log."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        # "unreadable" | "encrypted" | "too_many_pages" | "no_pages" | "page_out_of_range"
        # | "too_complex" (a page needs more time or memory to read than a conversion has)
        # | "image_too_large" (decoding its pictures took longer than a job may spend)
        # | "content_too_large" (a page's drawing instructions inflate past the content
        # budget, `core.content_budget`: the upload probe refuses these first)
        self.code = code


# Errors that stop a job on purpose: a spend cap or a cancel (`JobCancelled` is a
# `BudgetExceeded`), a configuration error (`run.FATAL_ERRORS`) and a refusal of the file.
# The page guard (`_PageGuard`) lets them through; it keeps a page only for a bug.
_STOPS: tuple[type[Exception], ...] = (
    BudgetExceeded,
    ConfigError,
    UnknownModelError,
    LayoutError,
)


class _PageGuard:
    """The one rule for a page whose reading raises, for every step of `_analyze_document`
    that works on one page at a time (docs/layout.md "A page that raises").

    `with guard(n):` runs the step for page `n`. An error in `_STOPS` goes on up. Any other
    error is a bug on that page: it is logged (the page, the error's class and where it was
    raised, never the message, which can quote the page) and remembered in `failed`, and the
    step goes on with the next page. Later steps read `live(...)`, so a page that failed
    is not read again; `_analyze_document` forgets what the earlier steps stored for it and
    keeps it as its picture (`page_type.PAGE_READ_FAILED`). `settle` is the one place that
    says when the document fails with it: when every page that was to be read has failed,
    counted over the whole document and not per step."""

    def __init__(self) -> None:
        self.failed: dict[int, Exception] = {}  # in the order they failed
        self.pages: list[int] = []  # the pages the document is made of
        self.on_purpose: set[int] = set()  # kept whole by their type: not read, nothing to fail

    @contextmanager
    def __call__(self, number: int) -> Generator[None]:
        try:
            yield
        except _STOPS:
            raise  # a stop on purpose (cancel, spend cap, configuration), not a page's fault
        except Exception as exc:
            if number not in self.failed:
                _log_page_failure(number, exc)
                self.failed[number] = exc

    def ok(self, number: int) -> bool:
        return number not in self.failed

    def live(self, pages: Iterable[int]) -> list[int]:
        """`pages` without those that failed, in their order."""
        return [n for n in pages if n not in self.failed]

    def settle(self) -> None:
        """Fail the document, with the first error, when no page it was to read could be (the
        first fault of a step, if one raised: a page that cannot be drawn says less)."""
        tried = [n for n in self.pages if n not in self.on_purpose]
        if tried and all(n in self.failed for n in tried):
            errors = [self.failed[n] for n in tried]
            raise next((e for e in errors if not isinstance(e, _STOPS)), errors[0])


@dataclass(frozen=True)
class PageBreak:
    """The break after page `page` that layout left open because something else reads one of its
    two pages (`joins._join_page_splits`): what layout read there, for the join made once the
    pages are read (`pipeline.page_joins`)."""

    page: int
    tail: tuple[float, float]  # the middle of the last line of the page's running text
    tail_id: str  # the element layout made of that text, and of the first of the next page's
    head_id: str
    goes_on: bool  # layout's own test (`joins._goes_on`): the second is the rest of the first
    # The first ends a list item whose marker layout read, and the second has no marker.
    unmarked: bool = False


@dataclass
class Layout:
    elements: list[Element]
    page_count: int  # pages in the file
    pages: list[int]  # 0-based pages analysed
    page_sizes: list[tuple[float, float]] = field(default_factory=list)  # per analysed page
    title: str | None = None  # PDF metadata title, else the first level-1 heading
    lang: str = "en"  # PDF /Lang if present, else "en"
    # Layout facts the job page lists ("Not handled in this file", review "none"): a
    # block of program code, a footnote (`_layout_notices`), hidden text left out
    # (`_hidden_text_notices`), drawings not analysed (`_ink_notices`). Codes, ids and
    # counts only.
    notices: list[Notice] = field(default_factory=list)
    # Per analysed page, what it is (`pipeline.page_type`; `to_record` gives the stored,
    # content-free form).
    page_types: dict[int, page_type.PageTypeResult] = field(default_factory=dict)
    # Pages kept whole as their page image, with the Fix reason ("handwritten_page",
    # "scanned_page", "unread_page"): nothing on them is read, they have no elements, and
    # the pipeline keeps each one as an image marked "Not converted", with a decision.
    kept_pages: dict[int, str] = field(default_factory=dict)
    # Pages whose table search was not made (the document's time for it refused it, or the
    # detector may not read the page: `tables.DetectorBudget`, `detector_sources`): only
    # the page's own rules and aligned text propose a table there, so a table may be read as
    # text. The conversion writes a "not finished" fact for each, and `notices` has one
    # `tables_not_searched` for each, as for a page whose search could not be made whatever the
    # time (`tables.DetectorBudget.missed`), which is not listed here.
    tables_not_searched: list[int] = field(default_factory=list)
    # The page trace: the seconds of each layout step on each page, in `PageStageFact`s (steps:
    # read, tables, rows, figures, equations, order, blocks, elements). The steps of the
    # whole document (margins, list markers, the notices) are in no page's time.
    page_steps: list[PageStageFact] = field(default_factory=list)
    # Page -> its deck's number (`slides.Deck.numbers`), for every page of a file that holds
    # several decks or a deck with a title, a page kept whole as its image included: the
    # headings read from such a page later (`pipeline.image_page`) are put in that deck.
    deck_pages: dict[int, int] = field(default_factory=dict)
    # Per analysed page whose text was read, the glyphs of its text layer and what layout let go of
    # (`ownership.PageLedger`): `Element.owned_glyphs` holds the rest.
    glyphs: dict[int, PageLedger] = field(default_factory=dict)
    # The pages the page reader takes and why (`reader_route`), decided before the paragraph joins
    # when `analyze` was given `reader_takes`; None when it was not (the caller decides from the
    # elements, `reader_route.reader_routes`).
    reader_routes: list[PageRoute] | None = None
    # The breaks left open beside a page something else reads, by the page before the break, and
    # how this document's lines are joined (`blocks._line_break`: a hyphen at the end of the
    # first), for `pipeline.page_joins`.
    page_breaks: dict[int, PageBreak] = field(default_factory=dict)
    line_break: Callable[[str, str], tuple[str, str]] = lambda before, _: (before, " ")


def _log_page_failure(number: int, exc: Exception) -> None:
    """Say that a page could not be read: the page, the error's class and where it was
    raised. Never the message or any text of the page (rules: no content in logs)."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = f"{tb.tb_frame.f_code.co_name}:{tb.tb_lineno}" if tb is not None else "unknown"
    log.warning("layout could not read page %d: %s at %s", number + 1, type(exc).__name__, where)
