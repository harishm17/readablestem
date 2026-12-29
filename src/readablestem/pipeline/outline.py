"""The PDF's own outline (bookmarks) as the first signal for headings and their levels.

A PDF made from Word, LaTeX with hyperref, InDesign or a browser's print often carries an
outline: titles with levels and a page each (`Document.get_toc`). The author or the tool
wrote it from the document's real structure, so where it agrees with the page text it says
more than font sizes can (docs/layout.md, "The PDF's outline"):

- a heading that layout found, whose text is a bookmark's title on that bookmark's page,
  has the bookmark's level (`REASON_OUTLINE`, "outline heading h2"); the heading step treats
  it like a tagged heading (`pdf_pages.tagged_level`), and a real tag wins over it;
- a paragraph that is a bookmark's title becomes a heading only if it looks like one
  (`_promotion`): short, no sentence end, and either bold or set larger than the body
  text (`REASON_OUTLINE`, as above) or set off by space above it (`REASON_OUTLINE_WEAK`,
  "outline candidate h2": the bookmark's level, but weak evidence, so an optional note
  like any bold body-size line). A tool that bookmarks every short paragraph does not turn
  them all into headings: if more than `MAX_PROMOTED_SHARE` of the document's paragraphs
  (and more than `MIN_PROMOTED` of them) would be promoted, none is;
- the heading's text becomes the bookmark's title when the two differ only in spacing,
  case, punctuation or the letter styles of maths (a math-italic letter in the page text);
- no bookmark is used unless the outline is *consistent* with the pages: at least
  `MIN_MATCH_SHARE` of the bookmarks that point into the pages analysed name a line of
  that page. An outline of another edition of the document, or one made by a tool that
  numbers every page, is ignored whole;
- an outline with one level only is ignored when the headings it names are set in
  different sizes: the sizes are the better evidence of depth then.

Bookmarks never touch a line that is not a plain title: a paragraph with maths, a list
item, code, a glossary entry or a line over 200 characters stays what it is. Reading never
fails a conversion: an outline that cannot be read gives none.
"""

from __future__ import annotations

from readablestem.core.types import Element

REASON_OUTLINE = "outline heading h"
REASON_OUTLINE_WEAK = "outline candidate h"


def weak_level(element: Element) -> int | None:
    """The level of a weak outline promotion (`REASON_OUTLINE_WEAK`), else None."""
    for reason in element.reasons:
        if reason.startswith(REASON_OUTLINE_WEAK) and reason[len(REASON_OUTLINE_WEAK) :].isdigit():
            return int(reason[len(REASON_OUTLINE_WEAK) :])
    return None
