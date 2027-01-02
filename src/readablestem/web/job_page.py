"""What the job page says beyond the bare status: live progress, an honest headline, the
before/after card, the notices list, the finish line and the document's language.

Everything here is built from data the page already has (the job row, its progress and
its stored result) by pure functions, so the routes and `views` stay thin and the
wording is tested in one place. Design notes:

- **Progress** (`stage_lines`, `stage_sentence`): the stored `ProgressEvent`s become a
  short list ("Equations: 14 of 21 read and checked against your PDF's text"). The
  status box, a polite live region, only says which step is running, so a screen
  reader hears a change per step, not per element; the counts are in a list outside it.
- **State**: the label, sentence and next step of the status box are the job's state
  (`web.states`), one table for every surface; this module gives it the sentence about
  open decisions (`open_decisions_line`) and the progress words.
- **Counts** (`breakdown`, MF6): one breakdown everywhere. Every item is in exactly one
  of "waiting for your answer", "accepted for you" and "decided by you", so the three
  add up to the items; decisions are counted as on the review screen (a group
  is one).
- **Before/after card** (`before_after`): 5-7 rows "Can a screen-reader user ... | In
  your PDF | In the HTML" from `DocumentResult.source_facts` and the result, and up to
  four equations picked by the structure their text layer loses. The PDF side is
  specific about what is lost ("the fraction bar and the power are gone"); the text
  layer is never called unreadable, and there is no score. The equation text shown is
  document content: it is rendered for the owner only and never logged.
- **Notices** (`notice_lists`): `pipeline.notices.current` sorted into "Not handled in
  this file" (what the result records as found and not converted), "Worth a look", and
  "Handled in this file" (footnotes and code blocks, one line each with its count). One
  sentence each (`web.messages`), with the page and a link to the decision when a notice
  has one; what the file does not contain is never listed.
- **Language** (`language_line`, `language_choices`): the document language and where
  it came from, for the control that sets it. The names are the text work's
  (`pipeline.language.LANGUAGE_NAMES`); the change itself is
  `pipeline.text_pass.set_document_language` (lang_source "user").
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from readablestem.core import triage
from readablestem.core.mathchars import base_char, char_variant
from readablestem.core.types import (
    KEPT_ORIGINAL_STATUSES,
    DocumentResult,
    Element,
    Fix,
    Kind,
    Notice,
    SourceFacts,
    Status,
)
from readablestem.pipeline import checked, checked_words
from readablestem.pipeline import language as languages
from readablestem.pipeline import notices as notice_rules
from readablestem.pipeline.checked import CheckedSummary, word_kind
from readablestem.pipeline.checked_words import (
    KIND_WORDS,
    join_words,
    kinds_phrase,
    plural,
    source_noun,
)
from readablestem.pipeline.source_facts import flattened_parts
from readablestem.pipeline.speech import GREEK, SYMBOLS, course_readings, reading_for
from readablestem.web import notice_places, outcome
from readablestem.web.messages import HANDLED_MESSAGES, NOTICE_MANY, explain_notice
from readablestem.web.outcome import unread_phrase

# --------------------------------------------------------------------------- words


# `plural`, `join_words`, `kinds_phrase`, `KIND_WORDS` and `word_kind` are the summary's
# (`pipeline.checked_words`, `pipeline.checked`), so the page names kinds as it does.


# --------------------------------------------------------------------------- progress

StageState = Literal["done", "now"]
# Stages in the order they run (`core.types.Stage`, without "queued").
STAGE_ORDER = (
    "layout",
    "pages",
    "equations",
    "figures",
    "tables",
    "assemble",
    "compare",
    "checks",
    "finish",
)
# The status box's sentence while a stage runs: one per step, so the live region
# announces a change per step.
STAGE_SENTENCES = {
    "layout": "Reading the layout of your PDF.",
    "pages": "Reading the pages.",
    "join": "Putting the pages together.",
    "equations": "Reading the equations and checking each against your PDF's text.",
    "figures": "Describing the figures.",
    "tables": "Looking at the tables.",
    "assemble": "Building the HTML file.",
    "compare": "Comparing each finished page with the original.",
    "checks": "Running the structure checks on the HTML file.",
    "finish": "Making the final version of the HTML file.",
}
# The stages that count what the layout found.
_FOUND_STAGES = ("equations", "figures", "tables")
FOUND_KINDS = (
    ("equation", "equation", "equations"),
    ("figure", "figure", "figures"),
    ("table", "table", "tables"),
    ("heading", "heading", "headings"),
    ("list_item", "list item", "list items"),
)


@dataclass(frozen=True)
class StageLine:
    text: str
    state: StageState
    # The step's own counts, for the progress element (0 when the step has none to show).
    done: int = 0
    total: int = 0


def _events(progress: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The stored events by stage (`web.worker` writes `{"stages": {...}}`); anything
    else is no progress (an older row, a broken value)."""
    if not isinstance(progress, dict) or not isinstance(progress.get("stages"), dict):
        return {}
    return {
        stage: event
        for stage, event in progress["stages"].items()
        if stage in STAGE_ORDER and isinstance(event, dict)
    }


def _count(event: dict[str, Any], key: str) -> int:
    value = event.get(key)
    return value if isinstance(value, int) and value >= 0 else 0


def _finished(event: dict[str, Any]) -> bool:
    total = _count(event, "total")
    return total > 0 and _count(event, "done") >= total


def current_stage(progress: dict[str, Any] | None) -> str | None:
    """The step the conversion is on: the first started stage that is not finished (the
    equations and figures run side by side), else the last one started. Two steps send no event
    of their own when they start, and take up to a minute in a long document: "join", from the
    last page read to the layout's last event (which says what was found), and the start of
    "assemble", once all that was found is done."""
    events = _events(progress)
    started = [s for s in STAGE_ORDER if s in events]
    if not started:
        return None
    last = started[-1]
    for stage in started:
        if stage in ("assemble", "checks"):
            continue
        if stage == "layout" and "pages" in events:
            continue  # the pages are read after it: they are the work
        if not _finished(events[stage]) and stage != last:
            return stage
    if not _finished(events[last]) or last not in ("layout", "pages", *_FOUND_STAGES):
        return last
    return "join" if last == "pages" and not _finished(events.get("layout", {})) else "assemble"


