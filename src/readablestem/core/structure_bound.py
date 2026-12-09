"""What an upload may cost in its links, said once, and the key of a file whose tree was dropped.

MuPDF walks a page's `/Annots` when the page is loaded, and a file can make that cost minutes, so
it is bounded once per upload, where it is first probed (`web.pdf_probe`), from what the file
says, before any page is loaded: a page may list `MAX_ANNOTS_PAGE` annotations and the
`WINDOW_PAGES` largest pages together `MAX_ANNOTS_JOB`; past either the file is refused
(`too_many_links`). A real course file had at most 165 on a page and 22,844 in a document. An
`/Annots` array that is an object of its own and shared by several pages is counted once for each
page that names it, which is what loading those pages costs.

The window is the product's job size (`config.Settings.max_pages_per_job`, 100 by default): a
job reads at most that many pages of a file, whichever they are. A deployment that allows more
pays in proportion, not without bound.

The structure tree has no bound here: MuPDF never runs a page of a file that has one
(`core.structure_move`). `IGNORED_KEY` is what an upload carried before that, for a tree it
dropped because its walk cost too much: the files stored then still have it, and every part cut
from them keeps it (`pdf_probe._catalog_keys`); `pipeline.source_facts.structure_notices` turns
it into the `structure_ignored` notice.
"""

from __future__ import annotations

WINDOW_PAGES = 100
MAX_ANNOTS_PAGE = 5_000
MAX_ANNOTS_JOB = 50_000
IGNORED_KEY = "RSStructureIgnored"
# What that key's name says (older files): "cost", or "unreadable" for a page that could not be
# read to count the walk.
REASONS = ("cost", "unreadable")
