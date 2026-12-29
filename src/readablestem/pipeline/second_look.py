"""The second look: each page read from its picture is compared once more with that picture, as
the student will get it (`feature_second_look`; docs/page-reader.md, "The second look").

The page reader reads the picture and writes the page; nothing after it sees both. So once the
whole document is built, one call for each such page gets the page's picture and the finished page
as two numbered lists (`page_listing`: what is shown, what a screen reader says) and names
only what would mislead a student. Each finding is on the element its line was made from, and the
review card says what the version says, what the page shows and why it matters. It is a required
decision, or a note where the check is unsure and only of how the page is said
(`triage.finding_asks`). The check changes no word of the page.

The answer is untrusted text: it is parsed into `PageFinding`, its lengths are capped, and it is
shown to the reviewer only. Nothing of it is logged. An answer that cannot be read, a model error
and a spend cap leave the page as it was, and the page's notice says that a check did not run. A
page that was not compared with its own text either (`page_reader_layer_check`) is a required
decision (`ask_unchecked`).
"""

from __future__ import annotations

import contextlib
import io
import json
import logging
import re
import threading
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Final, Literal, NamedTuple

from PIL import Image
from pydantic import BaseModel, ValidationError, ValidationInfo, field_validator

from readablestem.config import ConfigError, Settings
from readablestem.core import triage
from readablestem.core.budget import BudgetExceeded
from readablestem.core.page_checks import make
from readablestem.core.types import (
    KEPT_ORIGINAL_STATUSES,
    Check,
    Element,
    Fix,
    Kind,
    ModelCall,
    Notice,
    PageFinding,
    SecondLookSummary,
    Status,
)
from readablestem.models.base import TextClient, VisionRequest
from readablestem.models.pricing import UnknownModelError
from readablestem.models.prompts import load_prompt
from readablestem.models.router import ask_text, calls_made
from readablestem.pipeline import page_reader
from readablestem.pipeline.page_listing import Line, PageLines

log = logging.getLogger(__name__)

STEP: Final = "second_look"
PROMPT: Final = load_prompt("second_look")
PROMPT_VERSION: Final = PROMPT.version
# The (model, prompt version) pairs measured (docs/page-reader.md, "The second look").
MEASURED: Final = frozenset({("claude-sonnet-5-6", "second_look-5cebd8b8")})
EFFORT: Final = "medium"  # the page reader's: with another one no picture is shared
MAX_OUTPUT_TOKENS: Final = 12000  # thinking and answer together, as measured
TIMEOUT_S: Final = 150.0

SOURCE: Final = "second_look"  # `triage.SOURCES`
CODE: Final = "second_look"  # `triage.REASONS`
NOTED_CODE: Final = "second_look_noted"  # ... and the note
_CHECK: Final = "page.second_look"
UNCHECKED_CHECK: Final = "page.unchecked"

# Kept of one page's answer: more findings than this say the page as a whole is wrong, and the
# first ones say it as well as all of them. The page's notice says that there are more.
MAX_FINDINGS: Final = 12
_MAX_CHARS: Final = 400

_ANSWER = re.compile(r"<answer>(.*?)</answer>", re.DOTALL)
_WORD = re.compile(r"\w+|[^\w\s]")
_MARKS = re.compile(r"^#+ |\*\*|^[-\u2022] ")


class _Said(BaseModel):
    """One error of the answer, as the prompt asks for it. What the check says is wrong is never
    thrown away for its form: a value that is missing, null or not a word the prompt offers is
    read as the plain one."""

    view: Literal["text", "listen", "both"] = "both"
    line: int = 0
    version_says: str = ""
    page_shows: str = ""
    why: str = ""
    sure: Literal["certain", "likely"] = "certain"

    @field_validator("view", "sure", mode="before")
    @classmethod
    def _word(cls, value: object, info: ValidationInfo) -> str:
        word = str(value).strip().casefold()
        if info.field_name == "sure":
            return "likely" if word == "likely" else "certain"
        return word if word in ("text", "listen") else "both"

    @field_validator("line", mode="before")
    @classmethod
    def _line(cls, value: object) -> int:
        found = re.search(r"\d{1,6}", str(value))
        return int(found[0]) if found else 0

    @field_validator("version_says", "page_shows", "why", mode="before")
    @classmethod
    def _words(cls, value: object) -> str:
        return "" if value is None else str(value)