def stage_sentence(progress: dict[str, Any] | None) -> str:
    stage = current_stage(progress)
    return STAGE_SENTENCES.get(stage or "", "Starting the conversion.")


def stage_lines(progress: dict[str, Any] | None) -> list[StageLine]:
    """The steps so far, with their counts, for the list beside the status box."""
    events = _events(progress)
    now = current_stage(progress)
    lines: list[StageLine] = []
    layout = events.get("layout")
    if layout is not None:
        pages = _count(layout, "total")
        read_over = _finished(layout) or "pages" in events
        if pages and not read_over:  # the table search's pages, while it runs
            done = _count(layout, "done")
            read = f"Reading the layout: {done} of {plural(pages, 'page')}"
            lines.append(StageLine(read, "now", done, pages))
        else:
            read = "Reading the layout" + (f": {plural(pages, 'page')}" if pages else "")
            lines.append(StageLine(read, "done" if read_over else "now"))
    pages = events.get("pages")
    if pages is not None and _count(pages, "total"):
        done, total = _count(pages, "done"), _count(pages, "total")
        if _finished(pages):
            lines.append(StageLine(f"Read the pages: {plural(total, 'page')}", "done"))
        else:
            read = f"Reading the pages: {done} of {plural(total, 'page')}"
            lines.append(StageLine(read, "now", done, total))
    if now == "join":
        lines.append(StageLine("Putting the pages together", "now"))
    # The layout's last event has the counts, and it comes after the pages are put together.
    if layout is not None and _finished(layout):
        stored = layout.get("counts")
        counts = dict(stored) if isinstance(stored, dict) else {}
        # A step that has started counted the same items: its total, so that the two lines agree.
        for kind, stage in (("equation", "equations"), ("figure", "figures"), ("table", "tables")):
            if total := _count(events.get(stage, {}), "total"):
                counts[kind] = total
        found = [
            plural(n, one, many) for key, one, many in FOUND_KINDS if (n := _count(counts, key))
        ]
        text = f"Found {join_words(found)}" if found else "Found no equations or figures"
        lines.append(StageLine(text, "done"))
    for stage, verb in (
        ("equations", "read and checked against your PDF's text"),
        ("figures", "described"),
        ("tables", "looked at"),
    ):
        event = events.get(stage)
        if event is not None and _count(event, "total"):
            done, total = _count(event, "done"), _count(event, "total")
            text = f"{stage.capitalize()}: {done} of {total} {verb}"
            lines.append(StageLine(text, "done" if _finished(event) else "now", done, total))
    for stage, text in (
        ("assemble", "Building the HTML file"),
        ("compare", "Comparing the finished pages with the original"),
        ("checks", "Running the structure checks"),
        ("finish", "Making the final version of the HTML file"),
    ):
        done, total = _count(events.get(stage, {}), "done"), _count(events.get(stage, {}), "total")
        if total:
            counted = f"{text}: {done} of {plural(total, 'page')}"
            lines.append(StageLine(counted, "now" if stage == now else "done", done, total))
        elif stage in events or stage == now:
            lines.append(StageLine(text, "now" if stage == now else "done"))
    return lines


def queue_sentence(ahead: int, yours: int) -> str:
    """The waiting status (MF17): the place in line. No time is promised."""
    if ahead == 0:
        return "Your document is next in line."
    place = f"{plural(ahead, 'document')} ahead of yours"
    if yours:
        place += f" ({yours} {'is' if yours == 1 else 'are'} yours)"
    return f"{place}."


# --------------------------------------------------------------------------- how long

# A document waiting or converting for longer than this (and than twice its own estimate) is
# "taking longer than usual". The page says so and says what to do; it never shows a
# percentage or a finish time it does not have.
SLOW_FLOOR_S = 600.0


def elapsed_words(seconds: float) -> str:
    """ "less than a minute", "3 minutes", "1 hour 5 minutes": how long something has taken.
    static/app.js writes the same words as the page stays open."""
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 60:
        return plural(minutes, "minute")
    hours, rest = divmod(minutes, 60)
    text = plural(hours, "hour")
    return f"{text} {plural(rest, 'minute')}" if rest else text


def slow_after(expected_s: float | None) -> float:
    """Seconds after which a wait is called longer than usual: ten minutes, or twice what
    the document was expected to take, whichever is more."""
    return max(SLOW_FLOOR_S, 2 * expected_s) if expected_s else SLOW_FLOOR_S


# --------------------------------------------------------------------------- counts


@dataclass
class Breakdown:
    """Every item (fix) in exactly one of three places.

    `waiting + accepted + decided == items`. `decisions` counts the waiting items the way
    the review screen does (a group is one decision)."""

    items: int = 0
    waiting: int = 0  # items waiting for a decision
    decisions: int = 0  # ... as decisions
    accepted: int = 0  # accepted for you (the pipeline's own acceptance)
    notes: int = 0  # ... of them with a note nobody has acted on
    decided: int = 0  # accepted, changed or kept as a picture by the instructor
    decided_units: int = 0  # ... as decisions


def breakdown(fixes: list[Fix]) -> Breakdown:
    """Where each of `fixes` is."""
    waiting = [f for f in fixes if f.pending]
    decided = [f for f in fixes if not f.pending and f.decided_by_reviewer]
    accepted = [f for f in fixes if not f.pending and not f.decided_by_reviewer]
    return Breakdown(
        items=len(fixes),
        waiting=len(waiting),
        decisions=triage.open_decisions(fixes),
        accepted=len(accepted),
        notes=sum(f.optional_note for f in fixes),
        decided=len(decided),
        decided_units=len(triage.units(decided)),
    )


# --------------------------------------------------------------------------- decisions


# What a reader is told while the owner has decisions open: no number, because the count
# describes work the reader can neither see nor do.
OWNER_STILL_CHECKING = "The owner is still reviewing this document."


