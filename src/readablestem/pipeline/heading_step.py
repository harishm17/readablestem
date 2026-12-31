"""Heading fixes. Deterministic: no model call.

Turns `Kind.HEADING` elements into `Fix(kind=HEADING, heading=HeadingFix(level, text))`.
Levels come from `pdf_pages.heading_levels`, with those that the PDF's outline states
(`heading_series.level_outline`) and the headings of one numbered
series at one level (`heading_series.level_series`); this step repairs the outline
so it never skips a level going down (h1 -> h3 becomes h1 -> h2) and the first heading is
h1 or h2, and decides which headings need a person's decision.

Every heading is written as a heading, and none asks a person to decide because of what this
step knows about it: a heading has evidence and no reading to check, and weak evidence is not a
checked reason (`core.triage.REASONS`). The one thing the step says is whether the evidence is
weak: the note `heading.weak_evidence`, review "optional". A heading has strong evidence when it
is set larger than the body text, has a section number, is a heading in the PDF's own tags or
bookmarks, or is the word "Abstract" alone on its line. At body size, the
"numbered section" reason needs a real section shape (`headings.section_number`: "2.3 Units
of Speed", "Chapter 2"; not "2 kg", "12 Metres", "0.5 s" or "10 October 2026"), so quantities and
dates are never numbered headings. All capitals, few letters, a list-style number or a full stop at
the end say nothing against a heading with strong evidence, and nothing more about one without it.
A stored result keeps its groups, its older notes and its words.

Bold run-in labels ("Solution", "Discussion", "Procedure" in an OpenStax worked example)
are not headings in OpenStax's gold outline. No geometric rule separated them from real
box headings, but a narrow one is used: a bold line at
body size whose text is one of a few label words and which repeats in the document gets
`pdf_pages.REASON_RUN_IN_LABEL` and is written as bold text (`run_in_labels`). Any other bold
line is not guessed at: it is a heading with the note.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from itertools import pairwise

from readablestem.core import triage
from readablestem.core.types import (
    HEADING_REPEATS_ABOVE,
    Check,
    Element,
    Fix,
    HeadingFix,
    Kind,
    Status,
)
from readablestem.pipeline.heading_series import level_outline, level_series
from readablestem.pipeline.pdf_pages import (
    REASON_ABSTRACT,
    REASON_LARGER_FONT,
    REASON_NUMBERED,
    REASON_RUN_IN_LABEL,
    heading_levels,
    tagged_level,
)


def heading_fixes(elements: list[Element]) -> list[Fix]:
    """One fix per heading element, in reading order, with a repaired outline.

    A heading whose text is the same as the heading directly above it (nothing between
    them), at any level, is not a second heading: it gets a fix that writes it as bold
    text (`repeated_above`), and takes no part in the outline, the levels or the groups.
    OpenStax prints a box's label and its title as two lines ("Teacher Support" twice);
    a screen-reader user who navigates by headings should hear it once. The same text
    with content between the two copies is a real second heading and stays one.

    A bold run-in label that layout found repeating ("Solution" under every example,
    `pdf_pages.REASON_RUN_IN_LABEL`) is written the same way: bold text, not a heading."""
    repeats = repeated_above(elements) | run_in_labels(elements)
    headings = sorted(
        (e for e in elements if e.kind == Kind.HEADING and e.id not in repeats),
        key=lambda e: e.order,
    )
    raw = level_series(headings, *level_outline(headings, heading_levels(headings)))
    levels = repair_outline([raw[h.id] for h in headings])
    fixes = [_fix(h, level) for h, level in zip(headings, levels, strict=True)]
    bold = [_bold_text_fix(e) for e in elements if e.id in repeats]
    order = {e.id: e.order for e in elements}
    return sorted([*fixes, *bold], key=lambda fix: order[fix.element_id])


def repeated_above(elements: Sequence[Element]) -> set[str]:
    """Ids of the headings that repeat the heading directly above them.

    "Directly above" is the previous element in reading order (any page). The text is the
    same after `label_key` (case, spacing and punctuation aside); the level does not
    matter, so "Teacher Support" at h2 over "Teacher Support" at h3 is one heading (T1-13
    first required the same level too, because the development set's gold counts both
    lines as headings; the student-facing outline won). A
    third copy repeats the second, so a run of copies keeps only the first as a heading.
    A label with no letters or digits ("-") never counts."""
    found: set[str] = set()
    ordered = sorted(elements, key=lambda e: e.order)
    for above, element in pairwise(ordered):
        if above.kind != Kind.HEADING or element.kind != Kind.HEADING:
            continue
        label = label_key(element.text or "")
        if label and label == label_key(above.text or ""):
            found.add(element.id)
    return found


def run_in_labels(elements: Sequence[Element]) -> set[str]:
    """Ids of the headings that are bold run-in labels (`pdf_pages.REASON_RUN_IN_LABEL`).

    The PDF's own word wins: a label that the tags or the bookmarks call a heading
    (`tagged_level`) stays one."""
    return {
        e.id
        for e in elements
        if e.kind == Kind.HEADING and REASON_RUN_IN_LABEL in e.reasons and tagged_level(e) is None
    }


def _bold_text_fix(element: Element) -> Fix:
    """Accepted, with no heading: the assembler writes the text bold, in a paragraph (the
    reason is the one it looks for, `HEADING_REPEATS_ABOVE`, whatever made the choice)."""
    return Fix(
        element_id=element.id,
        kind=Kind.HEADING,
        status=Status.ACCEPTED,
        reason=HEADING_REPEATS_ABOVE,
        review="none",
    )


def repair_outline(levels: Sequence[int]) -> list[int]:
    """Levels that never step down by more than one; the first heading is h1 or h2.

    Siblings stay siblings: each heading goes one level below the nearest earlier heading
    with a smaller raw level, so h1, h3, h3, h2, h3 becomes h1, h2, h2, h2, h3. A repair
    only ever raises a heading (smaller number); going back up the outline is always fine.
    """
    repaired: list[int] = []
    open_parents: list[tuple[int, int]] = []  # (raw level, repaired level)
    for raw in levels:
        while open_parents and open_parents[-1][0] >= raw:
            open_parents.pop()
        level = open_parents[-1][1] + 1 if open_parents else min(raw, 2)
        open_parents.append((raw, level))
        repaired.append(level)
    return repaired


def label_key(text: str) -> str:
    """A heading's label for grouping: NFKC, case-folded, letters and digits only."""
    folded = unicodedata.normalize("NFKC", text).casefold()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in folded).split())


def _strong(element: Element) -> bool:
    """Does something in the file say this is a heading (layout's reason codes): a larger font, a
    section number, the PDF's own tags or bookmarks, the word "Abstract" alone on its line? A
    heading with none of them (bold at body size) is weak."""
    return (
        not {REASON_LARGER_FONT, REASON_NUMBERED, REASON_ABSTRACT}.isdisjoint(element.reasons)
        or tagged_level(element) is not None
    )


def _fix(element: Element, level: int) -> Fix:
    text = " ".join((element.text or "").split())
    if not text:
        return Fix(
            element_id=element.id,
            kind=Kind.HEADING,
            status=Status.ABSTAINED,
            reason="heading.empty_text",
            checks=[Check(name="heading.text", passed=False, code="heading.empty_text")],
            review=triage.required("heading.empty_text", Kind.HEADING, element_id=element.id),
        )
    strong = _strong(element)
    return Fix(
        element_id=element.id,
        kind=Kind.HEADING,
        status=Status.ACCEPTED,
        heading=HeadingFix(level=level, text=text),
        checks=[
            Check(
                name="heading.evidence",
                passed=strong,
                severity="warning",
                code=None if strong else "heading.weak_evidence",
            )
        ],
        review="none" if strong else "optional",
    )