@dataclass
class Look:
    """What the check of one page gave. `errors` is None when there is no usable answer, or
    the page was not asked about."""

    page: int
    errors: list[_Said] | None = None
    more: bool = False  # the answer named an error that is not shown
    calls: list[ModelCall] = field(default_factory=list)
    stopped: BudgetExceeded | None = None


class Picture(NamedTuple):
    """The picture a page was read from: its bytes (None: drawn again), and whether the provider was
    asked to keep it (`page_reader_pass.SHARED_PAGES`)."""

    png: bytes | None = None
    cached: bool = False


def shares_with(settings: Settings) -> bool:
    """Whether the check can use a picture the provider keeps from the reader's request."""
    return settings.model_for(STEP) == settings.model_for(page_reader.STEP)


def _bare(text: str) -> str:
    """A line as its words and signs: no heading or list mark, no bold, no spaces."""
    return re.sub(r"\s+", "", _MARKS.sub("", text.strip())).casefold()


def _numbered(lines: Sequence[Line], tag: str, shown: Collection[str] = ()) -> str:
    """`lines` with their numbers, without those whose words are in `shown`."""
    listed = "\n".join(
        f"{i} {line.text}" for i, line in enumerate(lines, 1) if _bare(line.text) not in shown
    )
    return f"<{tag}>\n{page_reader.defanged(listed, tag)}\n</{tag}>"


def build_request(
    png: bytes, lines: PageLines, *, model: str, cached: bool = False
) -> VisionRequest:
    """The check's request for one page. Up to the picture it is the page reader's own request, so
    the provider need not read the picture twice (`cached`); then come the check's instructions and
    the finished page in its two lists. A spoken line that says, sign for sign, what a line of
    `text` without maths shows is not sent again. The lists are the file's own words, i.e.
    untrusted: each stands in its own tag, whose name is taken out of it."""
    shown = {_bare(line.text) for line in lines.text if "$" not in line.text}
    text, listen = _numbered(lines.text, "text"), _numbered(lines.listen, "listen", shown)
    return VisionRequest(
        step=STEP,
        model=model,
        prompt_version=PROMPT_VERSION,
        instructions=page_reader.PROMPT.text,
        lead_in=page_reader.LEAD_IN,
        images=[png],
        context_text=f"{PROMPT.text}\n{text}\n\n{listen}\n\nCheck this page.",
        max_output_tokens=MAX_OUTPUT_TOKENS,
        effort=EFFORT,
        timeout_s=TIMEOUT_S,
        free_text=True,
        strict_picture_size=True,
        cache_pictures=cached,
        usable=_usable,
    )


def _usable(text: str) -> bool:
    return parse_answer(text) is not None


def parse_answer(text: str) -> tuple[list[_Said], bool] | None:
    """The errors an answer names, and whether it named more than these: past `MAX_FINDINGS`, or
    an entry that cannot be shown. None when it is not the JSON the prompt asks for."""
    found = _ANSWER.search(text)
    try:
        errors = json.loads(found[1])["errors"] if found else None
    except (ValueError, KeyError, TypeError):
        return None
    if not isinstance(errors, list):
        return None
    said: list[_Said] = []
    for entry in errors:
        with contextlib.suppress(ValidationError):
            error = _Said.model_validate({"why": entry} if isinstance(entry, str) else entry)
            if error.version_says or error.page_shows or error.why:
                said.append(error)
    shown = said[:MAX_FINDINGS]
    return None if errors and not said else (shown, len(shown) < len(errors))


