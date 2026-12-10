"""The page numbers readers know the pages by, for the page markers of the output file.

A student told "see page 12" needs to find the end of page 12 of the PDF, and the number
printed on the page is often not the PDF's position (a cover and a contents page come
first). The output marks each source page boundary with a label (`assemble`, docs/output.md
"Page markers"); this module finds the label of each page. In order of preference:

1. the label the PDF itself gives the page (`/PageLabels`: "iv", "12", "A-3"), read with
   PyMuPDF's `Page.get_label`;
2. the number printed in the top or bottom margin ("7", "Page 7", "- 7 -", "7 of 30", a roman
   numeral), when the pages that show one agree on the same offset from the PDF's own
   position (so a figure number in the margin of one page is not taken for a page number);
   an arabic offset is carried over to the pages in between that print nothing;
3. the page number the page reader saw printed or written on the page (`reader_text`: the page
   report's `page_label`, "2", "p4", "iv"), for a page with neither of the above, which is the
   case of a scan or a handwritten page. It is read like a margin number (the same checks, and
   one offset where several pages give one, counted across both sources, so a stray figure
   number is not taken); a page whose margin number and reader's number disagree has neither;
   a number that agrees with no other and is the only one of its kind in the document is taken
   as it is; a two-up page that shows two numbers is labelled "first-last" when its first
   number agrees with that offset in the same way;
4. otherwise no label: the output then says the page's position in the PDF.

Nothing here is document text that is stored beyond a short label (at most `MAX_LABEL`
characters, letters, digits and a few joiners). A page that cannot be read has no label and
nothing fails: this is a convenience, never a reason to lose a conversion.
"""

from __future__ import annotations

import contextlib
import re
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence

import pymupdf

from readablestem.pipeline import glyph_boxes, page_type

MAX_LABEL = 16
# A label from the PDF: letters, digits, and the few joiners real labels use ("A-3", "2.1").
_LABEL = re.compile(rf"[A-Za-z0-9][A-Za-z0-9.\-]{{0,{MAX_LABEL - 1}}}")
# The margin bands where a page number is printed, as a share of the page's height (the
# running-header rule of `layout` uses the same 7 %).
BAND = 0.07
# A line that is nothing but a page number: "7", "Page 7", "p. 7", "- 7 -", "7 of 30",
# "7 / 30" (a slide footer), "iv".
_NUMBER_LINE = re.compile(
    r"""^\W*(?:page\s+|p\.\s*)?
        (?P<n>\d{1,4}|[ivxlc]{1,7}|[IVXLC]{1,7})
        \W*(?:(?:of|/)\s*\d{1,4})?\W*$""",
    re.IGNORECASE | re.VERBOSE,
)
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}
# At least this many pages must show a number at the same offset for it to count.
MIN_AGREEING_PAGES = 2


def _roman(text: str) -> int | None:
    lower = text.lower()
    if not lower or any(c not in _ROMAN for c in lower):
        return None
    values = [_ROMAN[c] for c in lower]
    total = sum(
        -v if i + 1 < len(values) and values[i + 1] > v else v for i, v in enumerate(values)
    )
    return total if total > 0 else None


