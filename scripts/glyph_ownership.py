"""Check that every glyph of a document's text layer is accounted for by layout.

    uv run python scripts/glyph_ownership.py run OUT_DIR [--extra DIR ...] [--jobs N] [--pages N]
    uv run python scripts/glyph_ownership.py report OUT_DIR

A glyph is one inked character of a page (`rows.number_glyphs`; docs/layout.md "Glyph
ownership"). `run` calls `layout.analyze` (no model call) on the PDFs `scripts/layout_identity.py`
covers (the repository's fixtures and development material, never the sealed or held-out parts)
plus those under `--extra` (`--extra-only`: those alone), and writes one JSON file per PDF.

The check takes nothing from layout's own account of itself (`Layout.glyphs`' totals): it opens
each selected page, counts the page's glyphs there, and for each page with a text layer says how
many glyphs are

  held once      in the ranges of exactly one element,
  held twice     in the ranges of two or more elements (listed by the kinds of the elements),
  left out       on the page's record (`DocumentResult.page_glyphs`) for a reason (by reason),
  unknown        in no element and on no record (listed by where they sit: the kind of the
                 element whose box holds the glyph, or none).

A glyph both held and recorded as left out counts as held (and is listed in `both`). It fails
a glyph held twice, a glyph held and left out, a glyph on the record for two reasons
(`two_reasons`), a page with text and no record (`missing_record`), a record whose total is not
the number of glyphs found on the page afresh (`miscount`), and an element whose glyphs are not
the characters it says: for each element, the characters of the glyphs it holds against the
characters of its text (`gaps`: held and not said, said and not held; NFKC, no whitespace, no
format characters).
A glyph held by the wrong element shows there even when every glyph has exactly one holder.
A second count, a plain `get_text("rawdict")` of the page (`plain`), is compared font by font with
the ids' characters; a font whose number differs fails the page (`plain_unexplained`) unless one
of the named reasons holds (`_glyphs_of`: a drawing font, codes no letter names that layout reads
as letters, a picture's place).
The differences that are by design, each read as said (`_said`):

  list marker          a list item holds the glyphs of its marker; `list_marker` says them (a
                       marker that is drawn, not typed, has none: only then are the marker's own
                       symbol characters, or a bullet character, said and not held);
  hollow bullet        a list item's marker that is the letter "o" read as a hollow bullet
                       (`layout.lists._HOLLOW_BULLET`): the item holds the letter, says "◦";
  caption              a figure and a table hold the glyphs of their caption (`caption`); the
                       text leaves them out;
  display equation     an equation holds the glyphs of its label (`equation_label`);
  inline placeholder   a paragraph's text has a marker where an inline equation stands
                       (`INLINE_MARKER`, no glyph); the equation element holds the formula's;
  table formula        a table's text says the text of a cell that is one formula; the cell's
                       equation holds its glyphs (`Cell.equation_id`);
  drawn list marker    a list item's marker that is a drawn bullet (a symbol) has no glyph;
  hyphen               a hyphen at a line's end that a join takes out of the text, or a dash
                       that is a cell by itself, is held and not said;
  script marks         the `^` and `_` the text (and a caption) writes before raised and lowered
                       text, and the brackets a part of more than one character is written in
                       (`x^(n+1)`);
  slide step           " (step 1 of 2)", written after a title by the deck step;
  spelling             decomposed accents, small capitals read as lower case, minus and hyphen.

`report` prints one table row per file, the totals, the gaps by kind and the failing pages.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layout_identity import label, repository_pdfs

LISTED = 40  # unknown glyphs and gaps listed per file, at most
# `--switches` runs the check with every layout switch on (all are off in the code and on in
# production), since the paths behind them drop and hold glyphs too: `switches()`.
INLINE_MARKERS = re.compile("⟦[^⟧]*⟧")  # `core.types.INLINE_MARKER`
SLIDE_STEP = re.compile(r" \(step \d+ of \d+\)$")  # `pipeline.slides` (STEP_REASON)
HYPHENS = "\u2010\u2011\u2012\u2013\u2014\u2212"
HOLLOW_BULLET = "\u25e6"  # `layout.lists._HOLLOW_BULLET`: the letter "o" read as a bullet
BULLETS = frozenset(
    "\u2022\u25e6\u25aa\u25ab\u2023\u2043\u2219\u25cf\u25cb\u25a0\u25a1\u25b8\u25ba"
)


def _spelled(text: str | None) -> str:
    """The characters of `text` as a text layer and an element spell them alike, in order:
    decomposed (a letter and its accent, `=` and the bar through it, are the same either way),
    case folded (small capitals are read as lower case), every hyphen and minus one hyphen, no
    whitespace, no format character (soft hyphen, zero-width space), no inline marker."""
    folded = unicodedata.normalize("NFKD", INLINE_MARKERS.sub("", text or "")).casefold()
    return "".join(
        "-" if c in HYPHENS else c
        for c in folded
        if not c.isspace() and unicodedata.category(c) != "Cf"
    )


def _letters(text: str | None) -> Counter[str]:
    """The characters of `text` as `_spelled` has them, counted."""
    return Counter(_spelled(text))


def _said(element: Any) -> Counter[str]:
    """What an element says, for the comparison with the glyphs it holds: its text, plus the
    fields that print what it holds but that its text leaves out (the module docstring)."""
    text = element.text or ""
    if "slide_step" in element.reasons:  # the deck step writes " (step 1 of 2)" after the title
        text = SLIDE_STEP.sub("", text)
    said = _letters(text)
    # a caption with formulas in it is said with their markers (the formulas' glyphs are theirs)
    caption = getattr(element, "caption_marked", None) or element.caption
    for extra in (element.list_marker, caption, element.equation_label):
        said += _letters(extra)
    if element.table is not None:  # a cell that is one formula: the cell's equation holds it
        for cell in element.table.cells:
            if cell.equation_id is not None:
                said -= _letters(cell.text)
    return said


def _script_marks(text: str) -> str:
    """The `^` and `_` that `text` writes before a raised or lowered part, and the brackets that
    part is written in when it is more than one character (`x^(n+1)`): the marks and brackets
    the reading adds, which no glyph has. A bracket that does not open right after a mark, and
    the bracket's other half, are not among them."""
    marks: list[str] = []
    i = 0
    while i < len(text):
        if text[i] in "^_":
            marks.append(text[i])
            if text[i + 1 : i + 2] == "(":
                depth, j = 0, i + 1
                while j < len(text):
                    depth += (text[j] == "(") - (text[j] == ")")
                    if depth == 0:
                        break
                    j += 1
                if j < len(text):  # a bracket that closes: both are the reading's
                    marks += ["(", ")"]
                    text = text[:j] + " " + text[j + 1 :]  # (the close, not read again)
                    i += 1
        i += 1
    return "".join(marks)


