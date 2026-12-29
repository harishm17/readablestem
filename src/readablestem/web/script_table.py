"""The table "what a screen reader says" (templates/_script_table.html): pieces of a page, what is
read from the PDF, and what is read from the web page. The landing page and `/demo/compare` show it.

A row is plain data, so the landing page can keep its three in a file (`static/hero/hero.json`,
written by scripts/hero_assets.py) and the demo can build its rows from the stored result:

- `label`: which piece it is; `mathml` or `picture` (`src`, `width`, `height`, `alt`): what it
  looks like;
- `pdf`: the reading in parts; a gap is drawn between two parts, where the page has a line
  that its text does not mention;
- `web`: the reading as (words, is it marked: a fraction's line, a heading's level);
- `note`: one more sentence about the web page's side, or "".
"""

from __future__ import annotations

import re

from readablestem.core.types import DocumentResult, HeadingFix, TableGrid

# What `pipeline/speech.py` says for a fraction's line, which the PDF's text does not have. Rows
# and subscripts are not marked: with them, most of a long equation would be.
_STRUCTURE = re.compile(r"\b(the fraction|over|end fraction)(?=[ ,;]|$)")


def said_parts(speech: str) -> list[tuple[str, bool]]:
    """An equation's reading, split so that the words for its fractions can be marked."""
    parts = [(words.strip(), i % 2 == 1) for i, words in enumerate(_STRUCTURE.split(speech))]
    return [part for part in parts if part[0]]


def heading_parts(heading: HeadingFix) -> list[tuple[str, bool]]:
    return [(f"heading level {heading.level}", True), (f", {heading.text}", False)]


def headings_note(result: DocumentResult) -> str:
    """What the list of headings is for: they are how a screen reader user moves about."""
    count = sum(1 for fix in result.fixes if fix.heading is not None)
    return f"A student can jump to it from a list of {count} headings."


def points_note(table: TableGrid) -> str:
    """A graph's first two points and its last, with the units its data table's headers name."""
    rows = [[cell.text or "" for cell in table.cells if cell.row == r] for r in range(table.rows)]
    units = [found[1] if (found := re.search(r"\((.+)\)", name)) else "" for name in rows[0]]
    first, second, *_, last = [
        ", ".join(f"{value}\u00a0{unit}".strip() for value, unit in zip(row, units, strict=True))
        for row in rows[1:]
    ]
    return f"Then its points as a table: {first}; {second}; up to {last}."
