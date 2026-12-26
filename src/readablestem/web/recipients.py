"""Who receives what a person uploads: the one list the public pages are written from.

`recipients(settings)` is built from the settings, so the privacy page, the account deletion
notes and the launch checks (`ops.launch`) cannot disagree about it: the model provider
(`MODEL_PROVIDER`) and the host.
`privacy_context` is what the /privacy route renders; `notice_text` renders that same page for
the launch checks and strips it to text, so they test what a visitor would read.

Adding a recipient here (a new provider) changes the page; the privacy template
loops over this list and names every entry. Provider-specific retention wording lives in
`templates/_recipients.html`, keyed by the recipient's name.

What each recipient receives is the second list, `sent_material(settings)`: one row per kind
of material (`MATERIALS`), tied to the settings that send it, with what is kept from the
answer and the day the row was first stated in public. The privacy page, the vendor line
(`vendor_sentence`), the offices page, its summary and drawing and the account deletion notes
are written from it, and a production start is refused while a row that is on is not stated
on the rendered page or has no date, or before the day its `starts` names
(`ops.launch.sent_material_problems`); until then the privacy page lists it as coming
(`coming_material`).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import TYPE_CHECKING, Any

import jinja2

from readablestem.web import office_convert, reports
from readablestem.web.dates import format_day
from readablestem.web.events import (
    EVENT_RETENTION_DAYS,
    MAX_SHARE,
    MIN_ACCOUNTS,
    MIN_DOCUMENTS,
)
from readablestem.web.retention import WEEK_DAYS

if TYPE_CHECKING:
    from readablestem.config import Settings

MODEL_COMPANIES = {"anthropic": "Anthropic", "openai": "OpenAI"}


@dataclass(frozen=True)
class Recipient:
    """One company that receives something. `purposes` holds "model" (what `sent_material`
    lists for the model provider: cut-outs, and whole pages when a setting sends them),
    or "hosting"."""

    name: str
    purposes: tuple[str, ...]

    @property
    def gets_documents(self) -> bool:
        """Receives pictures cut from a person's document (a model company)."""
        return "model" in self.purposes


def recipients(settings: Settings) -> list[Recipient]:
    """Every recipient the settings turn on, model provider first, one entry per company."""
    return [
        Recipient(MODEL_COMPANIES[settings.model_provider], ("model",)),
        Recipient("Railway", ("hosting",)),
    ]


def model_vendor(settings: Settings) -> str:
    """The company that gets pictures of equations and figures: the recipient with the
    "model" purpose, so a line that names it stays true if the provider changes."""
    return next(r.name for r in recipients(settings) if "model" in r.purposes)


# ----------------------------------------------------------------------- what is sent


@dataclass(frozen=True)
class Material:
    """One kind of material that leaves the server for a model, and the settings that send it.

    `switches` are the `Settings` fields that turn it on (any one of them is enough); empty
    means it is always sent. `what` is the sentence every long list prints (the privacy page,
    the offices page and its summary); `stored` says what is kept from the answer; `short`
    is its name in the one-line notes (the account deletion notes, the drawing), None when the
    cut-outs' name already covers it; `label` names it in the privacy page's dated list.
    `vendor` holds its words in the one-line vendor sentence
    (`vendor_sentence`), each as (slot, words): "parts" names what the pictures are of,
    "with" goes after "a little nearby text", "also" is a whole-page clause after "and so do".
    `stated` is the
    day the row was first stated in public (its sentence on the privacy page): a production
    start is refused while a row that is on has no date or a date still to come
    (`ops.launch.sent_material_problems`). `starts`: the day it starts being sent in
    production, for a row stated before it is on; from `stated` until it is on, the privacy
    page lists it as a coming change with this day, and a production start that turns it on
    earlier is refused. `whole_pages`: it is a picture of a whole page, not
    of a part of one. `replaces`: the rows this one covers, not listed as sent while it is on
    (the privacy page's dated list keeps them, `stated_material`); `rewords`: what other rows say
    while it is on, as (key, fields), so that no two rows on one page contradict each other.
    `to` is filled by `sent_material`."""

    key: str
    switches: tuple[str, ...]
    what: str
    stored: str
    short: str | None
    label: str
    vendor: tuple[tuple[str, str], ...]
    stated: date | None
    whole_pages: bool = False
    to: tuple[str, ...] = ()
    starts: date | None = None
    replaces: tuple[str, ...] = ()
    rewords: tuple[tuple[str, dict[str, Any]], ...] = ()

    @property
    def stated_text(self) -> str:
        return format_day(self.stated)

    @property
    def starts_text(self) -> str:
        return format_day(self.starts)


