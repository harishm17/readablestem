"""PDF -> document layout: elements in reading order. Deterministic; no model calls.

How a page is read, step by step, with the thresholds and the known failure modes: docs/layout.md,
"How a page is read".

Untrusted input: MuPDF is C code parsing bytes from the internet, and some damaged files
make it abort the whole process (a glibc double free while rendering). Before a page is
extracted or rendered in this process, `analyze` and `crop` have a child process do the
same once (`_probe_pages`); a child that dies or hangs makes the file
`LayoutError("unreadable")`. Before that, `analyze` counts how far the selected pages'
drawing instructions inflate and refuses them over the content budget
(`core.content_budget`, `LayoutError("content_too_large")`), since every step parses them.
MuPDF's own error and warning printing is switched off: it quotes content-stream tokens
and resource names from the PDF, which must not reach the logs.

Thread safety: PyMuPDF is not thread-safe, so every PyMuPDF call here runs under one
module lock. `crop` keeps a small cache of opened documents keyed by the PDF bytes, which
expires after `DOCUMENT_CACHE_TTL_S` of disuse; call `release(pdf_bytes)` when a document
is finished so its content does not stay in memory even that long.
"""

from __future__ import annotations

from readablestem.pipeline.layout.access import (
    _LOCK,
    CROP_PAD,
    crop,
    crop_line,
    line_across,
    page_ink,
    release,
    render_page,
)
from readablestem.pipeline.layout.blocks import (
    REASON_ABSTRACT,
    REASON_BOLD_BODY,
    REASON_LARGER_FONT,
    REASON_LIST_NUMBER,
    REASON_NUMBERED,
    REASON_NUMBERED_LINE,
    REASON_OPTION_LABELS,
    REASON_RTL_ORDER,
    _line_break,
)
from readablestem.pipeline.layout.context import (
    Layout,
    LayoutError,
)
from readablestem.pipeline.layout.display import (
    _mark_case_rows,
)
from readablestem.pipeline.layout.document import (
    REASON_IMAGE_HEADING,
    REASON_TAGGED,
    _meaningful_title,
    analyze,
    heading_levels,
    page_read_level,
    tagged_level,
)
from readablestem.pipeline.layout.drawings import (
    MIN_IMAGE_PT,
    _page_paths,
)
from readablestem.pipeline.layout.edges import clear_region
from readablestem.pipeline.layout.glyphs import (
    _BOLD_FONT,
    _TEXT_MAP,
    _Char,
)
from readablestem.pipeline.layout.inline_runs import (
    _classify_row,
    _inline_runs,
    _join_signatures,
)
from readablestem.pipeline.layout.joins import (
    REASON_RUN_IN_LABEL,
)
from readablestem.pipeline.layout.page import (
    REASON_HALF_FRACTION,
)
from readablestem.pipeline.layout.rows import (
    CheckPage,
    FormField,
    Glyph,
    Highlight,
    Strike,
    _page_rows,
    check_page,
    line_glyphs,
    page_glyphs,
    page_paint,
    page_rules,
    take_form_fields,
)
from readablestem.pipeline.layout.shared import (
    _Row,
)
from readablestem.pipeline.layout.tables import (
    _cell_maths,
)

__all__ = [
    "CROP_PAD",
    "MIN_IMAGE_PT",
    "REASON_ABSTRACT",
    "REASON_BOLD_BODY",
    "REASON_HALF_FRACTION",
    "REASON_IMAGE_HEADING",
    "REASON_LARGER_FONT",
    "REASON_LIST_NUMBER",
    "REASON_NUMBERED",
    "REASON_NUMBERED_LINE",
    "REASON_OPTION_LABELS",
    "REASON_RTL_ORDER",
    "REASON_RUN_IN_LABEL",
    "REASON_TAGGED",
    "_BOLD_FONT",
    "_LOCK",
    "_TEXT_MAP",
    "CheckPage",
    "FormField",
    "Glyph",
    "Highlight",
    "Layout",
    "LayoutError",
    "Strike",
    "_Char",
    "_Row",
    "_cell_maths",
    "_classify_row",
    "_inline_runs",
    "_join_signatures",
    "_line_break",
    "_mark_case_rows",
    "_meaningful_title",
    "_page_paths",
    "_page_rows",
    "analyze",
    "check_page",
    "clear_region",
    "crop",
    "crop_line",
    "heading_levels",
    "line_across",
    "line_glyphs",
    "page_glyphs",
    "page_ink",
    "page_paint",
    "page_read_level",
    "page_rules",
    "release",
    "render_page",
    "tagged_level",
    "take_form_fields",
]