def _by_design(
    kind: str,
    extra: Counter[str],
    absent: Counter[str],
    marker: str | None = None,
    text: str | None = None,
    marker_held: bool = False,
    hollow: bool = False,
) -> tuple[str, str]:
    """The two sides of a comparison without what is by design (the module docstring):
    held and not said ("-" only: a hyphen at a line's end that a join takes out, a dash that is
    a cell by itself); said and not held (a list item's marker that is drawn, not typed: its
    own symbol characters, `marker`, only when no glyph of it is held (`marker_held`: a typed
    marker whose punctuation is lost is a gap), or a bullet character; the `^`, `_` and
    brackets `text` writes for raised and lowered text: no more of each than it writes, and
    none that a glyph has). Held and not said, too: the one letter "o" that is a list item's
    marker read as a hollow bullet (`hollow`: Word's second-level bullet, set in Courier New,
    `layout.lists._HOLLOW_BULLET`), the item says the bullet and holds the letter."""
    if hollow and extra["o"] > 0:
        extra = extra - Counter("o")
    held = "".join(sorted(extra.elements()))
    if set(held) <= {"-"}:
        held = ""
    if kind == "list_item":
        drawn = Counter()
        if not marker_held:
            drawn = Counter(
                c for c in _letters(marker).elements() if unicodedata.category(c)[0] in "SP"
            )
        absent = Counter({c: n for c, n in absent.items() if c not in BULLETS}) - drawn
    absent = absent - _letters(_script_marks(text or ""))
    return held, "".join(sorted(absent.elements()))


