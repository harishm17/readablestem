"""The stylesheet of the student file (the HTML page a converted document becomes), in one place.

The sheet is a set of named parts and the builds made from them:

- **Screen** (`screen`): what the page carries in its `<style>`. The core is the parts that
  every page has (`CORE_PARTS`, in this order: base, headings, equation, lists, hidden text,
  figure, flag and notice, about, skip link, then the narrow-screen, print and dark blocks). The
  feature parts (`CODE`, `DEFINITIONS`, `IMAGE_PAGE`, `TABLE`, `CONTENTS`, `PAGE_MARKER`,
  `FOOTNOTE`, `ASIDE`, `FIGURE_DESCRIPTION`, `SCRIPT_STACK`, `DELETED`, `colour`, `print_fit`) are
  added only to a document that uses them (`assemble._Renderer.add_style`, once per name) and
  follow the core sorted by that name, so a document without a feature is written exactly as
  before.
- **EPUB** (`epub`): the same text without the page's colors, font family, base size and
  column, and without the dark and print blocks, so the reading system's own theme applies
  (F-456, F-457). The EPUB writer reads the sheet out of the page it is given and cuts it here.
- **Canvas** (`CANVAS_PROPERTIES`, `CANVAS_REWRITES`, `CANVAS_BASELINE_TAGS`, `CANVAS_MATH_RULE`):
  what the Canvas inliner may carry from the sheet into `style` attributes. Canvas has no style
  block, so the inliner parses the same text and writes the rules it can keep.

A rule that is in the sheet is written once, here. The parts keep the order and wording the
sheet had when it was spread over `assemble`, `assemble_tables`, `navigation`,
`figure_details` and `inline_text`, so a rule added to one of them on another branch is
re-applied to the part of the same name.
"""

from __future__ import annotations

import re

from readablestem.pipeline import math_font
from readablestem.pipeline.navigation import CONTENTS_LABEL, WIDE

# ---------------------------------------------------------------------------------------
# Screen: the core, in the order the page has always had.