def _look(
    client: TextClient,
    model: str,
    pdf_bytes: bytes,
    page: int,
    lines: PageLines,
    picture: Picture,
) -> Look:
    look, png, kept = Look(page), picture.png, picture.png is not None
    try:
        if png is None:
            _, png = page_reader.encode_picture(page_reader.picture_of(pdf_bytes, page))
        request = build_request(png, lines, model=model, cached=picture.cached)
        text = ask_text(client, request, look.calls)
        if look.calls[-1].outcome == "oversized_image":  # (refused unread: nothing was billed)
            with Image.open(io.BytesIO(png)) as drawn:
                smaller = drawn.resize(
                    (drawn.width * 9 // 10, drawn.height * 9 // 10), Image.Resampling.LANCZOS
                )
            out = io.BytesIO()
            smaller.save(out, "PNG")
            text = ask_text(client, build_request(out.getvalue(), lines, model=model), look.calls)
        if text and look.calls[-1].outcome == "ok":
            look.errors, look.more = parse_answer(text) or (None, False)
    except BudgetExceeded as exc:
        look.calls += calls_made(exc)
        look.stopped = exc
        if kept:  # no page after it is drawn, so this one is what a crop starts from (`look_at`)
            with contextlib.suppress(Exception):
                page_reader.picture_of(pdf_bytes, page)
    except (ConfigError, UnknownModelError):
        raise
    except Exception as exc:  # the check never sinks a job: the page stands as it was built
        log.warning("second look failed on a page: %s", type(exc).__name__)
    return look


def look_at(
    client: TextClient,
    settings: Settings,
    pdf_bytes: bytes,
    pages: Mapping[int, PageLines],
    pictures: dict[int, Picture],
    *,
    concurrency: int = 4,
    on_page: Callable[[int, int], None] | None = None,
) -> list[Look]:
    """Every page of `pages` (0-based -> its lines) checked, in page order. Once a spend
    reservation is refused, no further page is asked about.

    `pictures`: the pictures the page reader sent (`page_reader_pass.pictures_sent`), each taken
    out as its page is asked about; a page without one is drawn. So is the last page, and the one
    a reservation is refused for: a crop cut after this can depend on what MuPDF drew before it."""
    model = settings.model_for(STEP)
    last = max(pages, default=0)
    if last in pictures:
        pictures[last] = pictures[last]._replace(png=None)
    stopped = threading.Event()
    refusal: list[BudgetExceeded] = []

    def one(number: int) -> Look:
        if stopped.is_set():
            return Look(number, stopped=refusal[0])
        picture = pictures.pop(number, Picture())
        look = _look(client, model, pdf_bytes, number, pages[number], picture)
        if look.stopped is not None:
            refusal.append(look.stopped)
            stopped.set()
        return look

    if on_page is not None and pages:
        on_page(0, len(pages))
    with ThreadPoolExecutor(max(1, concurrency), thread_name_prefix="secondlook") as pool:
        futures = [pool.submit(one, number) for number in sorted(pages)]
        try:
            for done, _ in enumerate(as_completed(futures), start=1):
                if on_page is not None:
                    on_page(done, len(futures))
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        return [future.result() for future in futures]


# ------------------------------------------------------------------- from a line to its element


def _place(said: _Said, lines: PageLines, known: Mapping[str, Element]) -> str | None:
    """The element an error is about: that of the line that holds most of the words it quotes
    (the line it names, among equals), else the nearest one above that line that has an element,
    else the page's first."""
    views = [lines.text, lines.listen] if said.view == "both" else [getattr(lines, said.view)]
    quoted = Counter(_WORD.findall(said.version_says.casefold()))

    def held(line: Line) -> int:
        return (quoted & Counter(_WORD.findall(line.text.casefold()))).total()

    ranked = [
        (held(line), i == said.line, -abs(i - said.line), -n, view, i)
        for n, view in enumerate(views)
        for i, line in enumerate(view, 1)
    ]
    if ranked:
        *_, view, at = max(ranked, key=lambda row: row[:4])
        for line in reversed(view[:at]):
            if line.element in known:
                return line.element
    return next((x.element for x in [*lines.text, *lines.listen] if x.element in known), None)


def _finding(said: _Said) -> PageFinding:
    def short(text: str) -> str:
        words = " ".join(text.split())
        return words if len(words) <= _MAX_CHARS else words[: _MAX_CHARS - 1] + "…"

    return PageFinding(
        version_says=short(said.version_says),
        page_shows=short(said.page_shows),
        why=short(said.why),
        view=said.view,
        sure=said.sure == "certain",
    )


def raise_findings(
    looks: Iterable[Look],
    pages: Mapping[int, PageLines],
    elements: list[Element],
    fixes: Mapping[str, Fix],
) -> list[Fix]:
    """Put each finding on its element (`Element.findings`, in place in `elements`) and give the
    fixes that ask for the decision on them, or hold the note. An element with no fix gets one, as
    for words the page lost (`notices.not_on_page_decisions`); an accepted fix becomes the
    decision, keeping what it holds; one that already waits for a person, or was kept as it was,
    keeps its own decision, and the findings are shown on its card."""
    known = {element.id: element for element in elements}
    found: dict[str, list[PageFinding]] = {}
    for look in looks:
        for said in look.errors or []:
            place = _place(said, pages[look.page], known)
            if place is None:
                look.more = True
            else:
                found.setdefault(place, []).append(_finding(said))
    asked: list[Fix] = []
    for i, element in enumerate(elements):
        if element.id not in found:
            continue
        elements[i] = element.model_copy(update={"findings": found[element.id]})
        own = fixes.get(element.id)
        if not any(triage.finding_asks(finding, element) for finding in found[element.id]):
            asked.append(_noted(element, own))
            continue
        asked.append(_decision(element, own, _CHECK))
    return asked


def _decision(element: Element, own: Fix | None, name: str) -> Fix:
    """The element's fix with the failed check `name` on it, as a required decision."""
    check = Check(name=name, passed=False, severity="warning", code=CODE)
    if own is None:
        return Fix(
            element_id=element.id,
            kind=element.kind,
            status=Status.NEEDS_REVIEW,
            review=triage.required(CODE, element.kind, element_id=element.id),
            checks=[check],
            sources=[SOURCE],
        )
    decision = own.model_copy(update={"sources": list(own.sources)})
    # (before the status: on a fix nobody is asked about yet it opens the decision)
    triage.add_source(decision, SOURCE, CODE)
    if decision.status not in KEPT_ORIGINAL_STATUSES:
        decision.checks = [*own.checks, check]
        decision.status = Status.NEEDS_REVIEW
        decision.review = "required"  # (a doubt of the reader's waits with a lower tier)
    return decision


def ask_unchecked(
    looks: Iterable[Look],
    uncompared: Iterable[int],
    elements: Sequence[Element],
    fixes: Mapping[str, Fix],
) -> list[Fix]:
    """The decisions on the pages nothing checked: `uncompared` with their own text
    (`page_reader_layer_check.NOT_CHECKED`), and with no usable second look. It is about the page
    and stands on its first text that asks nothing yet; pages in a row are one decision."""
    looked = {look.page for look in looks if look.errors is not None}
    asked: list[Fix] = []
    row: list[Fix] = []
    last = None
    for page in sorted(set(uncompared) - looked):
        on_page = [e for e in elements if e.page == page and e.display != "inline"]
        free = [
            e
            for e in on_page
            if not ((own := fixes.get(e.id)) and triage.tier_for(own) == "required")
        ]
        texts = [e for e in free if e.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM, Kind.HEADING)]
        host = next(iter([*texts, *free, *on_page]), None)
        if host is None:
            continue
        asked.append(_decision(host, fixes.get(host.id), UNCHECKED_CHECK))
        if host not in texts:
            continue
        row = [*row, asked[-1]] if last == page - 1 else [asked[-1]]
        last = page
        for fix in row if len(row) > 1 else ():
            fix.group_key = triage.SAME_GROUP_PREFIX + row[0].element_id
            fix.group_size = len(row)
    return asked