def _switches() -> dict[str, Any]:
    """The six layout switches on, as the conversion reads them (`run.layout_switches`)."""
    from readablestem.config import Settings
    from readablestem.pipeline import run

    return run.layout_switches(
        Settings(
            _env_file=None,  # type: ignore[call-arg]
            env="test",
            layout_display_grouping=True,
            layout_inline_joins=True,
            region_tree="on",
            layout_join_panels=True,
            layout_figure_art=True,
            layout_matching_under=True,
        )
    )


def _first_in_reading_order(glyphs: list[tuple[str, tuple[float, ...]]]) -> str:
    """The character of the glyph a reader meets first: the leftmost on the top line of
    `glyphs` (character and box each), wherever the content stream drew them. A list item's
    marker is that glyph. The top line is found from the glyphs that are as tall as a line's
    (a raised glyph, smaller than the rest, with its centre above every line box, is not a
    line): the line of the highest of them is the glyphs whose box its centre falls in."""
    boxed = [(char, box) for char, box in glyphs if len(box) == 4]
    if not boxed:
        return ""
    heights = sorted(box[3] - box[1] for _, box in boxed)
    tall = [g for g in boxed if g[1][3] - g[1][1] >= 0.75 * heights[len(heights) // 2]]
    top = min(tall, key=lambda g: g[1][1] + g[1][3])
    middle = (top[1][1] + top[1][3]) / 2
    line = [g for g in boxed if g[1][1] <= middle <= g[1][3]]
    return min(line, key=lambda g: g[1][0])[0]


def _slack(span: dict[str, Any], index: int, ot1: set[str], strokes: set[int]) -> tuple[int, int]:
    """How far the ids' count for a font can sit above and below a plain count of its characters
    (`_glyphs_of`) because of the character at `index` of `span`, as (up, down): zero for a
    character that is read as it stands. Each case is a place where the plain layer shows what
    layout does with the character (the functions it uses are the ones layout calls):

    A character the font's own table reads as another (`font_codes.table_reading`) is that
    character, and no more than one. A TeX control code that layout reads as a ligature
    (`font_codes.tex_reading`: the font has no table of its own, the code is a ligature's in its
    encoding, a letter is beside it) is one plain character and the letters it stands for in the
    ids: the ids may be higher by the letters beyond the first (ff, fi, fl: 1; ffi, ffl: 2).
    A control code that draws nothing (T1 0x17), and a whitespace control code that layout leaves
    as it is (a newline code), count in the plain count and have no glyph: the ids may be lower
    by one.
    A spacing accent (read as layout reads it, so TeX's accent codes too) whose centre lies over
    the letter after it, when the two make one character (`font_codes.joined_accent`), is joined
    to the letter: the ids lose it. The replacement character U+FFFD beside an l or L printed at
    its origin is TeX's `\\l` or `\\L` stroke, where the file names its glyph `suppress`
    (`strokes`, `glyph_names.stroke_glyphs`) and the l or L is printed at its origin
    (`glyph_names.stroke_partner`): layout reads the pair as one letter, and the ids lose the l.
    Any other accent or U+FFFD is read for itself and gets no allowance, and a private-use code
    (a bracket piece) is read one for one."""
    from readablestem.pipeline import font_codes, glyph_names

    chars = span["chars"]
    char = chars[index]["c"]
    if char == "\ufffd":
        named = id(chars[index]) in strokes
        return (0, 1) if named and glyph_names.stroke_partner(span, index) is not None else (0, 0)

    def read(at: int) -> dict[str, Any]:  # the character as layout reads it, same box
        row = font_codes.table_reading(span["font"], chars[at]["c"])
        if row is not None:
            return dict(chars[at], c=row)
        text = font_codes.tex_reading(span["font"], chars, at, ot1)
        return chars[at] if text is None else dict(chars[at], c=text)

    reading = read(index)["c"]
    if len(reading) > 1:
        return len(reading) - 1, 0
    if not reading or (
        reading == char and char.isspace() and unicodedata.category(char) == "Cc"
    ):  # (the plain count has a control code even where Python calls it whitespace)
        return 0, 1
    if index + 1 < len(chars) and font_codes.joined_accent(read(index), read(index + 1)):
        return 0, 1
    return 0, 0


def _glyphs_of(
    page: Any,
) -> tuple[dict[int, tuple[str, tuple[float, ...]]], int, list[str]]:
    """The glyphs of one page by id (`rows.raw_glyphs`, which defines the ids): the character
    and its box. And what a plain `get_text("rawdict")` finds on it, counted without layout's
    code: the number of inked characters (`plain`, shown) and the fonts whose number of characters
    differs from the ids' without a named reason (`unexplained`, failed). The differences that are
    named, each by font:

      drawing font      its glyphs are strokes (`glyph_strokes.is_drawing_font`), not in the ids;
      unresolved codes  a font whose plain characters include codes that layout reads as other
                        characters or joins (`_slack`): the ids may be above the plain count by
                        a TeX ligature code's letters beyond the first (ff, fi, fl: 1; ffi,
                        ffl: 2, in a font layout reads in TeX's encoding), and below it by one
                        for a spacing accent that lies over the letter after it and composes
                        with it, a U+FFFD at the origin of an l or L (TeX's `\\l` stroke), a
                        control code that draws nothing or a whitespace one layout leaves (a
                        newline code); a difference the other way, any other
                        accent or U+FFFD that differs at all, or a private-use piece that
                        differs at all, fails. Control codes count in the plain count even
                        where Python calls them whitespace;
      object marks      U+FFFC, a picture's place, has no ink and is no glyph.
    """
    import pymupdf

    from readablestem.pipeline import font_codes, glyph_names
    from readablestem.pipeline.glyph_strokes import is_drawing_font
    from readablestem.pipeline.layout.rows import raw_glyphs

    found: dict[int, tuple[str, tuple[float, ...]]] = {}
    ids_fonts: Counter[str] = Counter()
    for block in raw_glyphs(page)[0]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                for ch in span["chars"]:
                    if ch.get("gid", -1) >= 0:
                        found[ch["gid"]] = (ch["c"], tuple(ch["bbox"]))
                        ids_fonts[span["font"]] += 1
    plain = 0
    plain_fonts: Counter[str] = Counter()
    up: Counter[str] = Counter()  # per font, how far above the plain count its codes allow
    down: Counter[str] = Counter()  # and how far below
    blocks = page.get_text(
        "rawdict", flags=pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_MEDIABOX_CLIP
    )["blocks"]
    spans = [
        span
        for block in blocks
        if block.get("type") == 0
        for line in block["lines"]
        for span in line["spans"]
    ]
    ot1 = font_codes.ot1_fonts(spans)
    strokes = glyph_names.stroke_glyphs(page, blocks)
    for span in spans:
        drawn = is_drawing_font(span["font"])
        for index, ch in enumerate(span["chars"]):
            # (a drawing font's characters are in neither count: no allowance for them)
            more, fewer = (0, 0) if drawn else _slack(span, index, ot1, strokes)
            up[span["font"]] += more
            down[span["font"]] += fewer
            # a control code is a character even where Python calls it whitespace
            # (OT1 0x0B-0x0D, Cork 0x1B-0x1F): the ids count the glyph it names
            if ch["c"].isspace() and unicodedata.category(ch["c"]) != "Cc":
                continue
            plain += 1
            if ch["c"] != "\ufffc" and not drawn:
                plain_fonts[span["font"]] += 1
    unexplained = [
        font
        for font in sorted({*ids_fonts, *plain_fonts})
        if not -down[font] <= ids_fonts[font] - plain_fonts[font] <= up[font]
    ]
    return found, plain, unexplained


def check(path: str, pages: list[int] | None = None, switches: bool = False) -> dict[str, Any]:
    """The accounting of one PDF's glyphs, as plain data (`pages`: 0-based, all by default;
    `switches`: with the six layout switches on)."""
    import pymupdf

    from readablestem.pipeline import layout

    data = Path(path).read_bytes()
    if pages is not None:  # the first N pages of a shorter file are all of its pages
        with pymupdf.open(stream=data, filetype="pdf") as probe:
            pages = [n for n in pages if n < probe.page_count]
    try:
        result = layout.analyze(data, pages=pages, **(_switches() if switches else {}))
    except layout.LayoutError as exc:
        return {"error": exc.code}
    doc = pymupdf.open(stream=data, filetype="pdf")
    selected = (
        list(range(doc.page_count))
        if pages is None
        else sorted({n for n in pages if 0 <= n < doc.page_count})
    )
    holders: dict[int, dict[int, list[str]]] = defaultdict(lambda: defaultdict(list))
    kinds: dict[str, str] = {}
    boxes: dict[int, list[tuple[str, tuple[float, float, float, float]]]] = defaultdict(list)
    for element in result.elements:
        kinds[element.id] = str(getattr(element.kind, "value", element.kind))
        if element.display == "inline":
            kinds[element.id] += ":inline"
        boxes[element.page].append((kinds[element.id], tuple(element.bbox)))
        for page, first, stop in element.owned_glyphs:
            for gid in range(first, stop):
                holders[page][gid].append(element.id)
    found: dict[int, dict[int, tuple[str, tuple[float, ...]]]] = {}
    counted: dict[int, int] = {}
    unexplained: dict[int, list[str]] = {}
    for number in selected:
        found[number], counted[number], unexplained[number] = _glyphs_of(doc[number])
    pages_out: dict[str, Any] = {}
    for number in selected:
        ledger = result.glyphs.get(number)
        total = len(found[number])
        if not total and not counted[number] and ledger is None:
            continue  # no text layer and no record: nothing to account for
        lost: dict[int, str] = {}
        two_reasons = 0  # a glyph on the record for two reasons (the one reason rule)
        for reason, ids in (ledger.lost if ledger is not None else {}).items():
            for gid in ids:
                two_reasons += gid in lost
                lost[gid] = reason
        held = holders.get(number, {})
        once = twice = left = both = 0
        pairs: Counter[str] = Counter()
        reasons: Counter[str] = Counter()
        unknown: list[int] = []
        for gid in range(total):
            owners = held.get(gid, [])
            if len(owners) == 1:
                once += 1
            elif len(owners) > 1:
                twice += 1
                pairs["+".join(sorted(kinds[o] for o in owners))] += 1
            elif gid in lost:
                left += 1
                reasons[lost[gid]] += 1
            else:
                unknown.append(gid)
            if owners and gid in lost:
                both += 1
        record: dict[str, Any] = {
            "glyphs": total,
            "once": once,
            "twice": twice,
            "left_out": left,
            "reasons": dict(reasons),
            "pairs": dict(pairs),
            "unknown": len(unknown),
            "both": both,
            "two_reasons": two_reasons,
            "out_of_range": len([g for g in held if g >= total]),
            "missing_record": ledger is None,
            "plain": counted[number],
            "plain_unexplained": unexplained[number],
            "miscount": ledger is not None and ledger.total != total,
        }
        if unknown:
            listed = []
            causes: Counter[str] = Counter()
            for gid in unknown:
                char, box = found[number][gid]
                inside = [
                    k
                    for k, b in boxes.get(number, ())
                    if b[0] - 1 <= (box[0] + box[2]) / 2 <= b[2] + 1
                    and b[1] - 1 <= (box[1] + box[3]) / 2 <= b[3] + 1
                ]
                cause = "inside:" + "/".join(sorted(set(inside))) if inside else "outside"
                causes[cause] += 1
                if len(listed) < LISTED:
                    listed.append([gid, char, [round(v, 1) for v in box], cause])
            record["unknown_by_cause"] = dict(causes)
            record["unknown_listed"] = listed
        pages_out[str(number)] = record
    gaps: list[dict[str, Any]] = []
    for element in result.elements:
        if element.page not in found:
            continue
        glyphs = [
            found.get(page, {}).get(gid, ("", ()))
            for page, first, stop in element.owned_glyphs
            for gid in range(first, stop)
        ]
        held = "".join(char for char, _ in glyphs)
        have = _letters(held)  # as one string: a letter and its accent are one in NFKC
        said = _said(element)
        caption = getattr(element, "caption_marked", None) or element.caption
        written = f"{element.text or ''} {caption or ''}"
        lead = _spelled(element.list_marker)[:1]
        held_not_said, said_not_held = _by_design(
            kinds[element.id],
            have - said,
            said - have,
            element.list_marker,
            written,
            marker_held=bool(lead) and _spelled(_first_in_reading_order(glyphs)).startswith(lead),
            hollow=element.list_marker == HOLLOW_BULLET
            and _spelled(_first_in_reading_order(glyphs)).startswith("o"),
        )
        if held_not_said or said_not_held:
            gaps.append(
                {
                    "element": element.id,
                    "kind": kinds[element.id],
                    "page": element.page,
                    "held_not_said": held_not_said,
                    "said_not_held": said_not_held,
                }
            )
    doc.close()
    return {
        "pages": pages_out,
        "gaps": gaps,
        "kept_pages": sorted(result.kept_pages),
        "page_count": result.page_count,
    }


def run(args: argparse.Namespace) -> int:
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    pdfs = [] if args.extra_only else repository_pdfs()
    for extra in args.extra or []:
        pdfs += sorted(Path(extra).rglob("*.pdf"))
    names = {label(p): p for p in pdfs}
    pages = list(range(args.pages)) if args.pages else None
    print(f"{len(names)} PDFs -> {out}", flush=True)
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        futures = {
            pool.submit(check, str(p), pages, args.switches): name for name, p in names.items()
        }
        for done in as_completed(futures):
            name = futures[done]
            try:
                data = done.result()
            except Exception as exc:  # a crash is a finding, recorded and shown
                data = {"crash": f"{type(exc).__name__}: {exc}"}
            (out / (name.replace("/", "__") + ".json")).write_text(
                json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False)
            )
            print(f"  {name}", flush=True)
    return 0


def report(args: argparse.Namespace) -> int:
    total: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    pairs: Counter[str] = Counter()
    causes: Counter[str] = Counter()
    gap_kinds: Counter[str] = Counter()
    failing: list[str] = []
    rows = []
    for path in sorted(Path(args.out).glob("*.json")):
        data = json.loads(path.read_text())
        if "pages" not in data:
            rows.append((path.stem, None, data.get("error") or data.get("crash")))
            if "crash" in data:  # a refusal (`error`) is an answer; a crash is a finding
                failing.append(f"{path.stem}: {data['crash']}")
            continue
        mine: Counter[str] = Counter()
        for number, page in data["pages"].items():
            for key in ("glyphs", "once", "twice", "left_out", "unknown", "both", "out_of_range"):
                mine[key] += page[key]
            for key in ("missing_record", "miscount"):
                if page[key]:
                    mine[key] += 1
                    failing.append(f"{path.stem} page {number}: {key}")
            if page.get("plain_unexplained"):  # a font's characters differ from the ids, no rule
                fonts = page["plain_unexplained"]
                failing.append(f"{path.stem} page {number}: plain count differs for {fonts}")
                mine["plain_unexplained"] += 1
            for key in ("twice", "both", "two_reasons"):  # one holder, or one reason, per glyph
                if page.get(key):
                    failing.append(f"{path.stem} page {number}: {page[key]} glyphs {key}")
            mine["two_reasons"] += page.get("two_reasons", 0)
            reasons.update(page["reasons"])
            pairs.update(page["pairs"])
            causes.update(page.get("unknown_by_cause", {}))
        for gap in data["gaps"]:
            mine["gaps"] += 1
            gap_kinds[gap["kind"]] += 1
            failing.append(
                f"{path.stem} {gap['element']} {gap['kind']}: holds not says "
                f"{gap['held_not_said'][:30]!r}, says not holds {gap['said_not_held'][:30]!r}"
            )
        total.update(mine)
        rows.append((path.stem, mine, None))
    print(
        f"{'file':60} {'glyphs':>8} {'once':>8} {'twice':>6} {'left':>7} {'unknown':>7} {'gaps':>5}"
    )
    for name, mine, note in rows:
        if mine is None:
            print(f"{name[:60]:60} ({note})")
        else:
            print(
                f"{name[-60:]:60} {mine['glyphs']:>8} {mine['once']:>8} {mine['twice']:>6} "
                f"{mine['left_out']:>7} {mine['unknown']:>7} {mine['gaps']:>5}"
            )
    n = max(1, total["glyphs"])
    print(
        f"\ntotal {total['glyphs']} glyphs: held once {total['once']} "
        f"({100 * total['once'] / n:.2f}%), held twice+ {total['twice']} "
        f"({100 * total['twice'] / n:.2f}%), left out {total['left_out']} "
        f"({100 * total['left_out'] / n:.2f}%), unknown {total['unknown']} "
        f"({100 * total['unknown'] / n:.2f}%); held and left out {total['both']}; "
        f"ids beyond the page's count {total['out_of_range']}"
    )
    print(
        f"pages with text and no record {total['missing_record']}; "
        f"pages whose count is not the record's {total['miscount']}; "
        f"glyphs on the record for two reasons {total['two_reasons']}; "
        f"pages whose plain count differs without a named rule {total['plain_unexplained']}; "
        f"elements whose glyphs are not their characters {total['gaps']}"
    )
    print("left out by reason:", dict(reasons.most_common()))
    print("held twice by elements:", dict(pairs.most_common()))
    print("unknown by cause:", dict(causes.most_common()))
    print("gaps by kind:", dict(gap_kinds.most_common()))
    for line in failing[: args.show]:
        print("  ", line)
    if len(failing) > args.show:
        print(f"   ... and {len(failing) - args.show} more")
    return 1 if failing or total["unknown"] or total["out_of_range"] else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("run")
    one.add_argument("out")
    one.add_argument("--extra", action="append", help="another directory of PDFs")
    one.add_argument("--jobs", type=int, default=2)
    one.add_argument("--extra-only", action="store_true", help="only the --extra directories")
    one.add_argument("--pages", type=int, help="only the first N pages of each PDF")
    one.add_argument("--switches", action="store_true", help="with the six layout switches on")
    one.set_defaults(run=run)
    rep = sub.add_parser("report")
    rep.add_argument("out")
    rep.add_argument("--show", type=int, default=40, help="failing lines printed, at most")
    rep.set_defaults(run=report)
    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