def open_decisions_line(count: int, audience: str = "owner") -> str:
    """The sentence about the decisions still open, for who is reading (`views.audience_of`).
    The owner has them to make before sharing; a reviewer may make them; a reader cannot, and
    is told only that the owner is still checking."""
    many = plural(count, "question")
    if audience == "reader":
        return OWNER_STILL_CHECKING
    if audience == "reviewer":
        return f"{many} {'is' if count == 1 else 'are'} still open. You can answer them."
    # "Before you give it to students", not "before you share it": sharing with a colleague
    # to work on it together is fine at any time, and is a different act (`share.html`).
    return f"{many} {'needs' if count == 1 else 'need'} an answer before you give it to students."


# --------------------------------------------------------------------------- before/after


@dataclass(frozen=True)
class Row:
    question: str  # completes "Can a screen-reader user ..."
    pdf: str
    html: str
    # A link from the HTML cell to the notice that explains it (T1-15): the section it is
    # listed in on the same page, and the words of the link.
    href: str = ""
    href_text: str = ""


@dataclass(frozen=True)
class Example:
    element_id: str
    title: str
    pdf_reading: str  # document content: for the owner's eyes only, never logged
    html_reading: str
    lost: str
    crop_size: tuple[int, int] | None = None  # its picture's size in pixels


@dataclass(frozen=True)
class Card:
    rows: list[Row]
    examples: list[Example]
    # A tagged PDF may give a screen reader more than its text layer (alt text on a
    # formula, say), so the examples then say "text layer", not what a reader gets.
    tagged: bool = False


MAX_ROWS = 7
MAX_EXAMPLES = 4
MAX_READING_CHARS = 300
# What one line of text loses, per structure code (`source_facts.STRUCTURE_PARTS`).
LOST_WORDS = {
    "fraction": "the fraction bar",
    "root": "where the root ends",
    "power": "the power",
    "superscript": "the raised part",
    "subscript": "the subscript",
    "limits": "the limits above and below",
    "rows": "the rows and columns",
    "accent": "the mark over a letter",
    "bold": "the bold of the vectors",
}
# Words for the PDF row about equations: what the document's text layer loses.
DOC_LOST_WORDS = {
    "fraction": "fraction bars",
    "root": "roots",
    "power": "powers",
    "superscript": "raised parts",
    "subscript": "subscripts",
    "limits": "limits",
    "rows": "rows and columns",
    "accent": "marks over letters",
}
_BOLD_VARIANTS = frozenset({"bold", "bold-italic"})
# Characters a screen reader names differently in running text than the spoken reading
# of maths does (`speech.SYMBOLS`): a slash in "m/s" is read as "slash", not "divided by".
TEXT_SYMBOLS = {"/": "slash"}


def pdf_reading(text: str) -> str:
    """An equation's text layer written out the way a screen reader gets it from a PDF:
    one flat line. A run of letters is one word, digits one number, Greek letters and
    symbols are named, and a styled maths letter (bold d) is the plain letter the text
    layer gives. Approximate: screen readers differ in what they say for some symbols."""
    words: list[str] = []
    word = ""
    chars = [base_char(ch) for ch in text]
    for i, ch in enumerate(chars):
        if ch.isascii() and ch.isalnum():
            if word and (word[-1].isdigit() or word[-1] == ".") != ch.isdigit():
                words.append(word)
                word = ""
            word += ch
            continue
        if ch == "." and word.isdigit() and i + 1 < len(chars) and chars[i + 1].isdigit():
            word += ch  # a decimal point
            continue
        if word:
            words.append(word)
            word = ""
        if ch.isspace():
            continue
        if ch in GREEK:
            words.append(GREEK[ch])
        elif ch in TEXT_SYMBOLS:
            words.append(TEXT_SYMBOLS[ch])
        elif ch in SYMBOLS:
            words.append(SYMBOLS[ch])
        elif (name := unicodedata.name(ch, "")).startswith(("SUPERSCRIPT ", "SUBSCRIPT ")):
            words.append(name.lower().replace(" digit", ""))
        else:
            words.append(ch)
    if word:
        words.append(word)
    reading = " ".join(words)
    return reading if len(reading) <= MAX_READING_CHARS else reading[:MAX_READING_CHARS] + " ..."


def _used(fix: Fix | None) -> bool:
    return fix is not None and fix.status not in KEPT_ORIGINAL_STATUSES


def _bold(text: str) -> bool:
    return any(char_variant(ch) in _BOLD_VARIANTS for ch in text)


def _bold_lost(element: Element, fix: Fix) -> bool:
    """Bold letters in the maths, which the text-layer reading drops (`pdf_reading`)."""
    mathml = fix.equation.mathml if fix.equation is not None else ""
    return _bold(element.text or "") and ('mathvariant="bold' in mathml or _bold(mathml))


# Structure codes whose words are plural ("the rows and columns are gone").
PLURAL_LOST = frozenset({"rows", "limits"})


def _lost_sentence(parts: list[str]) -> str:
    known = [p for p in parts if p in LOST_WORDS]
    words = [LOST_WORDS[p] for p in known]
    verb = "is" if len(words) == 1 and known[0] not in PLURAL_LOST else "are"
    sentence = f"{join_words(words)} {verb} gone."
    return sentence[0].upper() + sentence[1:]


