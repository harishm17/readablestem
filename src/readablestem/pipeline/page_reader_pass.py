"""The page reader's pass: read each routed page with one model call and build it
(`feature_page_reader`).

For one page (`read_pages`):

1. `page_reader.read_page` sends the request (one resend if the provider refuses the picture's
   size, one to the other model if the model refuses the page: `router.ask_text`; the page is
   recorded under the model that answered). No audit call follows: the reader's own
   `unsure` marks are the only doubt source.
2. The answer is parsed against the closed vocabulary (`page_reader_answer`), each figure in
   it is read once more from a close-up of its box (`page_reader_figures`: its calls go onto the
   figure's fix, its figure replaces the reader's only on a finished answer) and the page is
   built (`page_reader_build`) into one `image_page.Built`.
3. An answer that came and could not be used (it ran into its output limit, does not parse, or
   builds nothing) is asked for once more, of the other model (`router.REFUSED_TEXT_MODEL`),
   unless that model has already been asked. A model that did not answer (an error, a timeout)
   is not asked again here: the client has already made its own tries.
4. A page with no usable answer after that is not built. `ReaderOutcome.reason` says why, in one
   of three codes (`page_type.UNREAD_BY_READER`): the service failed, a spend limit was reached,
   or no answer could be used. `run` serves such a page as its picture with the text lines the
   PDF stores (`stored_text`) and one required decision.

The text of an answer is never logged and never in a reason: reasons are codes.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from readablestem.config import ConfigError, Settings
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import BBox, Element, Kind, ModelCall
from readablestem.models.base import TextClient, VisionRequest
from readablestem.models.pricing import UnknownModelError
from readablestem.models.router import REFUSED_TEXT_MODEL, calls_made
from readablestem.pipeline import (
    page_reader,
    page_reader_build,
    page_reader_figures,
    page_type,
    second_look,
)
from readablestem.pipeline.image_page import Built
from readablestem.pipeline.layout import access, rows
from readablestem.pipeline.page_reader_answer import AnswerRefused, parse_answer

log = logging.getLogger(__name__)


@dataclass
class ReaderOutcome:
    """What the pass did for one page. `built` is None when the page was not built; `outcome` is
    then how the last request ended (`ImagePageRecord.outcome`)."""

    page: int
    built: Built | None = None
    calls: list[ModelCall] = field(default_factory=list)
    png: bytes | None = None  # the whole page's picture the first request sent
    cached: bool = False  # ... and the provider was asked to keep it (`SHARED_PAGES`)
    model: str = ""  # the model that answered, else the one asked
    outcome: str = "error"
    stopped: BudgetExceeded | None = None

    @property
    def reason(self) -> str:
        """The reason a page that was not built is kept for."""
        if self.stopped is not None:
            return page_type.READER_LIMIT_REACHED
        if self.outcome in ("refused", "invalid_output", "error"):
            return page_type.READER_ANSWER_UNUSABLE
        return page_type.READER_SERVICE_FAILED


# The most bytes of page pictures kept for the second look (`pictures_sent`); one is 0.1 to 1 MB,
# and a page past it is drawn again.
MAX_PICTURES_KEPT = 32 * 1024 * 1024

# The provider keeps a picture for five minutes, and keeping one costs a third of what is saved
# when it is read again from there. The second look starts when the last page is read, so the
# pages it still finds there are the last ones: this many for each request out at a time. A page
# takes about 26 seconds, up to 45 with its close-ups, so these are read in the last minutes.
SHARED_PAGES = 5


def pictures_sent(outcomes: Mapping[int, ReaderOutcome]) -> dict[int, second_look.Picture]:
    """The picture of each page that was built, for `second_look.look_at`: the bytes of up to
    MAX_PICTURES_KEPT in all, and whether the provider was asked to keep it. Not one the provider
    had asked for again in a smaller size."""
    kept: dict[int, second_look.Picture] = {}
    size = 0
    for number, outcome in sorted(outcomes.items()):
        if outcome.built is None or outcome.png is None:
            continue
        if any(call.picture_retries for call in outcome.calls):
            continue
        size += len(outcome.png)
        png = outcome.png if size <= MAX_PICTURES_KEPT else None
        kept[number] = second_look.Picture(png, outcome.cached)
    return kept


def _page(
    client: TextClient,
    settings: Settings,
    pdf_bytes: bytes,
    number: int,
    box: BBox,
    *,
    exam: bool,
    first: bool,
    concurrency: int,
    cache_picture: bool,
) -> ReaderOutcome:
    model = settings.model_for("page_reader")
    out = ReaderOutcome(number, model=model, cached=cache_picture)
    try:
        for asked in (model, REFUSED_TEXT_MODEL):
            _read(
                client,
                pdf_bytes,
                number,
                box,
                model=asked,
                exam=exam,
                out=out,
                first=first,
                concurrency=concurrency,
                cache_picture=cache_picture and asked == model,
            )
            tried = {asked, *(call.model for call in out.calls)}
            if out.outcome != "invalid_output" or REFUSED_TEXT_MODEL in tried:
                break
    except BudgetExceeded as exc:
        out.calls += calls_made(exc)
        out.stopped, out.outcome = exc, "budget_exceeded"
    except (ConfigError, UnknownModelError):
        raise
    except Exception as exc:  # one page never sinks the pass, and every call it made before the
        # error stays on its outcome (they were paid for)
        log.warning("page reader failed on a page: %s", type(exc).__name__)
        out.built, out.outcome = None, "error"
    return out


def _read(
    client: TextClient,
    pdf_bytes: bytes,
    number: int,
    box: BBox,
    *,
    model: str,
    exam: bool,
    out: ReaderOutcome,
    first: bool,
    concurrency: int,
    cache_picture: bool,
) -> None:
    """Ask `model` for the page and build its answer, onto `out`."""
    read = page_reader.read_page(
        client, pdf_bytes, number, model=model, exam=exam, cache_picture=cache_picture
    )
    out.calls += read.calls
    out.model = read.model
    if out.png is None and read.request is not None and read.request.request.images:
        out.png = read.request.request.images[0]
    if not read.finished or read.request is None:
        ended = read.calls[-1].outcome if read.calls else "error"
        # ("ok" with no text is an answer that holds nothing)
        out.outcome = "invalid_output" if ended in ("ok", "cut_off") else ended
        return
    try:
        answer = parse_answer(read.text or "")
    except AnswerRefused as refused:
        log.info("page reader: the answer could not be read: %s", refused.code)
        out.outcome = "invalid_output"
        return
    piece = page_reader_build.Piece(answer, read.request, read.text or "")
    if first:
        page_reader_build.keep_head(piece, box)
    try:
        page_reader_figures.refine(
            client,
            pdf_bytes,
            number,
            piece,
            model=out.model,
            exam=exam,
            concurrency=concurrency,
        )
        out.built = page_reader_build.build_page(
            number, piece, box=box, png=out.png, model=out.model
        )
    finally:
        if out.built is None:
            forget(client, read.request.request)  # (an answer that built nothing is asked again)
            # nothing carries the close-up calls: they were made and are kept
            out.calls += [call for look in piece.looks.values() for call in look.calls]
    out.outcome = "converted" if out.built is not None else "invalid_output"


def stored_text(
    pdf_bytes: bytes, number: int, box: BBox, line_break: Callable[[str, str], tuple[str, str]]
) -> list[Element]:
    """The page's own words, for a page the reader did not build: one paragraph for each block of
    text the PDF stores, in its order, with nothing read into them (no headings, lists, tables or
    maths: those are what was not converted). Text nobody sees is left out, as for the reader
    (`page_reader.layer_lines`). `line_break`: how the document's lines are joined
    (`Layout.line_break`)."""
    turned = access.page_rotation(pdf_bytes, number) != 0  # (the blocks' boxes are not turned)
    out: list[Element] = []
    for block in rows.shown_blocks(pdf_bytes, number):
        text = ""
        for line in page_reader.layer_lines([block]):
            before, space = line_break(text, line.stored) if text else ("", "")
            text = before + space + line.stored
        if not text:
            continue
        x0, y0, x1, y1 = (round(float(v), 2) for v in block["bbox"])
        out.append(
            Element(
                id=f"p{number + 1}-e{len(out)}",
                kind=Kind.PARAGRAPH,
                page=number,
                bbox=box if turned else (x0, y0, x1, y1),
                order=len(out),
                text=text,
            )
        )
    return out


def forget(client: object, request: VisionRequest) -> None:
    """Give no later run the answer to this request, where answers are kept
    (`run._CachedClient`)."""
    if (drop := getattr(client, "forget", None)) is not None:
        drop(request)


class _Gate:
    """The client with at most `at_once` requests out at a time, over every page and close-up."""

    def __init__(self, client: TextClient, at_once: int) -> None:
        self._client = client
        self._free = threading.Semaphore(at_once)

    def run_text(
        self, request: VisionRequest, *, is_fallback: bool = False
    ) -> tuple[str | None, ModelCall]:
        with self._free:
            return self._client.run_text(request, is_fallback=is_fallback)

    def forget(self, request: VisionRequest) -> None:
        forget(self._client, request)


def read_pages(
    client: TextClient,
    settings: Settings,
    pdf_bytes: bytes,
    pages: Sequence[int],
    boxes: Mapping[int, BBox],
    *,
    box_default: BBox,
    exam: bool = False,
    concurrency: int = 4,
    on_page: Callable[[int, int], None] | None = None,
    first: int | None = None,
) -> dict[int, ReaderOutcome]:
    """Every page in `pages` read, with at most `concurrency` requests out at a time. `first` is the
    first page of the document as it is converted: it keeps its running head and foot
    (`page_reader_build.keep_head`). A page that raises anything but `BudgetExceeded`,
    `ConfigError` or `UnknownModelError` (the last two propagate, as from every step) is an
    outcome "error"."""
    outcomes: dict[int, ReaderOutcome] = {}
    total = len(pages)
    at_once = max(1, concurrency)
    shares = settings.feature_second_look and second_look.shares_with(settings)
    shared = set(pages[-SHARED_PAGES * at_once :]) if shares else set[int]()
    gate = _Gate(client, at_once)
    pool = ThreadPoolExecutor(max_workers=at_once, thread_name_prefix="pagereader")

    def one(number: int) -> ReaderOutcome:
        try:
            return _page(
                gate,
                settings,
                pdf_bytes,
                number,
                boxes.get(number, box_default),
                exam=exam,
                first=number == first,
                concurrency=at_once,
                cache_picture=number in shared,
            )
        except (ConfigError, UnknownModelError):
            raise
        except Exception as exc:  # (what `_page` could not hold: the outcome itself failed)
            log.warning("page reader failed on a page: %s", type(exc).__name__)
            return ReaderOutcome(number)

    futures: dict[int, Future[ReaderOutcome]] = {}
    try:
        for number in pages:
            futures[number] = pool.submit(one, number)
        for done, _ in enumerate(as_completed(list(futures.values())), start=1):
            if on_page is not None:
                on_page(done, total)
    except BaseException:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown()
    for number, future in futures.items():
        outcomes[number] = future.result()
    return outcomes