BASE = """\
:root { color-scheme: light dark; }
body { margin: 0; background: #ffffff; color: #1b1b1b;
  font: 1.125rem/1.6 system-ui, -apple-system, "Segoe UI", Roboto, Arial, sans-serif; }
main { max-width: 42rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; overflow-wrap: break-word; }
p { margin: 0 0 1em; }
img { max-width: 100%; height: auto; }
/* A script inside a script is as large as the script it is in: the browser's "smaller" would
   take another step down on each level, under 14 px. */
sub sub, sub sup, sup sub, sup sup { font-size: inherit; }
"""
# The heading scale (F-445), in em of the 18 px text: a step at every level down to h4, and
# h4 larger than the text. h5 and h6 stay at the text's size, never under it, and are told apart
# from it and from each other by weight and style: h5 is bold, h6 is bold and italic.
HEADINGS = """\
h1, h2, h3, h4, h5, h6 { line-height: 1.25; margin: 1.6em 0 0.5em; }
h1 { font-size: 2em; }
h2 { font-size: 1.5em; }
h3 { font-size: 1.3em; }
h4 { font-size: 1.15em; }
h5 { font-size: 1em; }
h6 { font-size: 1em; font-style: italic; }
"""
# (Chrome draws every cell of a maths table centred: it ignores `columnalign`. The last rules
# line a derivation up at its equals signs, without a table's gap there, and draw its fractions
# at full size, as on the page. A matrix or a piecewise definition inside one keeps its gap.)
EQUATION = """\
.equation { margin: 1em 0; padding: 0.25em 0; text-align: center; position: relative;
  overflow-x: auto; overflow-y: hidden; }
.equation-scroll { display: inline-block; max-width: 100%; vertical-align: middle;
  overflow-x: auto; overflow-y: hidden; }
.equation-labelled { display: flex; flex-wrap: wrap; align-items: center; gap: 0.25em 1em; }
.equation-labelled > math { flex: 1 0 auto; }
.equation-label { flex: none; margin-left: auto; }
math { font-size: 1.1em; font-family: @MATH_FONT@; }
math[display="block"] { margin: 0 auto; }
math[intent] mi { text-transform: none; }
mtd[columnalign="left"] { text-align: left; }
mtd[columnalign="right"] { text-align: right; }
mtable[data-aligned-rows="true"] { math-style: normal; }
mtable[data-aligned-rows="true"] mtd[columnalign="right"] { padding-right: 0; }
mtable[data-aligned-rows="true"] mtd[columnalign="left"] { padding-left: 0; }
mtable[data-aligned-rows="false"] mtd[columnalign="right"] { padding-right: 0.4em; }
mtable[data-aligned-rows="false"] mtd[columnalign="left"] { padding-left: 0.4em; }
""".replace("@MATH_FONT@", math_font.MATH_FONT_STACK)
# A crossed-out unit or a boxed answer. Chrome and Edge do not draw `menclose` (it is not in MathML
# Core), so the line or the box is drawn here; Firefox and Safari draw their own, and the test for
# their prefixed properties keeps this from doubling it. `static/app.css` has the same rules.
ENCLOSED = """\
@supports not ((-moz-appearance: none) or (-webkit-hyphens: none)) {
  menclose { --line: max(1px, 0.06em); --to: calc(50% - var(--line) / 2);
    --from: calc(50% + var(--line) / 2); --no: linear-gradient(transparent, transparent);
    --up: initial; --down: initial; --across: initial;
    padding: 0 0.1em; print-color-adjust: exact;
    background-image: var(--up, var(--no)), var(--down, var(--no)), var(--across, var(--no)); }
  menclose[notation~="updiagonalstrike"] { --up: linear-gradient(to bottom right,
    transparent var(--to), currentColor var(--to), currentColor var(--from),
    transparent var(--from)); }
  menclose[notation~="downdiagonalstrike"] { --down: linear-gradient(to bottom left,
    transparent var(--to), currentColor var(--to), currentColor var(--from),
    transparent var(--from)); }
  menclose[notation~="horizontalstrike"] { --across: linear-gradient(transparent var(--to),
    currentColor var(--to), currentColor var(--from), transparent var(--from)); }
  menclose[notation~="box"] { padding: 0.25em 0.3em; border: max(1px, 0.06em) solid; }
}
"""
LISTS = """\
ul, ol { margin: 0 0 1em; padding-left: 1.75em; }
li > ul, li > ol { margin: 0.25em 0 0; }
.printed-markers { list-style: none; }
.printed-markers > li { text-indent: -1.75em; padding-left: 1.75em; }
.printed-markers > li > * { text-indent: 0; }
.list-marker { display: inline-block; min-width: 1.5em; text-indent: 0; }
"""
HIDDEN = """\
.visually-hidden { position: absolute; width: 1px; height: 1px; overflow: hidden;
  clip-path: inset(50%); white-space: nowrap; }
"""
FIGURE = """\
figure { margin: 1.5em 0; }
figure img { display: block; }
figcaption { margin-top: 0.75em; font-size: 0.9em; }
"""
# A picture kept for what could not be read as text, a notice, and the tool's note beside them.
FLAG = """\
.flagged { border: 3px dashed #8a3c00; border-radius: 4px; padding: 0.75rem; margin: 1.5em 0; }
.notice { border: 3px solid #8a3c00; border-radius: 4px; padding: 0.75rem; }
.flagged figure { margin: 0; }
.flagged > img { display: block; margin: 0 auto; }
.flagged-inline { display: inline-block; max-width: 100%; vertical-align: middle;
  line-height: 1.25; border: 2px dashed #8a3c00; padding: 0.1em 0.2em; }
.flagged-inline img { vertical-align: middle; }
.flag-note { margin: 0.75em 0 0; font-size: 0.9em; }
.flag-label { font-weight: 700; }
.original-text { font-family: ui-monospace, Menlo, Consolas, monospace; }
"""
ABOUT = """\
.about { margin: 2.5rem 0 0; padding: 0.5em 0 0; border-top: 2px solid #1b1b1b; }
.about-title { font-size: 1.5em; font-weight: 700; line-height: 1.25; margin: 1.6em 0 0.5em; }
"""
SKIP_LINK = """\
:focus-visible { outline: 3px solid #0b57d0; outline-offset: 2px; }
.skip-link { display: inline-block; margin: 0.5rem; padding: 0.5em 1em; background: #ffffff;
  color: #0b57d0; }
.skip-link:not(:focus) { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0;
  overflow: hidden; clip-path: inset(50%); white-space: nowrap; }
"""
# The three blocks below cut across the components above (a rule of the kept picture, the
# skip link and the page is in each); they stay whole and in this order.
NARROW = """\
/* A kept picture holds what could not be read as text. When the column is narrow, as it is in
   a zoomed window, it keeps its size and scrolls sideways instead of shrinking with the
   column, so its writing stays as large as the text around it. A figure's picture (not a
   photo's: `figure` with a tab stop) is seen whole first; while the figure has focus, from a
   tap or the Tab key, it is full size and scrolls sideways, with its caption in view. It
   shrinks again a moment after the focus goes, so what was tapped next has not moved. */
@media screen and (max-width: 40em) {
  .flagged { overflow-x: auto; }
  .flagged > img { max-width: none; }
  figure[tabindex] { overflow-x: auto; }
  figure[tabindex] > img { cursor: zoom-in; transition: max-width 0s 1.5s; }
  figure[tabindex]:focus > img { max-width: 500%; cursor: auto; transition-delay: 0s; }
  figure[tabindex] > figcaption { position: sticky; left: 0; }
}
@media screen and (max-width: 27em) {
  figure[tabindex]:has(> img:is([width^="4"], [width^="5"], [width^="6"], [width^="7"],
    [width^="8"], [width^="9"], [width^="1"])) {
    --hint: "Select the picture to enlarge it."; --open-hint: "Scroll sideways to see all of it."; }
  figure[tabindex]::after { content: var(--hint) / ""; display: block; position: sticky; left: 0;
    margin-top: 0.25em; font-size: 0.9em; }
  figure[tabindex]:focus::after { content: var(--open-hint) / ""; }
}
"""
# On paper the browser's own layout says which equation is cut, in whatever maths font it has: the
# note is a flex item of no width after the maths. It stays on the maths' line, unseen (the maths
# takes all the free room), and starts a line of its own, which it then fills, only when the
# maths alone is wider than the box. An estimate (`--pw`) sets the size and nothing else. The
# padding of a box in a line keeps ink that reaches past the maths' own box: a tall accent, and
# the last digit in Firefox, which draws some formulas up to 4 px wider than the room it gives.
PRINT = """\
@media print {
  .flagged { break-inside: avoid; } .skip-link { display: none; }
  /* Nothing is cut on paper without a mark (SW45 rule 6). An equation is made smaller to fit
     the sheet. One still too wide is clipped by its box (letting it out would make the browser
     shrink the whole sheet), and a note that has no room beside it starts a line below. */
  main { container: sheet / inline-size; }
  .pw math { font-size: max(0.77em, min(1.1em, 100cqw / var(--pw))); }
  .equation { display: flex; flex-wrap: wrap; column-gap: 0; }
  .equation-scroll { display: inline-flex; flex-wrap: wrap; padding: 0.25em 0.25em 0.25em 0;
    margin-right: -0.25em; }
  .equation > math, .equation-scroll > math { flex: 99999 0 auto; }
  .equation::after, .equation-scroll::after { flex: 1 0 0; width: 0; min-width: 0;
    overflow: hidden; white-space: nowrap; font-size: 0.9rem; line-height: 1.25;
    font-style: italic; content: "Cut off here. It is complete on the web page."; }
  .equation-label { order: 1; padding-left: 1em; }
}
"""
DARK = """\
@media screen and (prefers-color-scheme: dark) {
  body { background: #121212; color: #ececec; }
  .flagged, .notice, .flagged-inline { border-color: #ffa066; }
  .about { border-top-color: #ececec; }
  :focus-visible { outline-color: #8ab4f8; }
  .skip-link { background: #121212; color: #8ab4f8; }
  img { outline: 1px solid #8c8c8c; outline-offset: -1px; }
}
"""
CORE_PARTS = (
    BASE,
    HEADINGS,
    EQUATION,
    LISTS,
    HIDDEN,
    FIGURE,
    FLAG,
    ABOUT,
    SKIP_LINK,
    NARROW,
    PRINT,
    DARK,
)
CORE = "".join(CORE_PARTS)