# Every kind of material a conversion or a review sends to a model, in the order the lists
# print them. Adding a kind is one row here: the privacy page, the vendor line, the offices
# page, its summary and drawing, the deletion notes and the launch check all read this list.
# Senders (grep the callers of `VisionClient.run`): equation_step and figure_step send the
# cut-outs; table_step the tables;
# notation_memory adds to the equation request; image_page the scanned
# pages; page_reader and page_reader_figures (`page_reader_pass`) the reader's pages and the
# 400 dpi figure close-ups; second_look the same pages once more, with the page as built;
# web.reread the regions and cells read from the review screen.
MATERIALS: tuple[Material, ...] = (
    Material(
        key="cutouts",
        switches=(),
        what="Pictures of the equations and figures cut from your file, with a little of the "
        "nearby text, to propose LaTeX for equations and alt text for figures.",
        stored="The proposed LaTeX, MathML and alt text are kept with the document.",
        short="equation and figure images and nearby text",
        label="Pictures of equations and figures, with a little nearby text",
        vendor=(("parts", "equations"), ("parts", "figures")),
        stated=date(2026, 10, 7),
    ),
    Material(
        key="tables",
        switches=(),
        what="Pictures of the tables cut from your file, to rebuild them as tables.",
        stored="The rebuilt table is kept with the document.",
        short="table images",
        label="Pictures of tables",
        vendor=(("parts", "tables"),),
        stated=date(2026, 10, 9),
    ),
    Material(
        key="notation",
        switches=(),
        what="For a document you upload for one of your courses, that course's notation (its "
        "symbols and what they mean), sent with the equations.",
        stored="Nothing more is kept from the answer than the equations' readings.",
        short="course notation",
        label="A course's notation",
        vendor=(("with", "and, for a document in one of your courses, the course's notation"),),
        stated=date(2026, 10, 9),
    ),
    Material(
        key="reading_order",
        switches=(),
        what="A picture of each whole page, with its lines of text as a numbered list, so a "
        "model can say which lines belong together and in what order to read them.",
        stored="Only the grouping and the order that come back are used; the text of your "
        "document stays the text of your file, and what is kept is counts.",
        short="page pictures",
        label="Pictures of whole pages, with their lines of text, to group and order the text",
        vendor=(("also", "whole pages, to say in what order to read them"),),
        # Stated in public as a coming change on 2026-11-27, a day before the switch goes on in
        # production (privacy.html, "Changes to this notice": before it takes effect).
        # `stated` is the day (UTC) the page saying so went live in production (main
        # f47e0ecc, deployed 2026-11-27).
        stated=date(2026, 11, 27),
        starts=date(2026, 11, 28),
        whole_pages=True,
    ),
    Material(
        key="page_reader",
        switches=("feature_page_reader",),
        what="A picture of each typed page that holds math, with the page's own text, for the "
        "tool to read the page, also when the page has handwriting or a picture on it; "
        "and, for a figure that needs a closer look, a larger picture of that figure. Scanned "
        "and handwritten pages are sent only when you ask for them to be converted.",
        stored="The page as read, its text, its equations, tables and figure descriptions, is "
        "kept with the document, and what it read that needs your decision is shown to you "
        "to decide.",
        short="page pictures",
        label="Pictures of whole pages the tool takes, with their text, and of figures",
        vendor=(("also", "pictures of whole pages, and of figures on them, that the tool reads"),),
        # Stated in public as a coming change on 2026-12-11, a day before the switch goes on in
        # production (privacy.html, "Changes to this notice": before it takes effect).
        stated=date(2026, 12, 11),
        starts=date(2026, 12, 12),
        whole_pages=True,
    ),
    Material(
        key="page_reader_typed",
        switches=("page_reader_typed_pages",),
        what="A picture of every page of a PDF, with the page's own text, for the tool to read "
        "the page; and, for a figure that needs a closer look, a larger picture of that figure. "
        "A file that is made into a PDF to be converted is sent the same way. "
        "A page with nothing on it is not sent, and scanned and handwritten pages are sent only "
        "when you ask for them to be converted.",
        stored="The page as read, its text, its equations, tables and figure descriptions, is "
        "kept with the document, and what it read that needs your decision is shown to you "
        "to decide.",
        short="page pictures",
        label="Pictures of every page of a PDF, with their text, and of figures",
        vendor=(("also", "pictures of every page of a PDF, with its text, that the tool reads"),),
        # To be stated in public as a coming change before the switch goes on in production
        # (privacy.html, "Changes to this notice": before it takes effect).
        stated=date(2026, 12, 24),
        starts=date(2026, 12, 26),
        whole_pages=True,
        # While it is on, the pages the row above names are among these, and the other rows say
        # what they still send beside them.
        replaces=("page_reader",),
        rewords=(
            (
                "reading_order",
                {
                    "what": "For a page of a PDF the tool could not read from its picture, that "
                    "picture again, with the page's lines of text as a numbered list, so a model "
                    "can say which lines belong together and in what order to read them.",
                    "stored": "Only the grouping and the order that come back are used; the text "
                    "of such a page stays the text of your file, and what is kept is counts.",
                    "vendor": (),
                },
            ),
            (
                "page_reader_scans",
                {
                    "what": "If you check “Convert scanned or handwritten pages”, the tool also "
                    "takes each scanned or handwritten page, and each page of drawings with no "
                    "text it can use: a picture of the whole page, with any text the file holds "
                    "for it, and a larger picture of a figure that needs a closer look, to read "
                    "it.",
                },
            ),
        ),
    ),
    Material(
        key="page_reader_scans",
        switches=("page_reader_scans",),
        what="If you check “Convert scanned or handwritten pages”, the tool also takes "
        "each scanned or handwritten page and each typed page with something its text cannot "
        "explain: a picture of the whole page, with the page's own text, and a larger picture "
        "of a figure that needs a closer look, to read it.",
        stored="The page as read is kept with the document, and what it read that needs your "
        "decision is shown to you to decide.",
        short="page pictures",
        label="Pictures of scanned, handwritten and other pages the tool takes when you "
        "ask for scans",
        vendor=(("also", "pictures of the pages the tool takes when you ask for scans"),),
        # Stated in public as a coming change on 2026-12-12, a day before the switch goes on in
        # production (privacy.html, "Changes to this notice": before it takes effect).
        stated=date(2026, 12, 12),
        starts=date(2026, 12, 13),
        whole_pages=True,
    ),
    Material(
        key="second_look",
        switches=("feature_second_look",),
        what="Each page the tool read from its picture is sent once more: the same picture, with "
        "the finished page as text, so a model can compare the two and say what is wrong.",
        stored="What it says is wrong is kept with the document and shown to you to decide. "
        "Students do not see it.",
        short="page pictures",
        label="Pictures of the pages the tool read, once more, with the finished page, to check it",
        vendor=(("also", "those pages once more, with the finished page, to check it"),),
        # Stated in public as a coming change before the switch goes on in production
        # (privacy.html, "Changes to this notice": before it takes effect).
        stated=date(2026, 12, 26),
        starts=date(2026, 12, 27),
        whole_pages=True,
    ),
    Material(
        key="scanned_pages",
        switches=("feature_image_pages",),
        what="If you check “Convert scanned or handwritten pages”, a picture of each scanned "
        "or handwritten page, and of parts of it that need a second look, to read it.",
        stored="The text read from the page is kept with the document, and what it read that needs "
        "your decision is shown to you to decide.",
        short="page pictures",
        label="Pictures of scanned or handwritten pages you ask to have converted",
        vendor=(("also", "whole pages you ask to have read as scans"),),
        stated=date(2026, 10, 21),
        whole_pages=True,
    ),
    Material(
        key="review_reads",
        switches=(),
        what="On the review screen, a picture of a region you mark as an equation, or of a "
        "table cell you ask to have read as math, with a little of the nearby text.",
        stored="The reading is kept with the document as a proposal for you to decide on.",
        short=None,
        label="Pictures of regions and table cells you ask to have read on the review screen",
        vendor=(),
        # Sent since the review actions were built (T3-5, T3-11), and first named on its own
        # in the release that went live on this day (pull request 172; the sentence was
        # written on 2026-11-11, but the privacy page a visitor could read did not carry it
        # before the release). Before, only as "images of those parts of the page".
        stated=date(2026, 11, 19),
    ),
)