def _examples(
    result: DocumentResult, crop_sizes: dict[str, tuple[int, int] | None] | None = None
) -> list[Example]:
    """Up to four equations whose text layer loses the most, display ones first. A reading that
    older rules wrote is made again only for those shown (`speech.reading_for`)."""
    fixes = _first_fixes(result)
    course = course_readings(result.notation_applied)
    scored: list[tuple[int, int, int, Example]] = []
    for element in result.elements:
        if element.kind is not Kind.EQUATION or not (element.text or "").strip():
            continue
        fix = fixes.get(element.id)
        if fix is None or not _used(fix) or fix.equation is None:
            continue
        if not (fix.equation.speech or reading_for(fix.equation, course)):
            continue
        parts = flattened_parts(element, fix)
        if _bold_lost(element, fix):
            parts = [*parts, "bold"]
        if not parts:
            continue
        where = f"page {element.page + 1}"
        title = (
            f"Equation {element.equation_label}, {where}"
            if element.equation_label
            else f"Equation on {where}"
        )
        example = Example(
            element_id=element.id,
            title=title,
            pdf_reading=pdf_reading(element.text or ""),
            html_reading=fix.equation.speech,
            lost=_lost_sentence(parts),
            crop_size=(crop_sizes or {}).get(element.id),
        )
        block = 1 if element.display == "block" else 0
        scored.append((len(parts), block, -element.order, example))
    scored.sort(key=lambda item: item[:3], reverse=True)
    # Each kind of loss once before any is shown twice: four equations that all lose
    # only a subscript say less than one each that loses something else.
    ranked = [example for *_, example in scored]
    seen: set[str] = set()
    varied = []
    for example in ranked:
        if example.lost not in seen:
            seen.add(example.lost)
            varied.append(example)
    chosen = {example.element_id for example in varied}
    varied += [example for example in ranked if example.element_id not in chosen]
    return [
        replace(example, html_reading=reading_for(equation, course))
        for example in varied[:MAX_EXAMPLES]
        if (equation := fixes[example.element_id].equation) is not None
    ]


def _first_fixes(result: DocumentResult) -> dict[str, Fix]:
    first: dict[str, Fix] = {}
    for fix in result.fixes:
        first.setdefault(fix.element_id, fix)
    return first


def _doc_lost(result: DocumentResult) -> list[str]:
    fixes = _first_fixes(result)
    found: set[str] = set()
    for element in result.elements:
        if element.kind is Kind.EQUATION:
            found.update(flattened_parts(element, fixes.get(element.id)))
    return [DOC_LOST_WORDS[p] for p in DOC_LOST_WORDS if p in found]


def _equation_row(facts: SourceFacts, result: DocumentResult, summary: CheckedSummary) -> Row:
    n, flat = facts.equations, facts.equations_flattened
    if flat:
        lost = join_words(_doc_lost(result)) or "their layout"
        pdf = (
            f"The symbols are there, on one line. In {flat} of {n}, the {lost} "
            f"{'is' if lost == 'their layout' else 'are'} gone."
        )
    else:
        pdf = "The symbols are there, on one line; none of these has a fraction or script."
    html = checked_words.card_equations(summary)
    if facts.tagged:
        pdf = "Your PDF is tagged; we did not check how its tags give the math. " + pdf
    return Row("hear equations with their structure", pdf, html)


def _figure_row(facts: SourceFacts, result: DocumentResult) -> Row | None:
    figures = [
        f
        for f in _first_fixes(result).values()
        if f.kind is Kind.FIGURE and f.reason not in notice_rules.KEPT_IMAGE_CODES
    ]
    if not figures and not facts.images:
        return None
    if facts.images_with_alt is not None:
        have = "has" if facts.images_with_alt == 1 else "have"
        pdf = f"{facts.images_with_alt} of {plural(facts.images, 'picture')} {have} alt text."
    elif facts.images and facts.tagged:
        # the file is tagged and its tags were not all read: nothing is known of its pictures
        pdf = (
            f"Perhaps: your PDF is tagged and has {plural(facts.images, 'picture')}, so some "
            "may have alt text (we did not check)."
        )
    elif facts.images:
        pdf = (
            f"No: {plural(facts.images, 'picture')}, none with a description. A screen "
            "reader skips them or says only “graphic”."
        )
    else:
        pdf = "No: drawings in a PDF have no description."
    described = sum(
        1 for f in figures if _used(f) and f.figure is not None and not f.figure.decorative
    )
    decorative = sum(
        1 for f in figures if _used(f) and f.figure is not None and f.figure.decorative
    )
    have = "has" if described == 1 else "have"
    html = f"{described} of {plural(len(figures), 'figure')} {have} a short description"
    if decorative:
        html += f"; {decorative} {'is' if decorative == 1 else 'are'} marked as decoration"
    waiting = sum(1 for f in figures if f.pending)
    if waiting:
        html += f"; {waiting} {'waits' if waiting == 1 else 'wait'} for your answer"
    return Row("hear what a figure shows", pdf, html + ".")


def _heading_row(facts: SourceFacts, result: DocumentResult, yes: str) -> Row:
    headings = sum(1 for f in _first_fixes(result).values() if f.kind is Kind.HEADING and _used(f))
    if facts.tagged:
        pdf = "Perhaps: your PDF is tagged, so it may mark headings (we did not check)."
    else:
        pdf = "No: nothing marks a heading"
        pdf += f", though it has {plural(facts.bookmarks, 'bookmark')}." if facts.bookmarks else "."
    html = "No headings found."
    if headings:
        html = f"{yes}: {plural(headings, 'heading')} in one outline."
    return Row("jump from section to section", pdf, html)


def _list_row(facts: SourceFacts, result: DocumentResult, yes: str) -> Row | None:
    ordered = sorted(result.elements, key=lambda e: e.order)
    items = [e for e in ordered if e.kind is Kind.LIST_ITEM]
    if not items:
        return None
    lists = sum(
        1
        for i, e in enumerate(ordered)
        if e.kind is Kind.LIST_ITEM and (i == 0 or ordered[i - 1].kind is not Kind.LIST_ITEM)
    )
    if facts.tagged:
        pdf = "Perhaps: your PDF is tagged, so it may mark lists (we did not check)."
    else:
        pdf = "No: bullets and numbers are read as characters; nothing says “list, 3 items”."
    html = f"{yes}: {plural(lists, 'list')} with {plural(len(items), 'item')}."
    return Row("hear lists as lists", pdf, html)