# ---------------------------------------------------------------------------------------
# Screen: the parts a document gets only when it uses them.

# A code block (`pre`: `relative` as `TABLE`'s box) and a definition list.
CODE = """\
pre { margin: 0 0 1em; padding: 0.75em 1em; background: #f3f3f3; border: 1px solid #c8c8c8;
  border-radius: 4px; overflow-x: auto; position: relative; }
pre code { font: 0.9rem/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  white-space: pre; }
@media screen and (prefers-color-scheme: dark) {
  pre { background: #1f1f1f; border-color: #767676; }
}
@media print {
  pre, pre code { overflow: visible; white-space: pre-wrap; overflow-wrap: anywhere; }
}
"""
# An algorithm (`assemble.Renderer.algorithm`): its steps as a nested list set like code, so the
# nesting is spoken by a screen reader, with no marker of the list's own (a step's number, when
# the page printed one, is in its words).
ALGORITHM = """\
.algorithm { margin: 0 0 1em; padding: 0.75em 1em; background: #f3f3f3; border: 1px solid #c8c8c8;
  border-radius: 4px; overflow-x: auto; position: relative;
  font: 0.9rem/1.45 ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; }
.algorithm ol { list-style: none; margin: 0; padding: 0 0 0 1.5em; }
.algorithm > ol { padding-left: 0; }
.algorithm li { white-space: pre-wrap; }
@media screen and (prefers-color-scheme: dark) {
  .algorithm { background: #1f1f1f; border-color: #767676; }
}
@media print {
  .algorithm { overflow: visible; overflow-wrap: anywhere; }
}
"""
# Words in a fixed-pitch face inside a paragraph (`<code>` not in a `<pre>`), a little smaller
# than the text so the line keeps its height (the rule of `pre code` above is more specific).
INLINE_CODE = """\
code { font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.9em; }
"""
# Highlighted words (`<mark>`, from a highlight annotation or a coloured band behind the words):
# a pale band in the light page and a deep one in the dark page, each at 4.5:1 or more with the
# text on it, and a line under the words (3:1 against the page) so they show where colours are
# replaced, in forced colors, and on paper that prints no backgrounds.
HIGHLIGHT = """\
mark { background: #fff0a0; color: #1b1b1b; padding: 0 0.1em; border-bottom: 2px solid #7a5c00; }
@media screen and (prefers-color-scheme: dark) {
  mark { background: #5c4a00; color: #f5f5f5; border-bottom-color: #ffd34d; }
}
@media (forced-colors: active) {
  mark { background: Mark; color: MarkText; border-bottom-color: CanvasText; }
}
"""
DEFINITIONS = """\
dl { margin: 0 0 1em; }
dt { margin-top: 0.75em; }
dd { margin: 0.1em 0 0 1.5em; }
"""
# The note that opens a page read from a picture of the original.
IMAGE_PAGE = """\
.image-page-note { border: 3px solid #8a3c00; border-radius: 4px; padding: 0.75rem;
  margin: 1.5em 0; }
.image-page-note p { margin: 0 0 0.5em; }
.image-page-note details { margin: 0; }
.image-page-note summary { cursor: pointer; font-weight: 700; padding: 0.25em 0; }
.image-page-note img { display: block; margin: 0.5em auto 0; }
@media screen and (prefers-color-scheme: dark) {
  .image-page-note { border-color: #ffa066; }
}
"""
# A rebuilt table (and only a document that has one).
# `relative`: a word written for a screen reader only (`.visually-hidden`) scrolls with the table;
# without it, it stays where the cell would be and makes the page as wide as the table.
TABLE = """\
.table-scroll { margin: 1.5em 0; overflow-x: auto; position: relative; }
table { border-collapse: collapse; }
caption { caption-side: top; text-align: left; font-weight: 700; padding: 0 0 0.4em; }
th, td { border: 1px solid #5c5c5c; padding: 0.3em 0.6em; text-align: left;
  vertical-align: top; }
thead th { border-bottom-width: 3px; }
@media screen and (prefers-color-scheme: dark) {
  th, td { border-color: #a6a6a6; }
}
@media print { .table-scroll { overflow: visible; } th, td { overflow-wrap: anywhere; } }
"""
# Added to a document's stylesheet only when it has a contents list / page markers / notes.
# `border-top`, `margin`, `padding`, `font-size`, `color`, `text-align` and `display` are
# properties Canvas keeps, so the Canvas export carries these rules into `style` attributes.
#
# The list is a closed `<details>` under `WIDE`, so on a phone it is one line below the title.
# From `WIDE` up, and on paper, where the browser can draw a closed `<details>`' content
# (`::details-content`), the content is shown and the summary is hidden: with no control there
# is no state to get wrong, and a screen reader meets the landmark named "Contents" and its
# list, not a "collapsed" button above a list that is open. The words "Contents" are then
# written by the sheet in the summary's place. Where it cannot (older browsers) nothing
# changes: the closed line stays, a real control that works from the keyboard, and on paper
# its summary says to open it first (as a figure description's does).
CONTENTS = f"""\
.toc {{ margin: 1rem auto; max-width: 42rem; padding: 0 1rem; }}
.toc-title {{ font-weight: 700; cursor: pointer; padding: 0.25em 0; }}
.toc ul {{ margin: 0; padding-left: 1.25em; }}
.toc li {{ margin: 0.15em 0; }}
@media (min-width: {WIDE}), print {{
  @supports selector(::details-content) {{
    .toc-details::details-content {{ content-visibility: visible; display: block; }}
    .toc-details > summary {{ display: none; }}
    .toc-details::before {{ content: "{CONTENTS_LABEL}"; display: block; font-weight: 700;
      margin: 0 0 0.25em; }}
  }}
}}
@media print {{
  @supports not selector(::details-content) {{
    .toc-details:not([open]) > summary::after {{
      content: " (open this list before printing)"; font-weight: 400; }}
  }}
}}
"""
PAGE_MARKER = """\
.pagebreak { margin: 1.5em 0 0.5em; padding: 0.25em 0 0; border-top: 1px solid #767676;
  font-size: 0.9em; color: #595959; text-align: right; }
.pagebreak hr { margin: 0; padding: 0; border: 0; height: 0; }
@media screen and (prefers-color-scheme: dark) {
  .pagebreak { border-top-color: #8c8c8c; color: #c4c4c4; }
}
"""
# Text set apart from the body (`<aside>`): a bar at its left edge in the text's own color, so it
# shows on any theme and is not told by color alone (it is also a landmark with a label).
ASIDE = """\
aside { margin: 0 0 1em; padding-left: 1em; border-left: 3px solid currentColor; }
"""
FOOTNOTE = """\
[role="doc-footnote"] { font-size: 0.9em; }
.backlink { margin-left: 0.5em; }
"""
# A figure description. No new colours: the summary is the body text, bold, with the browser's
# own marker. A closed description prints open (F-436): where the browser can draw a closed
# `<details>`' content (`::details-content`) it is shown; where it cannot, the summary says to
# open it first.
FIGURE_DESCRIPTION = """\
.figure-description { margin: -0.75em 0 1.5em; }
.figure-description > summary { cursor: pointer; font-weight: 700; }
.figure-description[open] > summary { margin-bottom: 0.5em; }
@media print {
  .figure-description::details-content { content-visibility: visible; display: block; }
  @supports not selector(::details-content) {
    .figure-description:not([open]) > summary::after {
      content: " (open this description before printing)"; font-weight: 400; }
  }
}
"""
# A lowered and a raised run side by side, written one above the other as they are printed
# (the count and the charge of SO4 2-, the mass number and the atomic number of a nuclide); the
# class names are `inline_text.STACK_CLASS` and `STACK_LOW_FIRST`.
SCRIPT_STACK = (
    ".script-stack { display: inline-flex; flex-direction: column; vertical-align: -0.5em;"
    " font-size: 0.8em; line-height: 1.1; text-align: left; }\n"
    ".script-stack.script-stack-low-first { flex-direction: column-reverse; }\n"
    ".script-stack sup, .script-stack sub { font-size: inherit; vertical-align: baseline;"
    " line-height: inherit; }\n"
)
# Struck text (`inline_text.DELETED_CLASS`): the line through is a text decoration, which
# forced colors keep, in the text's own colour, so it shows on a dark page too; it is drawn
# thicker than a browser's default so it is not lost at small sizes.
DELETED = (
    "del { text-decoration-line: line-through; text-decoration-thickness: 0.1em;"
    " text-decoration-skip-ink: none; }\n"
)


