"""What a decision about an equation or a figure rests on, in words: the sentence around it, the
sentence that refers to it, and the readings that disagree. The review screen puts an equation's
reading into its sentence (`EvidenceFinder.around`); the fold "Details" under the question has the
rest, for a reviewer who cannot see the page picture (WS19.7). Document content, shown where
the item's own text is, and never stored or logged."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from readablestem.core.types import INLINE_MARKER_RE, DocumentResult, Element, Fix, Kind
from readablestem.web.listen import speakable
from readablestem.web.reading_chips import OtherReading

NO_TEXT_ROUTES = frozenset({"vision_page", "nothing"})  # where a page's content comes from
MAX_EVIDENCE_CHARS = 300  # of a sentence shown as evidence
NEAR_CHARS = 14  # of words beside an inline equation: about what its picture shows
SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
FIGURE_NUMBER = re.compile(r"\s*(?:figure|fig\.?)\s*(\d+(?:\.\d+)?)", re.IGNORECASE)
IMAGE_ONLY = "This can only be compared with the page picture."
SAID_HERE = "\ue000"  # stands for the equation in hand while a paragraph is cut into sentences


@dataclass
class Reading:
    """One reading of an equation, as speech and as LaTeX."""

    who: str  # "The student page", "The other reading"
    speech: str
    latex: str


@dataclass
class Evidence:
    sentence: str = ""  # an equation: the sentence around it, the proposal read aloud in its place
    readings: list[Reading] = field(default_factory=list)  # two readings that disagree
    reference: str = ""  # a figure: the sentence that refers to it
    image_only: bool = False  # the only evidence is the picture of the page


def _last_words(text: str, limit: int) -> str:
    """The end of `text`, whole words, at most `limit` characters."""
    if len(text) <= limit or text[-limit - 1] == " ":
        return text[-limit:]
    return text[-limit:].partition(" ")[2]


def _first_words(text: str, limit: int) -> str:
    if len(text) <= limit or text[limit] == " ":
        return text[:limit]
    return text[:limit].rpartition(" ")[0]


class EvidenceFinder:
    def __init__(self, result: DocumentResult) -> None:
        self.result = result
        self.elements = {e.id: e for e in result.elements}
        self.first_fix: dict[str, Fix] = {}
        for fix in result.fixes:
            self.first_fix.setdefault(fix.element_id, fix)

    def _no_text_layer(self, index: int) -> bool:
        """The page's content did not come from a text layer (a scan, handwriting, a page
        kept as a picture): what the page says is only in its picture."""
        return any(t.page == index and t.route in NO_TEXT_ROUTES for t in self.result.page_types)

    def _said(self, element_id: str) -> str:
        """An equation as it is read aloud, for the words around it ("[equation]" when the
        proposal has no reading that is words)."""
        fix = self.first_fix.get(element_id)
        said = speakable(fix.equation.speech if fix is not None and fix.equation else "")
        return said or "[equation]"

    def _plain(self, text: str) -> list[str]:
        """The sentences of a paragraph's text, each inline equation read aloud."""
        spoken = INLINE_MARKER_RE.sub(lambda m: self._said(m.group(1)), text)
        return [x for x in SENTENCE_END.split(" ".join(spoken.split())) if x]

    def find(self, fix: Fix, speech: str, other: OtherReading | None = None) -> Evidence | None:
        """What an equation or a figure rests on, as text; and, where an equation's only
        evidence is the picture of the page, that it is. None when there is nothing to say (a
        figure's picture is right there, and its caption has a line of its own). `speech`: the
        proposal read aloud."""
        element = self.elements.get(fix.element_id)
        if element is None:
            return None
        ev = Evidence()
        if fix.kind is Kind.EQUATION:
            said = speakable(speech)
            before, after = self.around(element)
            if before or after:
                ev.sentence = f"{before}{said or '[equation]'}{after}"
            if fix.equation is not None and other is not None:
                ev.readings = [
                    Reading("The student page", said, fix.equation.latex),
                    Reading("The other reading", speakable(other.speech), other.latex),
                ]
            ev.image_only = self._no_text_layer(element.page) or not (ev.sentence or element.text)
        elif fix.kind is Kind.FIGURE and not self._no_text_layer(element.page):
            ev.reference = self._reference_to(element)
        return ev if (ev.sentence or ev.readings or ev.reference or ev.image_only) else None

    def around(self, element: Element) -> tuple[str, str]:
        """The words before and after an equation, as they are read aloud: the rest of its
        sentence when it is in a line of text, else the sentence before it and the one after.
        Empty when the page's words come from its picture, which cannot vouch for them."""
        if self._no_text_layer(element.page):
            return "", ""
        parent = self.elements.get(element.parent_id or "")
        before = after = ""
        if element.display == "inline" and parent is not None and parent.text:
            text = INLINE_MARKER_RE.sub(
                lambda m: SAID_HERE if m.group(1) == element.id else m.group(0), parent.text
            )
            for sentence in self._plain(text):
                if SAID_HERE in sentence:
                    before, _, after = sentence.partition(SAID_HERE)
                    after = after.replace(SAID_HERE, self._said(element.id))
                    break
        else:
            texts = sorted(
                (
                    e
                    for e in self.result.elements
                    if e.page == element.page
                    and e.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM)
                    and e.text
                ),
                key=lambda e: e.order,
            )
            above = [e for e in texts if e.order < element.order]
            below = [e for e in texts if e.order > element.order]
            if above:
                before = " ".join(self._plain(above[-1].text or "")[-1:]) + " "
            if below:
                after = " " + " ".join(self._plain(below[0].text or "")[:1])
        half = MAX_EVIDENCE_CHARS // 2
        if len(before) > half:
            before = "… " + _last_words(before, half)
        if len(after) > half:
            after = _first_words(after, half) + " …"
        return before, after

    def near(self, element: Element) -> tuple[str, str]:
        """The few words printed on each side of an inline equation, as its picture has them, up
        to the next equation of the line."""
        parent = self.elements.get(element.parent_id or "")
        if element.display != "inline" or parent is None or not parent.text:
            return "", ""
        for mark in INLINE_MARKER_RE.finditer(parent.text):
            if mark.group(1) == element.id:
                before = INLINE_MARKER_RE.split(parent.text[: mark.start()])[-1]
                after = INLINE_MARKER_RE.split(parent.text[mark.end() :])[0]
                return _last_words(before, NEAR_CHARS), _first_words(after, NEAR_CHARS)
        return "", ""

    def _reference_to(self, figure: Element) -> str:
        """The sentence of the text that refers to the figure by its number ("Figure 2"),
        the nearest to it, not the caption's own line. "" when it has no number or no one
        refers to it."""
        numbered = FIGURE_NUMBER.match((figure.printed or "") + (figure.caption or ""))
        if numbered is None:
            return ""
        number = re.escape(numbered.group(1))
        mention = re.compile(rf"\b(?:figure|fig\.?)\s*{number}(?!\d|\.\d)", re.IGNORECASE)
        near = min(
            (
                e
                for e in self.result.elements
                if e.kind in (Kind.PARAGRAPH, Kind.LIST_ITEM)
                and e.text
                and mention.search(e.text)
                and not mention.match(e.text.lstrip())
            ),
            key=lambda e: (e.page != figure.page, abs(e.order - figure.order)),
            default=None,
        )
        said: Iterable[str] = self._plain(near.text or "") if near is not None else ()
        return next((s[:MAX_EVIDENCE_CHARS] for s in said if mention.search(s)), "")