def _table_row(facts: SourceFacts, result: DocumentResult) -> Row | None:
    tables = [f for f in _first_fixes(result).values() if f.kind is Kind.TABLE]
    if not facts.tables and not tables:
        return None
    if facts.tagged:
        pdf = "Perhaps: your PDF is tagged, so it may mark tables (we did not check)."
    else:
        pdf = "No: a table is read as a run of words, with no headers."
    rebuilt = sum(1 for f in tables if _used(f) and f.table is not None and f.table.grid.is_data)
    as_text = sum(
        1 for f in tables if _used(f) and f.table is not None and not f.table.grid.is_data
    )
    images = sum(1 for f in tables if f.status in KEPT_ORIGINAL_STATUSES)
    html = f"{rebuilt} of {plural(len(tables) or facts.tables, 'table')} rebuilt as data tables"
    if as_text:  # the model judged them not tables of data: their text, in reading order
        html += f"; {as_text} written as text, not a table"
    if images:
        html += f"; {images} {'is' if images == 1 else 'are'} shown as a picture"
    waiting = sum(1 for f in tables if f.pending)
    if waiting:  # as for figures: a proposal still waiting is not settled yet
        html += f"; {waiting} {'waits' if waiting == 1 else 'wait'} for your answer"
    return Row("read a table cell by cell", pdf, html + ".")


def _link_row(facts: SourceFacts, result: DocumentResult, yes: str) -> Row | None:
    """The links the HTML has, and the ones left out on purpose. The PDF's own count is not set
    against them: it counts clickable areas, so a link over two lines is two, and links that
    cover no words are none in the text (T1-15)."""
    if not facts.links:
        return None
    kept = sum(len(e.links) for e in result.elements)
    dropped = sum(n.count for n in result.notices if n.code == "link_scheme_dropped")
    html = f"{yes}: {plural(kept, 'link')}" if kept else "No: no link was kept"
    if not dropped:
        return Row("follow the links", "Yes.", html + ".")
    html += f"; {dropped} {'was' if dropped == 1 else 'were'} not to a web address."
    notice = next(
        (n for n in notice_rules.current(result) if n.code == "link_scheme_dropped"), None
    )
    section = notice_rules.section(notice) if notice is not None else "not_handled"
    href = "#worth-checking-heading" if section == "worth_checking" else "#not-handled-heading"
    return Row("follow the links", "Yes.", html, href, "See the notes")


def _title_row(facts: SourceFacts, title: str) -> Row:
    pdf = "Yes: the PDF has a title." if facts.has_title else "No title: the file name is read."
    return Row("know which document is open", pdf, f"Yes: “{title}”.")


def _language_row(facts: SourceFacts, result: DocumentResult) -> Row:
    pdf = (
        "Yes: your PDF says which language it is in."
        if facts.has_lang
        else "No: the PDF does not say, so the screen reader guesses."
    )
    # An assumed language is a guess, so the HTML side does not say "Yes".
    if language_needs_check(result):
        html = f"{language_line(result)}: look at it under Language below."
    else:
        html = f"Yes: {language_line(result)}."
    return Row("hear the right language", pdf, html)


def before_after(
    result: DocumentResult,
    summary: CheckedSummary | None = None,
    crop_sizes: dict[str, tuple[int, int] | None] | None = None,
    title: str = "",
) -> Card | None:
    """The card, or None for results measured before source facts existed. `title`: the one the
    HTML file has (`documents.document_title`; without it, the suggested one). Its equation
    row and the start of its structure rows ("Yes", or "In the converted parts" when a part
    is a picture or a page is left out) are the summary's (`pipeline.checked_words`)."""
    facts = result.source_facts
    if facts is None:
        return None
    summary = summary or checked.of_result(result)
    yes = checked_words.card_yes(summary)
    rows: list[Row | None] = []
    if facts.equations:
        rows.append(_equation_row(facts, result, summary))
    if facts.bold_maths_letters:
        rows.append(
            Row(
                "tell a bold vector from a plain letter",
                f"No: {plural(facts.bold_maths_letters, 'bold letter')} in the math "
                f"{'is' if facts.bold_maths_letters == 1 else 'are'} stored as plain "
                "letters, so a vector reads like any other letter.",
                f"{yes}: bold letters are written as bold math. A letter whose style differs "
                "from your PDF has a note in the review.",
            )
        )
    rows += [
        _figure_row(facts, result),
        _heading_row(facts, result, yes),
        _list_row(facts, result, yes),
        _table_row(facts, result),
        _link_row(facts, result, yes),
    ]
    # Past seven rows the last ones go: a language to check comes before the title.
    tail = [_title_row(facts, title or suggested_title(result)), _language_row(facts, result)]
    rows += tail[::-1] if language_needs_check(result) else tail
    kept = [row for row in rows if row is not None][:MAX_ROWS]
    return Card(kept, _examples(result, crop_sizes), tagged=bool(facts.tagged))


# --------------------------------------------------------------------------- notices


@dataclass(frozen=True)
class NoticeLine:
    where: str  # "Page 3" or "The whole document"
    text: str  # what it means (`web.messages.NOTICE_MESSAGES`)
    code: str
    count: int
    element_id: str | None
    decision: Literal["open", "made"] | None  # the fix that is its decision, if any
    label: str = ""  # that decision's item ("Table 2"), so two "Decide it" links differ
    # A page kept as a picture whose decision is its group's, listed with its first page:
    # that page's name ("page 2"), and no "Decide it" of its own.
    with_label: str = ""
    # T3-7: the link, figure or table it is about (document content, for the owner's page
    # only), a few words of the paragraph it is in, what that is ("The link text"), and
    # the review screen address of its place (the query after `/jobs/{id}/review?`, "" for
    # the whole document).
    names: tuple[str, ...] = ()
    snippet: str = ""
    lead: str = ""
    place: str = ""
    page: int = 0  # 1-based; 0 for the whole document
    # The same notice on several pages, said once (`_one_line_per_repeat`): each page's number
    # and the review screen address of its place there.
    pages: tuple[tuple[int, str], ...] = ()
    # The page reader's own notes, each with its page's number: document content, like `names`.
    notes: tuple[tuple[int, str], ...] = ()