# A transcriber's note (`inline_text.NOTE_CLASS`): set apart by its slant and, on its own line, a
# rule at its side, in the text's own colour, so it shows on a dark page and under forced colors.
NOTE = """\
.transcriber-note { font-style: italic; }
p.transcriber-note { margin: 0 0 1em; padding-left: 0.75em; border-left: 3px solid currentColor; }
"""
# The announcement that the medium of the page's content changes (`assemble.MEDIUM_WORDS`).
MEDIUM = """\
p.medium-note { margin: 1em 0 0.5em; font-style: italic; }
"""


def print_fit(bucket: int) -> str:
    """The rule of one width step (`assemble.print_fit`): the width `PRINT` fits the maths to."""
    return f"@media print {{ .pw-{bucket} {{ --pw: {bucket}; }} }}\n"


def screen(added: dict[str, str]) -> str:
    """The sheet of one page: the core, then the parts the document used, by name."""
    return CORE + "".join(css for _, css in sorted(added.items()))


# ---------------------------------------------------------------------------------------
# EPUB: what the book leaves to the reading system (F-456, F-457): the page's colors, its
# font, base size and column. A reader's own theme (dark, sepia, large text), margins and font
# choice apply instead of being fought or doubled. The components keep their shape and their
# borders.
_PAGE_ONLY = frozenset(["body", "html", ":root"])
_COLOR_PROPERTIES = frozenset(["color", "background", "background-color", "color-scheme"])
_COLUMN_PROPERTIES = frozenset(["max-width", "margin", "padding"])
# The pictures, framed (the reading system's theme may be dark, and a picture is never
# inverted): the frame is the text's own color, so it shows on any theme.
EPUB_PICTURE_FRAME = "img { outline: 1px solid currentColor; outline-offset: -1px; }"