def _noted(element: Element, own: Fix | None) -> Fix:
    """The element's fix with the note on it: an optional item, unless it is a decision already."""
    note = Check(name=_CHECK, passed=False, severity="warning", code=NOTED_CODE)
    if own is None:
        own = Fix(element_id=element.id, kind=element.kind, status=Status.ACCEPTED)
    tier = "optional" if own.review == "none" else own.review
    return own.model_copy(update={"checks": [*own.checks, note], "review": tier})


def summary_of(looks: Sequence[Look]) -> SecondLookSummary:
    calls = [call for look in looks for call in look.calls if not call.shared]
    stopped = [look for look in looks if look.stopped is not None]
    return SecondLookSummary(
        pages=len(looks),
        calls=len(calls),
        cost_usd=round(sum(call.cost_usd for call in calls), 8),
        findings=sum(len(look.errors or []) for look in looks),
        stopped_by=stopped[0].stopped.scope if stopped and stopped[0].stopped else None,
        stopped_pages=[look.page for look in stopped],
        unchecked_pages=[
            look.page for look in looks if look.errors is None and look.stopped is None
        ],
        more_pages=[look.page for look in looks if look.more],
    )


def notices(summary: SecondLookSummary | None, uncompared: Iterable[int]) -> list[Notice]:
    """One optional notice for each page that was not looked at twice or not compared with its own
    text, and for each where more was found than is shown. Content-free."""
    seen = summary or SecondLookSummary()
    missed = sorted({*seen.stopped_pages, *seen.unchecked_pages, *uncompared})
    return [
        *(make("second_look_missing", page=page) for page in missed),
        *(make("second_look_more", page=page) for page in seen.more_pages),
    ]