# Notices whose element's fix is the decision they describe (a table kept as a picture, a
# page or a region of handwriting kept as a picture). Any other notice on an element with
# a decision (a figure telling things apart by colour alone) is about something else: it
# gets no "Decide it".
DECISION_NOTICES = (
    frozenset({"table_not_rebuilt", *notice_rules.TEXT_CODES}) | notice_rules.KEPT_IMAGE_CODES
)


@dataclass(frozen=True)
class HandledLine:
    """What was found and converted, of one kind, with its count: "3 footnotes: kept where
    they fall in the text" (the rows of
    `core.page_checks.TABLE` whose section is "handled")."""

    code: str
    count: int
    text: str


@dataclass
class NoticeLists:
    not_handled: list[NoticeLine] = field(default_factory=list)
    worth_checking: list[NoticeLine] = field(default_factory=list)
    handled: list[HandledLine] = field(default_factory=list)
    # how the file was made, listed in the fold `#results` (`_job_body.html`)
    made: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return len(self.not_handled) + len(self.worth_checking) + len(self.handled)


def _line(
    notice: Notice,
    fixes: dict[str, Fix],
    labels: dict[str, str],
    elements: dict[str, Element] | None = None,
    not_read: frozenset[int] = frozenset(),
) -> NoticeLine:
    fix = fixes.get(notice.element_id or "")
    decision: Literal["open", "made"] | None = None
    label = ""
    if fix is not None and triage.tier_for(fix) == "required" and notice.code in DECISION_NOTICES:
        decision = "open" if fix.pending else "made"
        label = labels.get(fix.element_id, "")
    where = f"Page {notice.page + 1}" if notice.page is not None else "The whole document"
    explained = explain_notice(notice, not_read=notice.page in not_read)
    text, count = explained.text, notice.count
    if explained.counted:  # the count is in the sentence (characters), not "N times"
        count = 1
    found = notice_places.place_of(notice, elements or {}, fixes, labels)
    return NoticeLine(
        where,
        text,
        notice.code,
        count,
        notice.element_id,
        decision,
        label,
        names=found.names,
        snippet=found.snippet,
        lead=found.lead,
        place=found.address,
        page=notice.page + 1 if notice.page is not None else 0,
    )


def notice_lists(result: DocumentResult) -> NoticeLists:
    """The notices as the job page lists them now (see `pipeline.notices.current`)."""
    from readablestem.web.review import item_labels

    fixes = _first_fixes(result)
    labels = item_labels(result)
    elements = {e.id: e for e in result.elements}
    not_read = outcome.not_read_pages(result)
    lists = NoticeLists()
    current = notice_rules.current(result)
    reader_notes = notice_rules.reader_notes_by_kind(result)
    for notice in current:
        if notice_rules.section(notice) == "handled":
            continue
        line = _line(notice, fixes, labels, elements, not_read)
        if notice_rules.section(notice) == "made":
            lists.made.append(line.text)
            continue
        if notice.code == "source_error" and (names := _unknown_commands(result)):
            line = replace(line, names=names, lead="The commands LaTeX did not know", place="")
        if notice.code == notice_rules.CUT_OFF and notice.page is not None:
            pages = tuple(range(notice.page + 1, notice.page + notice.count + 1))
            where = checked_words.page_range(pages)
            line = replace(
                line,
                where=f"{where[0].upper()}{where[1:]}",
                text=checked_words.cut_off_owner_pages(pages)
                + (
                    " Upload a fresh copy, or continue with the pages before them."
                    if notice.review == "required"
                    else " You chose to continue with the pages before them."
                ),
                count=1,
            )
        if notice.code == "source_unread" and (report := result.source_report) is not None:
            # how much was left out, and its first words (document content: the owner's page)
            what = unread_phrase(report.unread_words, report.unread_pictures)
            one = report.unread_words + report.unread_pictures == 1
            text = (
                f"{what[0].upper()}{what[1:]} of the {source_noun(result.origin)} could not be "
                f"read, so {'it is' if one else 'they are'} not in the converted file."
            )
            first = (report.unread_start,) if report.unread_start else ()
            line = replace(line, text=text, count=1, names=first, lead="The first words not read")
        if notice.code in reader_notes:
            noted = tuple((page + 1, text) for page, text in reader_notes[notice.code])
            places = tuple(
                (n, f"mode=page&page={n}#decision-title")
                for n in dict.fromkeys(n for n, _ in noted)
            )
            line = replace(line, notes=noted, count=1, pages=places if len(places) > 1 else ())
        if notice_rules.section(notice) == "worth_checking":
            lists.worth_checking.append(line)
        else:
            lists.not_handled.append(line)
    lists.not_handled = _one_line_per_repeat(
        _one_line_per_kept_page(lists.not_handled, fixes, labels)
    )
    # The exam choice first: it is about the whole file, and a wrong one can give answers away.
    lists.worth_checking = sorted(
        _one_line_per_repeat(lists.worth_checking),
        key=lambda line: line.code != notice_rules.READER_NOTED_EXAM,
    )
    lists.handled = handled_lines(current)
    return lists


def _one_line_per_repeat(lines: list[NoticeLine]) -> list[NoticeLine]:
    """A notice that says the same thing on several pages is one line, where the first of
    them was, naming the pages ("Pages 6, 7, 8 and 9: ..."), each a link to it on its page,
    with the times added up (ux-visual-design #18). Said of several links or figures of one
    page, it is one line naming them all. A line about a decision or a paragraph keeps its own
    line: what it names differs from page to page."""
    lines = _one_line_per_page(lines)
    groups: dict[tuple[str, str], list[NoticeLine]] = {}
    for line in lines:
        if line.page and not (line.decision or line.with_label or line.names or line.snippet):
            groups.setdefault((line.code, line.text), []).append(line)
    out: list[NoticeLine] = []
    for line in lines:
        same = groups.get((line.code, line.text), [])
        if len(same) < 2 or not any(line is s for s in same):
            out.append(line)
        elif line is same[0]:
            pages = tuple((s.page, s.place) for s in same)
            out.append(replace(line, where="Pages", pages=pages, count=sum(s.count for s in same)))
    return out