def _css_rules(css: str) -> list[tuple[str, str]]:
    """The top-level rules of a stylesheet as (prelude, body): `main { ... }` is ("main", " ..."),
    `@media x { a { ... } }` is ("@media x", " a { ... } "). Comments are dropped."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    rules: list[tuple[str, str]] = []
    depth = start = last = 0
    prelude = ""
    quote = ""
    for at, char in enumerate(css):
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'":
            quote = char
        elif char == "{":
            if depth == 0:
                prelude, start = css[last:at], at + 1
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                rules.append((prelude.strip(), css[start:at]))
                last = at + 1
    return rules


def epub(css: str) -> str:
    """The page's stylesheet as the book carries it: no page colors, font family, base size or
    column (the rules of `body`, `html` and `:root` go; `main` keeps only its word breaking),
    no color or background on a component (the reader's text color is on the reader's
    background, whichever theme), and no `prefers-color-scheme` or print block. What is
    left is the components' shape."""

    def declarations(body: str, drop: frozenset[str]) -> str:
        kept = [
            d.strip()
            for d in re.split(r";(?![^(]*\))", body)
            if d.strip() and d.split(":", 1)[0].strip().lower() not in drop
        ]
        return " ".join(f"{d};" for d in kept)

    def process(rules: list[tuple[str, str]]) -> list[str]:
        out: list[str] = []
        for prelude, body in rules:
            if prelude.startswith("@"):
                if "prefers-color-scheme" in prelude or re.search(r"\bprint\b", prelude):
                    continue
                if prelude.startswith(("@media", "@supports")):
                    inner = " ".join(process(_css_rules(body)))
                    if inner:
                        out.append(f"{prelude} {{ {inner} }}")
                else:
                    out.append(f"{prelude} {{{body}}}")
                continue
            selectors = [s.strip() for s in prelude.split(",")]
            if all(s in _PAGE_ONLY for s in selectors):
                continue
            drop = _COLOR_PROPERTIES | (_COLUMN_PROPERTIES if "main" in selectors else frozenset())
            kept = declarations(body, drop)
            if kept:
                out.append(f"{prelude} {{ {kept} }}")
        return out

    return "\n".join(process(_css_rules(css)))


