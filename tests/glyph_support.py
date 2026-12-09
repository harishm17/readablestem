"""The glyph account every layout and conversion result must keep (docs/layout.md, "Glyph
ownership"): each glyph of a page's text layer is in one element's ranges or on the page's record
with one reason."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable

from readablestem.core.types import Element, PageGlyphs


def assert_every_glyph_accounted_for(
    elements: Iterable[Element], records: Iterable[PageGlyphs]
) -> None:
    """`elements` and the page `records` (`DocumentResult.page_glyphs`, or `Layout.glyphs` through
    `PageLedger.record`) agree: no glyph in two elements, none held and left out, none left out for
    two reasons, none on no record, and no page that has an element holding text without a
    record."""
    held: Counter[tuple[int, int]] = Counter()
    for element in elements:
        for page, first, stop in element.owned_glyphs:
            held.update((page, g) for g in range(first, stop))
    records = list(records)
    assert records
    assert {page for page, _ in held} <= {r.page for r in records}  # a page with text has a record
    for record in records:
        spans = [span for reason in record.left_out.values() for span in reason]
        left_out: Counter[int] = Counter(g for first, stop in spans for g in range(first, stop))
        ids = {g for page, g in held if page == record.page}
        assert not any(held[(record.page, g)] > 1 for g in ids)  # no glyph in two elements
        assert all(n == 1 for n in left_out.values())  # one reason per glyph
        assert not ids & set(left_out)  # no glyph both held and left out
        assert ids | set(left_out) == set(range(record.glyphs))  # every glyph accounted for