def _one_line_per_page(lines: list[NoticeLine]) -> list[NoticeLine]:
    """The same notice about several links or figures of one page, as one line with their names."""

    def key(line: NoticeLine) -> tuple[str, str, int, str] | None:
        alone = line.decision or line.with_label or line.snippet or line.notes
        return (
            None
            if alone or not (line.page and line.names)
            else (line.code, line.text, line.page, line.lead)
        )

    groups: dict[tuple[str, str, int, str] | None, list[NoticeLine]] = {}
    for line in lines:
        groups.setdefault(key(line), []).append(line)
    out: list[NoticeLine] = []
    for line in lines:
        same = groups[key(line)] if key(line) is not None else [line]
        if len(same) == 1:
            out.append(line)
        elif line is same[0]:
            names = tuple(dict.fromkeys(name for s in same for name in s.names))
            out.append(
                replace(
                    line,
                    text=NOTICE_MANY.get(line.code, line.text),
                    names=names,
                    lead=line.lead if line.lead.endswith("s") else f"{line.lead}s",
                    place=f"mode=page&page={line.page}#decision-title",
                    count=1 if len(names) == len(same) else sum(s.count for s in same),
                )
            )
    return out


def handled_lines(notices: Iterable[Notice]) -> list[HandledLine]:
    """What was found and converted, one line for each kind with its total: the job page's
    "Handled in this file" and the review record's. `notices` is `notice_rules.current(result)`."""
    handled: Counter[str] = Counter()
    for notice in notices:
        if notice_rules.section(notice) == "handled":
            handled[notice.code] += notice.count
    lines = []
    for code, count in handled.items():
        one, many, done = HANDLED_MESSAGES[code]
        lines.append(HandledLine(code, count, f"{plural(count, one, many)}: {done}"))
    return lines


def _unknown_commands(result: DocumentResult) -> tuple[str, ...]:
    """A source job's commands that LaTeX did not know, in formulas, each once (at most 10):
    names from the source (`DocumentResult.source_report`), for the owner's page."""
    report = result.source_report
    if report is None:
        return ()
    names = dict.fromkeys(m.name for m in report.marks if m.in_formula and m.name)
    return tuple(list(names)[:10])


def _one_line_per_kept_page(
    lines: list[NoticeLine], fixes: dict[str, Fix], labels: dict[str, str]
) -> list[NoticeLine]:
    """A page kept as a picture says it once: its hidden text that was not used joins its
    line, and the pages kept for one reason have one "Decide it", on the first of them
    (the others say they are decided with it)."""
    kept_codes = notice_rules.KEPT_IMAGE_CODES
    kept_at = {line.where: i for i, line in enumerate(lines) if line.code in kept_codes}
    hidden: dict[int, str] = {}  # index of a kept page's line -> its hidden-text sentence
    for line in lines:
        if line.code == "ocr_text_layer_ignored" and line.where in kept_at:
            hidden[kept_at[line.where]] = line.text
    first: dict[str, str] = {}  # group key -> the name of its first page ("page 2")
    out: list[NoticeLine] = []
    for i, line in enumerate(lines):
        if line.code == "ocr_text_layer_ignored" and line.where in kept_at:
            continue  # said on the page's own line
        if i in hidden:
            line = replace(line, text=f"{line.text} {hidden[i]}")
        fix = fixes.get(line.element_id or "")
        key = fix.group_key if fix is not None and line.code in kept_codes else None
        if key and key in first and line.decision is not None:
            line = replace(line, decision=None, with_label=first[key])
        elif key:
            name = labels.get(line.element_id or "", "")
            first[key] = name[:1].lower() + name[1:]
        out.append(line)
    return out


# --------------------------------------------------------------------------- language

SOURCE_WORDS = {
    "pdf": "from your PDF",
    "detected": "detected; your PDF did not say",
    "default": "assumed; your PDF did not say and none was detected",
    "user": "you chose it",
}


def language_label(tag: str) -> str:
    """ "English" for "en", "Portuguese (pt-BR)" for a tag with a region, the tag itself
    for a language the control does not list (`pipeline.language.LANGUAGE_NAMES`, the
    one list of names)."""
    if tag in languages.LANGUAGE_NAMES:
        return languages.LANGUAGE_NAMES[tag]
    name = languages.language_name(tag)
    return f"{name} ({tag})" if name != tag else tag


def language_source(result: DocumentResult) -> str | None:
    """Where the language came from, as far as the result says. A result made before
    the language was detected has "default" whatever the PDF said: the PDF's own /Lang
    (`SourceFacts.has_lang`) means it came from the PDF, and without source facts it is
    not known."""
    if result.lang_source != "default":
        return result.lang_source
    if result.source_facts is None:
        return None
    return "pdf" if result.source_facts.has_lang else "default"


def language_line(result: DocumentResult) -> str:
    """ "English (detected; your PDF did not say)"."""
    words = SOURCE_WORDS.get(language_source(result) or "", "")
    name = language_label(result.lang)
    return f"{name} ({words})" if words else name


def language_needs_check(result: DocumentResult) -> bool:
    """Nobody and nothing says the language (it is assumed), or no one language makes up most of
    the text (`notices.LANGUAGE_CODES`). One the detector was sure of is stated, not asked."""
    return language_source(result) == "default" or any(
        n.code in notice_rules.LANGUAGE_CODES for n in result.notices
    )


def language_choices(current: str) -> list[tuple[str, str]]:
    """(tag, name) for the select in alphabetical order, the current language first if
    it is not listed."""
    choices = sorted(languages.LANGUAGE_NAMES.items(), key=lambda item: item[1])
    if current not in languages.LANGUAGE_NAMES:
        choices.insert(0, (current, language_label(current)))
    return choices


# --------------------------------------------------------------------------- finish line


