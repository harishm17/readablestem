"""What an upload may cost in the passes that read its structure tree and its links, said once.

MuPDF walks a file's structure tree inside calls no budget of ours can stop (a render, the text
layer with its structure collected, the stated-content reader), and walks a page's `/Annots` when
the page is loaded. A file can make either cost minutes, so both are bounded once per upload,
where it is first probed (`web.pdf_probe`), from what the file says, before any pass runs.

- Structure. `MAX_STRUCTURE_WALK` is the most MuPDF's walk of the tree may cost in one pass over
  `WINDOW_PAGES` pages (the `WINDOW_PAGES` largest pages' charges added, in units of about a
  microsecond: `pipeline.layout.stated.walk_cost`). Past it the file is read without its
  structure (`pdf_probe.strip_structure` drops the tree, as the product reads an untagged file)
  and says so with the catalog key `IGNORED_KEY`, which `pipeline.source_facts` turns into the
  `structure_ignored` notice. The largest value seen in 321 course files (400 gathered, 79 held
  back) was 39,003 for a whole file and 5,964 for a page, and in five textbook parts 154,963 and
  6,595; the bound is 12.9 times the largest of them.
- Links. A page may list `MAX_ANNOTS_PAGE` annotations and the `WINDOW_PAGES` largest pages
  together `MAX_ANNOTS_JOB`; past either the file is refused (`too_many_links`) before any page
  is loaded. A real course file had at most 165 on a page and 22,844 in a document. An `/Annots`
  array that is an object of its own and shared by several pages is counted once for each page
  that names it, which is what loading those pages costs.

The window is the product's job size (`config.Settings.max_pages_per_job`, 100 by default): a
job reads at most that many pages of a file, whichever they are. A deployment that allows more
pays in proportion, not without bound.
"""

from __future__ import annotations

WINDOW_PAGES = 100
MAX_STRUCTURE_WALK = 2_000_000
MAX_ANNOTS_PAGE = 5_000
MAX_ANNOTS_JOB = 50_000
# The catalog key of a file whose structure tree was dropped, a name that says why: `COST` (the
# walk is past `MAX_STRUCTURE_WALK`, or cannot be bounded) or `UNREADABLE` (a page could not be
# read to count it). Kept by every part cut from it (`pdf_probe._catalog_keys`); the conversion's
# notice reads it.
IGNORED_KEY = "RSStructureIgnored"
COST = "cost"
UNREADABLE = "unreadable"
REASONS = (COST, UNREADABLE)