def _to_roman(number: int, upper: bool) -> str:
    out = ""
    for value, letters in (
        (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"), (9, "ix"),
        (5, "v"), (4, "iv"), (1, "i"),
    ):  # fmt: skip
        while number >= value:
            out, number = out + letters, number - value
    return out.upper() if upper else out


_UTF16_HEX = re.compile(r"<FEFF((?:[0-9A-Fa-f]{4})*)>")


def pdf_label(page: pymupdf.Page) -> str | None:
    """The label the PDF gives `page`, cleaned (`clean_label`). PyMuPDF returns a label the
    PDF writes as UTF-16 (xdvipdfmx, hyperref: every Beamer deck made with Tectonic) as the
    string "<FEFF0031>", which is not a label; it is decoded here."""
    text = page.get_label()
    if match := _UTF16_HEX.fullmatch((text or "").strip()):
        try:
            text = bytes.fromhex(match[1]).decode("utf-16-be")
        except ValueError:
            return None
    return clean_label(text)


def clean_label(text: str | None) -> str | None:
    """The label if it is short and made of letters, digits and "." or "-"; else None."""
    label = (text or "").strip()
    return label if _LABEL.fullmatch(label) else None


def _margin_number(page: pymupdf.Page) -> tuple[str, int] | None:
    """("arabic" | "roman", value) of the number printed alone in the top or bottom margin."""
    height = page.rect.height
    found: list[tuple[str, int]] = []
    flags = pymupdf.TEXTFLAGS_BLOCKS | page_type.actualtext_flag(page)
    # the margin is chosen by where a block is, so its box is the fitted one (`glyph_boxes`)
    for block in glyph_boxes.dict_blocks(page, flags=flags):
        if block.get("type", 0) != 0:
            continue
        _x0, y0, _x1, y1 = block["bbox"]
        if not (y1 <= BAND * height or y0 >= (1 - BAND) * height):
            continue
        for line in block.get("lines", ()):
            match = _NUMBER_LINE.match("".join(span["text"] for span in line["spans"]).strip())
            if match is None:
                continue
            digits = match["n"]
            if digits.isdigit():
                found.append(("arabic", int(digits)))
            elif (value := _roman(digits)) is not None:
                found.append(("roman", value))
    return found[-1] if len(found) == 1 else None  # two numbers: not clearly a page number


# What the page reader wrote for the page number: "p4", "Page 7", "p. 7" are the number.
_READER_PREFIX = re.compile(r"^\W*(?:pages?|pp?|pg)\.?\s*(?=\w)", re.IGNORECASE)
# Two numbers on one two-up page: "2-3", "2, 3", "2 and 3", "2 & 3".
_TWO_UP = re.compile(r"^\W*(\d{1,4})\s*(?:[-\u2013\u2014,&/]|and)\s*(\d{1,4})\W*$", re.IGNORECASE)


def reader_text(
    page_label: str | None, logical_pages: Sequence[Mapping[str, str]] = ()
) -> str | None:
    """What the page report says the page's number is, as one text for `read`: its
    `page_label`, or for a two-up page whose logical pages each give one, the first and the
    last joined "first-last". None when the report gives none."""
    shown = list(
        dict.fromkeys(
            str(entry[key]).strip()
            for entry in logical_pages
            for key in ("page_label", "label")
            if entry.get(key) and str(entry[key]).strip()
        )
    )
    if len(shown) >= 2:
        return f"{shown[0]}-{shown[-1]}"
    return (page_label or "").strip() or None


def _reader_number(text: str) -> tuple[str, int] | str | None:
    """The reader's text as ("arabic" | "roman", value), as "first-last" for two numbers on
    one page, or None when it is not a page number (the number line, `MAX_LABEL`)."""
    cleaned = _READER_PREFIX.sub("", text.strip(), count=1)
    if len(cleaned) > MAX_LABEL:
        return None
    if two := _TWO_UP.match(cleaned):
        first, last = int(two[1]), int(two[2])
        return f"{first}-{last}" if 0 < first < last else None
    match = _NUMBER_LINE.match(cleaned)
    if match is None:
        return None
    digits = match["n"]
    if digits.isdigit():
        return ("arabic", int(digits))
    value = _roman(digits)
    return ("roman", value) if value is not None else None


def _detected(numbers: dict[int, tuple[str, int]]) -> dict[int, str]:
    """Labels for the pages whose margin number agrees with the offset most pages share,
    per numeral kind; an arabic offset also labels the pages between them."""
    labels: dict[int, str] = {}
    for kind in ("arabic", "roman"):
        offsets = Counter(v - page for page, (k, v) in numbers.items() if k == kind)
        if not offsets:
            continue
        offset, count = offsets.most_common(1)[0]
        if count < MIN_AGREEING_PAGES:
            continue
        agreeing = sorted(p for p, (k, v) in numbers.items() if k == kind and v - p == offset)
        for page in agreeing:
            value = numbers[page][1]
            labels[page] = str(value) if kind == "arabic" else _to_roman(value, False)
        if kind == "arabic":  # the pages between the first and last that print one
            for page in range(agreeing[0], agreeing[-1] + 1):
                if page not in numbers and page + offset > 0:
                    labels.setdefault(page, str(page + offset))
    return labels


def read(
    pdf_bytes: bytes,
    pages: Iterable[int],
    unloaded: Iterable[int] = (),
    reader: Mapping[int, str] | None = None,
) -> dict[int, str]:
    """Label of each of the 0-based `pages` that has one (PDF label, else printed number, else
    the number the page reader saw: `reader`, a page to its `reader_text`). Never raises: an
    unreadable PDF or page has no label. A page in `unloaded` (one the probe could not draw) is
    never opened: it has no label of its own, and it has the number its neighbours' numbers
    give it when it lies between pages that print one. A page the PDF labels is not asked of
    the reader, and a number printed in the margin outranks the reader's for the same page."""
    wanted = sorted(set(pages))
    skipped = set(unloaded)
    labels: dict[int, str] = {}
    numbers: dict[int, tuple[str, int]] = {}
    try:
        doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception:
        doc = None
    try:
        for index in wanted:
            if doc is None or not 0 <= index < doc.page_count or index in skipped:
                continue
            with contextlib.suppress(Exception):
                page = doc[index]
                page_type.turn_page(page)
                if label := pdf_label(page):
                    labels[index] = label
                elif (number := _margin_number(page)) is not None:
                    numbers[index] = number
    finally:
        if doc is not None:
            doc.close()
    heard, spans = _heard(reader or {}, set(wanted) - set(labels))
    heard, numbers, spans = _agreed(heard, numbers, spans)
    # A two-up page is a candidate at its first number: it is labelled "first-last" only when
    # that agrees with the offset the other pages share (or is the only number of its kind).
    candidates: dict[int, tuple[str, int]] = {
        **heard,
        **numbers,
        **{page: ("arabic", _first(label)) for page, label in spans.items()},
    }
    detected = _detected(candidates)
    alone = _alone({**heard, **{p: candidates[p] for p in spans}}, numbers, detected)
    for index, label in {**alone, **detected}.items():
        labels.setdefault(index, spans.get(index, label))
    return {page: label for page, label in labels.items() if page in set(wanted)}


def _first(span: str) -> int:
    """The first number of a "first-last" label."""
    return int(span.split("-")[0])


def _agreed(
    heard: Mapping[int, tuple[str, int]],
    margin: Mapping[int, tuple[str, int]],
    spans: Mapping[int, str],
) -> tuple[dict[int, tuple[str, int]], dict[int, tuple[str, int]], dict[int, str]]:
    """The reader's and the margin's numbers with every page they disagree on taken out of
    both: a page whose margin says one thing and whose reading says another has no number from
    either (one of them is a figure number or a misreading, and nothing says which). A page
    both give the same number counts once."""
    heard, margin, spans = dict(heard), dict(margin), dict(spans)
    for page in set(margin) & (set(heard) | set(spans)):
        theirs = heard.get(page) or ("arabic", _first(spans[page]))
        if margin[page] != theirs:
            margin.pop(page)
            heard.pop(page, None)
            spans.pop(page, None)
    return heard, margin, spans


def _heard(
    reader: Mapping[int, str], open_pages: set[int]
) -> tuple[dict[int, tuple[str, int]], dict[int, str]]:
    """The reader's texts for the pages that have no label of their own: the numbers (the
    candidates `_margin_number` makes) and the two-up labels, which are not numbers to
    compare."""
    numbers: dict[int, tuple[str, int]] = {}
    spans: dict[int, str] = {}
    for index, text in reader.items():
        if index not in open_pages:
            continue
        found = _reader_number(text)
        if isinstance(found, tuple):
            numbers[index] = found
        elif isinstance(found, str) and (label := clean_label(found)):
            spans[index] = label
    return numbers, spans


def _alone(
    heard: Mapping[int, tuple[str, int]],
    margin: Mapping[int, tuple[str, int]],
    detected: Mapping[int, str],
) -> dict[int, str]:
    """The reader's numbers no offset took, where one is the only number of its kind in the
    document: nothing contradicts it and nothing confirms it (a scan of one page). Two that
    disagree, or one against an offset the other pages share, are left out: one of them is a
    figure number or a misreading."""
    out: dict[int, str] = {}
    everything = {**heard, **margin}
    for index, (kind, value) in heard.items():
        if index in detected or index in margin:
            continue
        if sum(1 for k, _ in everything.values() if k == kind) != 1:
            continue
        label = clean_label(str(value) if kind == "arabic" else _to_roman(value, False))
        if label:
            out[index] = label
    return out
