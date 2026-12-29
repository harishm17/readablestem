"""What is known of the document being read (`_Document`), the refusal of a file (`LayoutError`)
and the guard that keeps one failing page from stopping the document (`_PageGuard`).
"""

from __future__ import annotations

import logging
from collections.abc import Generator, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field

from readablestem.config import ConfigError
from readablestem.core.budget import BudgetExceeded
from readablestem.models.pricing import UnknownModelError
from readablestem.pipeline import page_type
from readablestem.pipeline.step_facts import PageTrace

log = logging.getLogger("readablestem.pipeline.layout")


@dataclass
class _Document:
    """What is known of the one document being read, made by `page_facts.read` for one call
    (nothing of it is kept between documents).

    `compounds`, `whole_words`: how the document spells its own compounds
    (`hyphens.document_spellings`), for the hyphen at the end of a line: pairs it hyphenates
    inside a line, words it writes whole.
    `link_cuts`: where the file's own link annotations run across a line break inside a printed
    address (`hyphens.link_cut`), for the join of that break (`hyphens.joins_inside_token`).
    `trace`: the page trace (`step_facts.PageTrace`): the time of each step on each page.
    `ink`: what the ink analysis (`page_type.InkBudget`) may still spend on this document."""

    compounds: frozenset[str] = frozenset()
    whole_words: frozenset[str] = frozenset()
    link_cuts: frozenset[tuple[str, str]] = frozenset()
    trace: PageTrace = field(default_factory=PageTrace)
    ink: page_type.InkBudget = field(default_factory=page_type.InkBudget)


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
    """The one rule for a page whose reading raises, for every step of `page_facts.read`
    that works on one page at a time.

    `with guard(n):` runs the step for page `n`. An error in `_STOPS` goes on up. Any other
    error is a bug on that page: it is logged (the page, the error's class and where it was
    raised, never the message, which can quote the page) and remembered in `failed`, and the
    step goes on with the next page. Later steps read `live(...)`, so a page that failed
    is not read again; `page_facts.read` forgets what the earlier steps stored for it and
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


def _log_page_failure(number: int, exc: Exception) -> None:
    """Say that a page could not be read: the page, the error's class and where it was
    raised. Never the message or any text of the page (rules: no content in logs)."""
    tb = exc.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    where = f"{tb.tb_frame.f_code.co_name}:{tb.tb_lineno}" if tb is not None else "unknown"
    log.warning("layout could not read page %d: %s at %s", number + 1, type(exc).__name__, where)