def _join(words: list[str]) -> str:
    """Words as a list in a sentence: a; a and b; a, b and c."""
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def material_on(material: Material, settings: Settings) -> bool:
    """Whether these settings send this kind of material."""
    return not material.switches or any(getattr(settings, s) for s in material.switches)


def sent_material(settings: Settings) -> list[Material]:
    """Every kind of material these settings send to a model, each with the company that
    receives it (`to`): the model provider. A row that is on may cover others and say how the
    rest read beside it (`Material.replaces`, `Material.rewords`)."""
    vendor = model_vendor(settings)
    on = [m for m in MATERIALS if material_on(m, settings)]
    covered = {key for m in on for key in m.replaces}
    said = {key: fields for m in on for key, fields in m.rewords}
    return [replace(m, to=(vendor,), **said.get(m.key, {})) for m in on if m.key not in covered]


def stated_material(settings: Settings) -> list[Material]:
    """Every row that is on, the ones another row covers included, for the privacy page's list
    of the day each kind was first named there."""
    return [m for m in MATERIALS if material_on(m, settings)]


def coming_material(settings: Settings) -> list[Material]:
    """The kinds of material these settings do not send yet that the privacy page already
    states as coming: stated by today (UTC), with the first day they may start."""
    today = datetime.now(UTC).date()
    vendor = model_vendor(settings)

    return [
        replace(m, to=(vendor,))
        for m in MATERIALS
        if not material_on(m, settings)
        and m.starts is not None
        and m.stated is not None
        and m.stated <= today
    ]