# ---------------------------------------------------------------------------------------
# Canvas: what the inliner may carry. The CSS properties it writes into `style` attributes are
# those of the sheet that Canvas also keeps. Every one is in the sanitizer's `css_properties`
# (tests check this set against the encoded allowlist); a property of the sheet that is not
# here is dropped and recorded in `Notes.dropped_css`.
CANVAS_PROPERTIES = frozenset(
    [
        "align-items",
        "background",
        "border",
        "border-bottom-width",
        "border-collapse",
        "border-radius",
        "border-top",
        "clip",
        "color",
        "cursor",
        "display",
        "flex",
        "flex-wrap",
        "font",
        "font-family",
        "font-size",
        "gap",
        "height",
        "line-height",
        "list-style",
        "margin",
        "margin-bottom",
        "margin-left",
        "margin-top",
        "max-width",
        "min-width",
        "overflow",
        "overflow-x",
        "overflow-y",
        "padding",
        "padding-bottom",
        "padding-left",
        "padding-right",
        "position",
        "text-align",
        "text-indent",
        "vertical-align",
        "white-space",
        "width",
    ]
)
# A property Canvas drops, written as one it keeps (same look, other spelling).
CANVAS_REWRITES = {("clip-path", "inset(50%)"): ("clip", "rect(0,0,0,0)")}
# Rules on these bare elements are the page's typography; Canvas has its own for a Page,
# so they are left to it in the paste version (the standalone page has none and keeps them).
CANVAS_BASELINE_TAGS = frozenset(
    ["body", "main", "p", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li"]
)
# The fonts a `<math>` element asks for (T3-8): the stack of the screen sheet. Canvas keeps
# `font-family` in a `style` attribute but has no `@font-face` or style block, so the stack can
# only name fonts the reader's computer has.
CANVAS_MATH_RULE = f"\nmath {{ font-family: {math_font.MATH_FONT_STACK}; }}\n"
