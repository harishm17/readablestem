"""The page reader's pass: read each routed page with one model call and build it
(`feature_page_reader`; R1: the pages `image_page.kept_reads` gives to the image-page path).

For one page (`read_pages`):

1. `page_reader.read_page` sends the request (one resend if the provider refuses the picture's
   size). No audit call follows: the reader's own `unsure` marks are the only doubt source.
   A scan or handwriting page the reader takes only because `page_reader_scans` is on is read
   as two halves straight away when `page_reader_split_scans` is on (`read_pages(split=...)`):
   each half is drawn at the highest dpi that fits the API unshrunk (`page_reader.half_frame`),
   and the page's whole-page picture, for the ink trimming and the image-page fallback, is
   drawn locally and never sent (`page_reader.whole_png`).
2. An answer that ran into its output limit (`cut_off`), and one whose report names a region
   as `too_dense`, are read again as two halves (P6's method, `page_reader.half_frame`: cut at
   the emptiest band within 15 % of the middle, each half read with the same prompt and a
   user text that says which half it is, the boxes shifted back to page pixels) and joined.
   If a half fails, a `too_dense` page keeps its whole answer; a `cut_off` page has none.
3. The answer is parsed against the closed vocabulary (`page_reader_answer`), each figure in
   it is read once more from a close-up of its box (`page_reader_figures`: its calls go onto the
   figure's fix, its figure replaces the reader's only on a finished answer) and the page is
   built (`page_reader_build`) into one `image_page.Built`.
4. A model error, an answer that cannot be parsed, an unknown element or an answer with no
   content sends the page to the image-page path, marked (`ReaderOutcome.reason`, and
   `ImagePageRecord.route` "page_reader_fallback"). A refused spend reservation
   (`BudgetExceeded`) keeps the page as its picture: it is not built and the pass reports the
   stop, as the image-page pass does; the kept page's own required decision then stands.

The text of an answer is never logged and never in a reason: reasons are codes.
"""

from __future__ import annotations

import copy
import logging
from collections.abc import Callable, Collection, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

from readablestem.config import ConfigError, Settings
from readablestem.core.budget import BudgetExceeded
from readablestem.core.types import BBox, ModelCall
from readablestem.models.base import TextClient
from readablestem.models.pricing import UnknownModelError
from readablestem.models.router import calls_made
from readablestem.pipeline import page_reader, page_reader_build, page_reader_figures
from readablestem.pipeline.image_page import Built
from readablestem.pipeline.page_align import Frame, Reading
from readablestem.pipeline.page_reader_answer import Answer, AnswerRefused, parse_answer

log = logging.getLogger(__name__)


@dataclass
class ReaderOutcome:
    """What the pass did for one page. `built` is None when the page was not built: the page
    goes to the image-page path (`stopped` None) or stays a kept page (`stopped` set)."""

    page: int
    built: Built | None = None
    calls: list[ModelCall] = field(default_factory=list)
    png: bytes | None = None  # the whole page's picture the first request sent (a split page's is
    # drawn locally and not sent)
    model: str = ""
    halves: bool = False
    split: bool = False  # read as two halves straight away (`page_reader_split_scans`)
    reason: str = ""  # a code: why the reader's answer was not used
    stopped: BudgetExceeded | None = None


def _parsed(text: str | None) -> tuple[Answer | None, str]:
    if not text:
        return None, "no_answer"
    try:
        return parse_answer(text), ""
    except AnswerRefused as refused:
        return None, f"unparseable:{refused.code}"


