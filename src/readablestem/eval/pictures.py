"""A18's count of pictures a student does not get converted, kept beside `eval outputs`.

Read from each conversion's stored result in the measured replay (`eval.measure`, the recorded
answers in place of the provider, nothing spent), with no model and no new conversion step:

- the pictures not converted, by reason: a figure shown as the picture of the original, named
  by why (`handwriting_on_page`, `scanned_page`, a failed or rejected answer, no description
  proposed ...). Equations, tables and paragraphs shown as pictures are counted apart: they
  are not images of the page's own;
- the content pictures with empty alt text on the student page: no alt, or an empty one, on a
  picture the page does not mark as decoration (the audit's `out_alt_missing` on the page);
- the regions called handwriting, each with its page and box (numbers, never words), and the
  notices that go with them.

Counts only: nothing of a document's words is kept. Nothing here gates a release or changes
an output. The `eval pictures` command, its truth list comparison and its report were a
finished measurement and were removed on 2026-12-14 (in git at 079619a8).
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from readablestem.core.types import KEPT_ORIGINAL_STATUSES, DocumentResult, Fix, Kind
from readablestem.pipeline import checked, output_audit
from readablestem.pipeline.notices import HANDWRITING_ON_PAGE, HANDWRITTEN_PAGE, KEPT_IMAGE_CODES

# The reason of a part that is a figure shown as its picture and has none of its own: the
# fix said nothing (`no_answer`), proposed nothing (`no_proposal`), or proposed no alt text
# (`no_description`); `unproven_decoration` is a "decorative" answer the page does not take.
NO_ANSWER, NO_PROPOSAL, NO_DESCRIPTION, UNPROVEN = (
    "no_answer",
    "no_proposal",
    "no_description",
    "unproven_decoration",
)
# What goes with them: the notices of a figure kept as an image, and the one that says the
# drawings of a page were not looked at for handwriting.
NOTICES = KEPT_IMAGE_CODES | {"drawings_not_analysed"}
IMAGE_KINDS = frozenset({"figure", "page", "handwriting"})


def _reason(fix: Fix | None) -> str:
    """Why a figure is shown as its picture."""
    if fix is None:
        return NO_ANSWER
    if fix.status in KEPT_ORIGINAL_STATUSES:
        return fix.reason or fix.status.value
    if fix.figure is None:
        return NO_PROPOSAL
    return UNPROVEN if fix.figure.decorative else NO_DESCRIPTION


def count_document(result: DocumentResult) -> dict[str, Any]:
    """A18's counts of one converted document, as plain data with none of its words."""
    summary = checked.of_result(result).converted
    first: dict[str, Fix] = {}
    for fix in result.fixes:
        first.setdefault(fix.element_id, fix)  # first wins, like DocumentResult.fix_for
    reasons: Counter[str] = Counter()
    other: Counter[str] = Counter()
    for picture in summary.pictures:
        if picture.as_text:
            continue
        if picture.kind in IMAGE_KINDS:
            reasons[_reason(first.get(picture.element_id))] += 1
        else:
            other[picture.kind] += 1
    figures = [
        (element, first.get(element.id))
        for element in sorted(result.elements, key=lambda e: e.order)
        if element.kind is Kind.FIGURE
    ]
    regions = [
        {"page": element.page + 1, "bbox": [round(v, 1) for v in element.bbox]}
        for element, fix in figures
        if fix is not None and fix.reason == HANDWRITING_ON_PAGE
    ]
    notices: Counter[str] = Counter()
    for notice in result.notices:
        if notice.code in NOTICES:
            notices[notice.code] += notice.count
    page = output_audit.read_html(result.html)
    return {
        "images": summary.figures,
        "not_converted": dict(sorted(reasons.items())),
        "other_pictures": dict(sorted(other.items())),
        "empty_alt": sum(
            1 for p in page.pictures if not p.decorative and not (p.alt or "").strip()
        ),
        "decorative": sum(1 for p in page.pictures if p.decorative),
        "handwriting_regions": regions,
        "handwritten_pages": sum(
            1 for _, fix in figures if fix is not None and fix.reason == HANDWRITTEN_PAGE
        ),
        "notices": dict(sorted(notices.items())),
    }


# ----- the report

_TOTALS = ("images", "empty_alt", "decorative", "handwritten_pages")
