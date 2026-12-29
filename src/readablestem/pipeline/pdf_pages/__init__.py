"""What a PDF's pages state: text lines, drawings, crops and tags. Deterministic; no model calls.

Untrusted input: MuPDF is C code parsing bytes from the internet, and some damaged files
make it abort the whole process (a glibc double free while rendering). Before a page is
extracted or rendered in this process, `page_facts.read` and `crop` have a child process do the
same once (`_probe_pages`); a child that dies or hangs makes the file
`PdfRefused("unreadable")`. Before that, `page_facts.read` counts how far the selected pages'
drawing instructions inflate and refuses them over the content budget
(`core.content_budget`, `PdfRefused("content_too_large")`), since every step parses them.
MuPDF's own error and warning printing is switched off: it quotes content-stream tokens
and resource names from the PDF, which must not reach the logs.

Thread safety: PyMuPDF is not thread-safe, so every PyMuPDF call here runs under one
module lock. `crop` keeps a small cache of opened documents keyed by the PDF bytes, which
expires after `DOCUMENT_CACHE_TTL_S` of disuse; call `release(pdf_bytes)` when a document
is finished so its content does not stay in memory even that long.
"""

from __future__ import annotations

from readablestem.pipeline.pdf_pages.access import (
    _LOCK,
    CROP_PAD,
    crop,
    release,
)
from readablestem.pipeline.pdf_pages.context import (
    PdfRefused,
)
from readablestem.pipeline.pdf_pages.crop_edges import clear_region
from readablestem.pipeline.pdf_pages.drawings import (
    MIN_IMAGE_PT,
    _page_paths,
)
from readablestem.pipeline.pdf_pages.glyphs import (
    _BOLD_FONT,
    _TEXT_MAP,
    _Char,
)
from readablestem.pipeline.pdf_pages.headings import (
    REASON_ABSTRACT,
    REASON_IMAGE_HEADING,
    REASON_LARGER_FONT,
    REASON_NUMBERED,
    REASON_RUN_IN_LABEL,
    REASON_TAGGED,
    heading_levels,
    page_read_level,
    tagged_level,
)
from readablestem.pipeline.pdf_pages.line_joins import _line_break
from readablestem.pipeline.pdf_pages.page_text import (
    CheckPage,
    FormField,
    Glyph,
    Highlight,
    Strike,
    _page_rows,
    check_page,
    page_glyphs,
    page_paint,
    page_rules,
    take_form_fields,
)
from readablestem.pipeline.pdf_pages.page_visit import _meaningful_title
from readablestem.pipeline.pdf_pages.shared import (
    REASON_HALF_FRACTION,
    _Row,
)

__all__ = [
    "CROP_PAD",
    "MIN_IMAGE_PT",
    "REASON_ABSTRACT",
    "REASON_HALF_FRACTION",
    "REASON_IMAGE_HEADING",
    "REASON_LARGER_FONT",
    "REASON_NUMBERED",
    "REASON_RUN_IN_LABEL",
    "REASON_TAGGED",
    "_BOLD_FONT",
    "_LOCK",
    "_TEXT_MAP",
    "CheckPage",
    "FormField",
    "Glyph",
    "Highlight",
    "PdfRefused",
    "Strike",
    "_Char",
    "_Row",
    "_line_break",
    "_meaningful_title",
    "_page_paths",
    "_page_rows",
    "check_page",
    "clear_region",
    "crop",
    "heading_levels",
    "page_glyphs",
    "page_paint",
    "page_read_level",
    "page_rules",
    "release",
    "tagged_level",
    "take_form_fields",
]