def _page(
    client: TextClient,
    settings: Settings,
    pdf_bytes: bytes,
    number: int,
    box: BBox,
    *,
    exam: bool,
    split: bool = False,
) -> ReaderOutcome:
    model = settings.page_reader_model
    out = ReaderOutcome(number, model=model)
    try:
        return _read(client, pdf_bytes, number, box, model=model, exam=exam, out=out, split=split)
    except BudgetExceeded as exc:
        out.calls += calls_made(exc)
        out.stopped = exc
        out.reason = "budget"
        return out
    except (ConfigError, UnknownModelError):
        raise
    except Exception as exc:  # one page never sinks the pass: it goes the image-page way, and
        # every call it made before the error stays on its outcome (they were paid for)
        log.warning("page reader failed on a page: %s", type(exc).__name__)
        out.built, out.reason = None, "error"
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
    split: bool = False,
) -> ReaderOutcome:
    pieces: list[page_reader_build.Piece] = []
    if split:  # two halves, each at the highest dpi that fits; no whole-page request
        out.png = page_reader.whole_png(pdf_bytes, number)
        halves = _halves(client, pdf_bytes, number, model=model, exam=exam, out=out)
        if halves:
            pieces, out.halves, out.split = halves, True, True
        else:
            out.reason = "halves_failed"
    else:
        whole = page_reader.read_page(client, pdf_bytes, number, model=model, exam=exam)
        out.calls += whole.calls
        if whole.request is not None and whole.request.request.images:
            out.png = whole.request.request.images[0]
        answer: Answer | None = None
        if whole.finished and whole.request is not None:
            answer, out.reason = _parsed(whole.text)
        elif not whole.cut_off:
            out.reason = f"model:{whole.calls[-1].outcome if whole.calls else 'none'}"
        if answer is not None and whole.request is not None:
            pieces = [page_reader_build.Piece(answer, whole.request, whole.text or "")]
        overrun = whole.cut_off or (answer is not None and bool(answer.report.too_dense))
        if overrun:
            halves = _halves(client, pdf_bytes, number, model=model, exam=exam, out=out)
            if halves:
                pieces, out.halves, out.reason = halves, True, ""
            elif not pieces:
                out.reason = out.reason or "halves_failed"
    if not pieces:
        out.reason = out.reason or "no_answer"
        return out
    readings = [_reading(piece) for piece in pieces]
    try:
        for piece in pieces:  # each figure read once more from a close-up of its box
            page_reader_figures.refine(client, pdf_bytes, number, piece, model=model, exam=exam)
        out.built = page_reader_build.build_page(
            number,
            pieces,
            box=box,
            png=out.png,
            model=model,
            route="page_reader_halves" if out.halves else "page_reader",
        )
    except BaseException:  # the close-up calls made so far are kept, whatever stops the page
        out.calls += _close_up_calls(pieces)
        raise
    if out.built is None:  # nothing to carry the close-up calls: they were made and are kept
        out.reason = "empty"
        out.calls += _close_up_calls(pieces)
    else:
        out.built.readings = readings
        if out.split:
            out.built.record.reader = {**out.built.record.reader, "read_split": 1}
    return out


def _reading(piece: page_reader_build.Piece) -> Reading:
    """A copy of one answer as the model wrote it, with what the page checks need to place it:
    the numbered lines of the text layer it was shown and where its picture boxes are."""
    request, report = piece.request, piece.answer.report
    return Reading(
        copy.deepcopy(piece.answer.nodes),
        records=[*report.left_out, *report.unreadable, *report.too_dense],
        page_label=report.page_label,
        layer={line.number: line.bbox for line in request.layer},
        frame=Frame(request.whole_size or request.picture_size, request.offset_y),
    )


def _close_up_calls(pieces: Sequence[page_reader_build.Piece]) -> list[ModelCall]:
    """Every close-up call the pieces' figures made (each `Look` once)."""
    return [call for piece in pieces for look in piece.looks.values() for call in look.calls]


def _halves(
    client: TextClient,
    pdf_bytes: bytes,
    number: int,
    *,
    model: str,
    exam: bool,
    out: ReaderOutcome,
) -> list[page_reader_build.Piece]:
    """The page's two halves read and parsed, top first; [] when either failed."""
    pieces: list[page_reader_build.Piece] = []
    for name in ("top", "bottom"):
        read = page_reader.read_page(client, pdf_bytes, number, model=model, exam=exam, half=name)
        out.calls += read.calls
        if not read.finished or read.request is None:
            return []
        answer, _ = _parsed(read.text)
        if answer is None:
            return []
        pieces.append(page_reader_build.Piece(answer, read.request, read.text or ""))
    return pieces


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
    split: Collection[int] = (),
) -> dict[int, ReaderOutcome]:
    """Every page in `pages` read. A page that raises anything but `BudgetExceeded`,
    `ConfigError` or `UnknownModelError` (those propagate, as from every step) is an outcome
    with reason "error": it goes to the image-page path. `split`: the pages (of `pages`) read
    as two halves straight away, with no whole-page request (`page_reader_split_scans`)."""
    outcomes: dict[int, ReaderOutcome] = {}
    total = len(pages)
    pool = ThreadPoolExecutor(max_workers=max(1, concurrency), thread_name_prefix="pagereader")

    def one(number: int) -> ReaderOutcome:
        try:
            return _page(
                client,
                settings,
                pdf_bytes,
                number,
                boxes.get(number, box_default),
                exam=exam,
                split=number in split,
            )
        except (ConfigError, UnknownModelError):
            raise
        except Exception as exc:  # (what `_page` could not hold: the outcome itself failed)
            log.warning("page reader failed on a page: %s", type(exc).__name__)
            return ReaderOutcome(number, reason="error", model="")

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