def vendor_sentence(settings: Settings) -> str:
    """The one line beside the upload button and on the landing page, built from
    `sent_material`. With the cut-outs, the tables and the scanned pages on it is the
    sentence the page has said since D-008."""
    vendor = model_vendor(settings)
    models = "Anthropic's Claude models" if vendor == "Anthropic" else f"{vendor}'s models"
    slots: dict[str, list[str]] = {"parts": [], "with": [], "also": []}
    for m in sent_material(settings):
        for slot, words in m.vendor:
            slots[slot].append(words)
    nearby = " ".join(["a little nearby text", *slots["with"]])
    line = f"Pictures of the {_join(slots['parts'])} in your file, with {nearby}, go to {models}"
    line += " to propose readings"
    if slots["also"]:
        line += ", and so do " + " and ".join(slots["also"])
    return line + ". They are not used to train models."


def notation_words(settings: Settings) -> dict[str, str]:
    """The course notation disclosure, in the two places a person is told it: `course` (the
    course pages) and `upload` (the upload form's course choice). Built from the same facts
    as the `notation` row of `MATERIALS`: the company is the model provider (`model_vendor`),
    what is sent is each symbol's styled letter, its name and its meaning, at most
    `MAX_CONTEXT_ENTRIES` of them with each equation, and not the notes
    (`pipeline.notation_memory.notation_context`); who else sees the list is the course's
    name and the symbols that concern an equation, shown to a person who reviews a shared
    document (`web.notation.card_notation`, the job page's line)."""
    from readablestem.pipeline.notation_memory import MAX_CONTEXT_ENTRIES

    vendor = model_vendor(settings)

    def sent(documents: str) -> str:
        return (
            f"are sent to {vendor}, the model provider, with each equation of {documents}, "
            f"at most {MAX_CONTEXT_ENTRIES} symbols with each equation"
        )

    return {
        "course": (
            "Only you can open a course\u2019s list. A person you share a document with to review "
            "sees the course\u2019s name, the symbols the document was read with and, for each "
            "equation they review, the ones that apply to it. The symbols and their meanings "
            f"{sent('the documents you convert in the course')}. Your notes are not sent."
        ),
        "upload": (f"If the course has symbols, they and their meanings {sent('this document')}."),
    }


def material_context(settings: Settings) -> dict[str, Any]:
    """What every page that states what is sent renders with (`deps.render` adds it to all
    pages; `privacy_context` to the privacy page and the offices pages)."""
    sent = sent_material(settings)
    return {
        "sent_material": sent,
        "stated_material": stated_material(settings),
        "coming_material": coming_material(settings),
        "vendor_sentence": vendor_sentence(settings),
        # The short names, for the one-line notes: "equation and figure images and nearby
        # text and page pictures".
        "sent_short": _join(list(dict.fromkeys(m.short for m in sent if m.short))),
        "whole_pages_sent": any(m.whole_pages for m in sent),
        # A page is read from its picture (text comes back), not only put in order.
        "pages_read": any(m.whole_pages and m.key != "reading_order" for m in sent),
        "notation_words": notation_words(settings),
    }


def listen_kept_documents() -> int:
    """How many documents' places the Listen page keeps in the browser (`KEEP` in
    static/listen.js): the notice says it, so it reads it."""
    from readablestem.web.app import STATIC_DIR

    found = re.search(r"var KEEP = (\d+);", (STATIC_DIR / "listen.js").read_text("utf-8"))
    if found is None:
        raise RuntimeError("static/listen.js has no `var KEEP = <number>;` line")
    return int(found.group(1))