@dataclass(frozen=True)
class Finish:
    """The finish line (BW1 of the UX review), shown once no decision is open: what people
    reviewed, from the summary (`pipeline.checked_words.finish_sentence`), and the optional
    notes nobody opened, never counted as reviewed."""

    summary: CheckedSummary
    not_handled: int

    def line(self, audience: str) -> str:
        """The sentence, in the words of who is reading (`views.audience_of`)."""
        return checked_words.finish_sentence(self.summary, owner=audience == "owner")

    @property
    def notes(self) -> int:
        return self.summary.unopened

    @property
    def read_on(self) -> str:
        """The day a person said they read it against the original ("" when nobody did)."""
        return checked_words.long_date(self.summary.read_on) if self.summary.read_on else ""

    @property
    def source_name(self) -> str:
        return checked_words.source_noun(self.summary.origin)


def draft_sentence(fixes: list[Fix], origin: str = "pdf") -> str:
    """What students get when a draft is downloaded with decisions open. An equation of a Word
    or LaTeX source has no picture: it is shown as its LaTeX."""
    proposals = [f for f in fixes if f.status is Status.NEEDS_REVIEW]
    left = [f for f in fixes if f.pending and f.status is not Status.NEEDS_REVIEW]
    written = [f for f in left if f.kind is Kind.EQUATION and origin != "pdf"]
    images = [f for f in left if not (f.kind is Kind.EQUATION and origin != "pdf")]
    sentences = []
    if proposals:
        kinds = kinds_phrase(dict(Counter(f.kind.value for f in proposals)))
        sentences.append(f"For {kinds}, students will get the converted version as it is.")
    if images:
        kinds = kinds_phrase(dict(Counter(word_kind(f) for f in images)))
        verb, shown = ("is", "a picture") if len(images) == 1 else ("are", "pictures")
        sentences.append(f"{kinds[0].upper()}{kinds[1:]} {verb} {shown} marked “Not converted”.")
    if written:
        kinds = kinds_phrase(dict(Counter(word_kind(f) for f in written)))
        verb = "is" if len(written) == 1 else "are"
        sentences.append(
            f"{kinds[0].upper()}{kinds[1:]} {verb} shown as LaTeX text marked “Not converted”."
        )
    return " ".join(sentences)


# --------------------------------------------------------------------------- the page


@dataclass
class PageData:
    """Everything the job page shows from a finished job's result."""

    counts: Breakdown
    checked: CheckedSummary  # what was converted, checked and reviewed (`pipeline.checked`)
    found: str  # "Found 19 equations, 7 figures and 36 headings on 13 pages."
    card: Card | None
    notices: NoticeLists
    language: str  # "English (detected; your PDF did not say)"
    lang: str
    language_check: bool  # assumed, or no one language: to be confirmed
    # The empty last pages (1-based) of a PDF that looks cut off, while the owner has not
    # answered (`pipeline.notices.continue_cut_off`).
    cut_off_open: tuple[int, ...]
    language_choices: list[tuple[str, str]]
    first_open: str | None  # the review screen's first open decision (a key)
    finish: Finish
    draft: str  # what students get from a draft download
    # The title the file has without the instructor's choice (T1-7): the field's start.
    title_suggested: str = ""
    title_source: str = ""  # where it comes from, in words (`TITLE_SOURCE_WORDS`)
    # The pages can be opened one by one on the review screen: not a LaTeX source (WS19.6).
    has_pages: bool = True
    described_figure: bool = False  # words stand for a figure: the exam choice matters


def suggested_plan(result: DocumentResult, filename: str = ""):
    """The title students hear when the instructor has not chosen one (T1-7) and where it
    comes from: what the HTML file's `<title>` is (SW14), so the field starts with what the
    file already says."""
    from readablestem.pipeline import assemble

    return assemble.title_plan(result.elements, result.fixes, title=result.title, filename=filename)


def suggested_title(result: DocumentResult, filename: str = "") -> str:
    return suggested_plan(result, filename).text


# What the title field says about the title it starts with, by source (SW14, F-052, F-322).
TITLE_SOURCE_WORDS = {
    "yours": "You chose this title.",
    "pdf": "From the title in your {source}.",
    "heading": "From the first heading.",
    "file": "From the file name.",
    "stock": "No title found: students will hear “Converted document”. Type one.",
}


def found_sentence(result: DocumentResult) -> str:
    """ "Found 3 equations and 2 figures on 4 pages." Pages kept as pictures are not
    "found": the outcome says which they are."""
    kinds = Counter(
        word_kind(f) for f in _first_fixes(result).values() if word_kind(f) == f.kind.value
    )
    pages = plural(result.stats.pages, "page")
    found = kinds_phrase(dict(kinds)) if any(kinds.get(k) for k in KIND_WORDS) else ""
    if result.origin != "pdf":  # a source has no printed pages: one per 3,000 characters
        file = f"a file that counts as {pages}"
        return f"Found {found} in {file}." if found else f"Read {file}."
    return f"Found {found} on {pages}." if found else f"Read {pages}."


def page_data(
    result: DocumentResult,
    last_decision: date | None,
    filename: str = "",
    crop_sizes: dict[str, tuple[int, int] | None] | None = None,
    title: str = "",
) -> PageData:
    from readablestem.web import queue

    counts = breakdown(result.fixes)
    plan = suggested_plan(result, filename)
    summary = checked.of_result(result, reviewed_on=last_decision)
    notices = notice_lists(result)
    first = queue.first_open(queue.decisions(result))
    return PageData(
        counts=counts,
        checked=summary,
        found=found_sentence(result),
        card=before_after(result, summary, crop_sizes, title or plan.text),
        notices=notices,
        language=language_line(result),
        lang=result.lang,
        language_check=language_needs_check(result),
        cut_off_open=tuple(
            p + 1 for p in notice_rules.cut_off_pages(result.notices, open_only=True)
        ),
        language_choices=language_choices(result.lang),
        first_open=first.key if first is not None else None,
        finish=Finish(summary, not_handled=len(notices.not_handled)),
        draft=draft_sentence(result.fixes, result.origin),
        title_suggested=plan.text,
        title_source=TITLE_SOURCE_WORDS[plan.source].format(source=source_noun(result.origin)),
        has_pages=result.origin == "pdf",
        described_figure=notice_rules.has_described_figure(result.fixes),
    )