def privacy_context(settings: Settings) -> dict[str, Any]:
    """The variables /privacy renders with (besides the page-wide ones `deps.render` adds,
    which `notice_text` supplies for itself)."""
    from readablestem.web.app import SESSION_MAX_AGE_S

    return {
        # The page names usage events only when they are recorded.
        "events_on": settings.events_enabled,
        "event_days": EVENT_RETENTION_DAYS,
        # Problem reports (`web.reports`): how long one is kept after it is closed, and at most.
        "report_closed_days": reports.CLOSED_DAYS,
        "report_max_days": reports.MAX_DAYS,
        # What the content features send and keep, only when they are on.
        # A person can be given every document of a course (WS27.1): the page says so.
        "course_grants_on": settings.feature_course_grants,
        "image_pages_on": settings.feature_image_pages,
        "microsoft_on": settings.ms_sign_in_enabled,
        # Word and PowerPoint uploads are taken (T3-30): the page says how they are handled,
        # naming only the kinds this installation converts (ux-instructor row 21).
        **office_convert.office_context(
            office_convert.input_kinds(settings), settings.feature_word_source
        ),
        # LaTeX source uploads: the route narrows this to "and the sandbox probe passed"; the
        # launch checks read the setting, which is what a start would turn on.
        "latex_source": settings.feature_latex_source,
        # A .docx read from the file itself and kept as uploaded (the route narrows it, as for
        # LaTeX source).
        "word_source": settings.feature_word_source,
        "week_days": WEEK_DAYS,
        # What the notice says of the sign-in cookie and the form tokens (`app.SESSION_MAX_AGE_S`)
        # and of Listen's places kept in the browser. The backups' days stay typed in the notice:
        # they are the host's schedule, checked against `offices.BACKUP_DAYS`.
        "session_days": SESSION_MAX_AGE_S // 86400,
        "listen_keep": listen_kept_documents(),
        # Totals of review outcomes are read only above these counts (`events.outcome_cells`).
        "outcome_min_accounts": MIN_ACCOUNTS,
        "outcome_min_documents": MIN_DOCUMENTS,
        "outcome_max_share": MAX_SHARE,
        # Which companies receive pictures and nearby text, and the rest of the page's list.
        "recipients": recipients(settings),
        # What each of them receives (the list above, `sent_material`).
        **material_context(settings),
    }


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:
            self._skip += 1

    def handle_endtag(self, tag: str) -> None:
        if tag in {"script", "style"} and self._skip:
            self._skip -= 1

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)


def html_text(page: str) -> str:
    """The visible text of a page: tags and comments dropped, entities decoded, blanks
    collapsed."""
    parser = _Text()
    parser.feed(page)
    parser.close()
    return re.sub(r"\s+", " ", " ".join(parser.parts)).strip()


def notice_text(settings: Settings, *, templates_dir: Path | None = None) -> str | None:
    """The privacy page as a visitor would read it with `settings`, as plain text; None when
    the template does not exist. A provider that the page would not name is not named here
    either. `templates_dir`: another folder of templates (a test's stand-in)."""
    return _page_text("privacy.html", settings, templates_dir=templates_dir)


def vendor_line_text(settings: Settings, *, templates_dir: Path | None = None) -> str | None:
    """The vendor line (beside the upload button and on the landing page) as a visitor would
    read it with `settings`, as plain text; None when its template does not exist."""
    return _page_text("_vendor_line.html", settings, templates_dir=templates_dir)


def _page_text(name: str, settings: Settings, *, templates_dir: Path | None = None) -> str | None:
    """Template `name` rendered with `settings`, tags stripped; None when it does not exist.
    Rendered from the real template with the privacy route's own context (`privacy_context`)
    and the page-wide values the pages read."""
    from readablestem.web.app import TEMPLATES_DIR, make_templates

    folder = templates_dir or TEMPLATES_DIR
    if not (folder / name).is_file():
        return None
    env = make_templates().env.overlay(
        loader=jinja2.FileSystemLoader(folder), undefined=jinja2.ChainableUndefined
    )
    context: dict[str, Any] = {
        **privacy_context(settings),
        "model_vendor": model_vendor(settings),
        "contact_email": settings.contact_email,
        "retention_hours": settings.retention_hours,
        "opt_in_days": settings.opt_in_retention_days,
        "signup_open": settings.signup_open,
        "analytics_on": settings.analytics_enabled,
        "analytics_events": [],
        "source_url": settings.source_url,
        "feedback_url": settings.feedback_url,
    }
    return html_text(env.get_template(name).render(context))
