"""Report-only checks of the page reader's maths against the page's glyphs (S1e; plan 2.4 (c)),
and the entry point that runs all the page checks on one page.

`page_align` ties the answer's words and the tokens of its maths spans to glyphs (a token is
*firm* when it is the one candidate, or clearly the nearest). Here, on firm tokens only:

- `script-mismatch`: the MathML says a token is a subscript or superscript (or body) and the
  page sets it at another level;
- `fraction-mismatch`: the MathML has a fraction and the page has no bar between the numerator
  and the denominator (or has them the other way up), or the page has a bar with glyphs above
  and below it where the MathML has none;
- `style-mismatch`: the letter style the LaTeX gives (italic, bold, upright, calligraphic,
  blackboard, fraktur, sans, typewriter) is not the style of the glyph's font; fonts whose
  class cannot be told (the symbol fonts of txfonts, CMEX, an unknown family) are not judged;
- `overline-mismatch`: a rule or a macron glyph over firm glyphs where the MathML has no
  overline, or an overline in the MathML with no rule or macron over its glyphs.

Spans with accents, tables or roots skip the structure parts (scripts and fractions). Nothing
here matches maths character by character, and nothing here changes what a student sees:
the result is a content-free `PageChecks` record (`Checked.record`) and, in memory, the flags
with their words and characters for a measurement script.
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from statistics import median

from readablestem.core.types import PageCheckFlag, PageChecks
from readablestem.pipeline import layout
from readablestem.pipeline.layout.ownership import PageLedger
from readablestem.pipeline.layout.rows import CheckPage
from readablestem.pipeline.page_align import (
    BIGOPS,
    BRACKETS,
    MACRON,
    Alignment,
    Block,
    Flag,
    Glyph,
    Reading,
    Span,
    Tok,
    align_page,
    unknown,
)

log = logging.getLogger(__name__)

# ------------------------------------------------------------------------------ letter style

_LETTERLIKE_SYMBOLS = frozenset("ℓ℘ℜℑℵℶℷℸ")  # symbols that only look like styled letters
_UNI = (
    ("MONOSPACE", "typewriter"),
    ("SANS-SERIF", "sans"),
    ("DOUBLE-STRUCK", "blackboard"),
    ("FRAKTUR", "fraktur"),
    ("BLACK-LETTER", "fraktur"),
    ("SCRIPT", "calligraphic"),
    ("BOLD", "bold"),
    ("ITALIC", "italic"),
)
_MV = {
    "normal": "upright",
    "italic": "italic",
    "bold": "bold",
    "bold-italic": "bold",
    "script": "calligraphic",
    "bold-script": "calligraphic",
    "double-struck": "blackboard",
    "fraktur": "fraktur",
    "bold-fraktur": "fraktur",
    "sans-serif": "sans",
    "bold-sans-serif": "sans",
    "sans-serif-italic": "sans",
    "monospace": "typewriter",
}
# The class of a glyph from its font's name (subset prefix and spaces removed, lower case); the
# first match wins; None says the class cannot be told.
_FONTS: tuple[tuple[str, str | None], ...] = (
    (r"^(cmmib|libertinemathbmi|\w*mib\d*$)", "bold"),
    (r"^(cmmi|rtxmi|txmia|newtxmi|libertinemathmi|pxmi|mtmi|zxmi|lmmath.*ital)", "italic"),
    (r"^(cmbsy|cmsy|eusm|eusb|rsfs|mathcal)", "calligraphic"),
    (r"^(msbm|dsrom|bbm|bbold|msbmx)", "blackboard"),
    (r"^(eufm|eufb)", "fraktur"),
    (
        r"^(txsy|rtxsy|pxsy|txsys|txsya|rtxsys|lasy|msam|stmary|wasy|cmex|txex|rtxex|cmcsc|euex|txexs)",
        None,
    ),
    (r"^(cmssbx|cmss|sfss|lmsans)", "sans"),
    (r"^(cmtt|sftt|lmmono|inconsol|nimbusmon|courier)", "typewriter"),
    (r"^(cmbxti|cmbx|cmb\d|sfbx|lmroman\d+-bold)", "bold"),
    (r"^(cmti|cmsl|sfti|sfsl|lmroman\d+-(italic|oblique))", "italic"),
)
_KNOWN_TEXT = re.compile(
    r"^(cmr|sfrm|lmroman|nimbusrom|times|linlibertine|libertine|txr|rtxr|pxr|stix|texgyre|"
    r"dejavuserif|cmu|palatino|minion|computermodern)"
)


def uni_class(ch: str) -> str | None:
    """The style of a mathematical alphanumeric or letterlike character, else None."""
    if ch in _LETTERLIKE_SYMBOLS or not (
        0x1D400 <= ord(ch) <= 0x1D7FF or 0x2100 <= ord(ch) <= 0x214F
    ):
        return None
    name = unicodedata.name(ch, "")
    return next((c for key, c in _UNI if key in name), None)


def latex_class(t: Tok) -> str | None:
    """The style class the LaTeX gives a token of a letter ("iu": an upper-case Greek letter,
    upright or italic)."""
    c = uni_class(t.ch)
    if c:
        return c
    if t.mv in _MV:
        return _MV[t.mv]
    if t.tag == "mtext":
        return "upright"
    if t.tag == "mi":
        if t.nchars > 1:
            return "upright"
        return "iu" if "GREEK CAPITAL" in unicodedata.name(t.ch, "") else "italic"
    return None


def _family_class(g: Glyph) -> str | None:
    f = g.font.split("+")[-1].lower().replace(" ", "")
    for rx, cl in _FONTS:
        if re.match(rx, f):
            return cl
    if g.mono or re.search(r"(mono|courier|typewriter|consol|inconsol)", f):
        return "typewriter"
    if g.bold or re.search(r"(bold|medi|black|heavy|bx\d|-bd|tbi?$)", f):
        return "bold"
    if g.ital or re.search(r"(ital|obli|slant|ti\d*$|sl\d+$)", f):
        return "italic"
    if re.search(r"(sans|helvetica|arial|verdana|calibri)", f) and "serif" not in f:
        return "sans"
    return "upright" if _KNOWN_TEXT.match(f) else None


def glyph_class(g: Glyph) -> str | None:
    """The style of a glyph from its character and font, None when it cannot be told."""
    c = uni_class(g.ch)
    if c:
        return c
    out = _family_class(g)
    # the symbols of those fonts (\hslash) are not styled letters
    if out in ("calligraphic", "blackboard", "fraktur") and not (g.ch.isascii() and g.ch.isalpha()):
        return None
    return out


def compatible(latex: str, glyph: str) -> bool:
    if latex == glyph:
        return True
    if latex == "iu":
        return glyph in ("italic", "upright", "sans")
    return latex == "upright" and glyph == "sans"  # a sans-serif body font sets \mathrm in sans


# ------------------------------------------------------------------------------ the checks


class _Maths:
    """The maths checks of one aligned page."""

    def __init__(self, al: Alignment) -> None:
        self.al = al
        self.U = al.U
        self.pg = al.pg

    def run(self) -> None:
        for b in self.al.blocks:
            for sp in b.spans:
                if sp.ok:
                    self.structure(b, sp)
                    self.style(b, sp)
                    self.overline(b, sp)

    def box(self, t: Tok) -> tuple[float, float, float, float]:
        assert t.u is not None
        return self.U[t.u].g.box

    # ------------------------------------------------------------------- scripts, fractions
    def structure(self, b: Block, sp: Span) -> None:
        U, al = self.U, self.al
        ts = [t for t in sp.toks if t.u is not None and t.firm]
        body = [t for t in ts if not t.roles]
        if not body or sp.skip:
            return
        by = median(U[t.u].g.base for t in body if t.u is not None)
        sz = median(U[t.u].g.size for t in body if t.u is not None)
        for t in ts:
            assert t.u is not None
            g = U[t.u].g
            if t.roles and t.roles[-1][0] in ("sub", "sup") and t.k not in "′″‴'":
                base = sp.toks[t.roles[-1][1]]
                if (
                    base.u is not None
                    and base.firm
                    and base.k not in BRACKETS
                    and base.k not in BIGOPS
                ):
                    ref, rs = U[base.u].g.base, U[base.u].g.size
                else:
                    ref, rs = by, sz
                dy = (g.base - ref) / rs
                lvl = "sup" if dy < -0.12 else "sub" if dy > 0.07 else "level"
                if lvl != t.roles[-1][0]:
                    al.flag(
                        "script-mismatch",
                        "scripts",
                        b,
                        sp,
                        [t.u],
                        f"MathML {t.roles[-1][0]}, page {lvl}: {t.k!r}",
                    )
            elif (
                not t.roles
                and g.size <= 0.9 * sz
                and abs(g.base - by) > 0.1 * sz
                and t.k not in BRACKETS
            ):
                al.flag(
                    "script-mismatch",
                    "scripts",
                    b,
                    sp,
                    [t.u],
                    f"MathML body, page raised/lowered: {t.k!r}",
                )
        for fid in {r[1] for t in ts for r in t.roles if r[0] == "num"}:
            num = [t for t in ts if ("num", fid) in t.roles]
            den = [t for t in ts if ("den", fid) in t.roles]
            if not num or not den:
                continue
            allb = [self.box(t) for t in num + den]
            x0 = min((a[0] + a[2]) / 2 for a in allb)
            x1 = max((a[0] + a[2]) / 2 for a in allb)
            ny = max((self.box(t)[1] + self.box(t)[3]) / 2 for t in num)
            dy_ = min((self.box(t)[1] + self.box(t)[3]) / 2 for t in den)
            if not any(
                r0 - 1.5 <= x0 and r1 + 1.5 >= x1 and ny < y < dy_ for r0, r1, y in self.pg.rules
            ):
                top = min((self.box(t)[1] + self.box(t)[3]) / 2 for t in num)
                low = max((self.box(t)[1] + self.box(t)[3]) / 2 for t in den)
                swapped = any(
                    r0 - 1.5 <= x0 and r1 + 1.5 >= x1 and top > y > low
                    for r0, r1, y in self.pg.rules
                )
                al.flag(
                    "fraction-mismatch",
                    "fractions",
                    b,
                    sp,
                    [t.u for t in num + den if t.u is not None],
                    "numerator/denominator swapped" if swapped else "no bar between them",
                )
        if not any(
            r[0] in ("num", "den") for t in sp.toks for r in t.roles
        ):  # a bar the MathML lacks
            for r0, r1, y in self.pg.rules:
                above = [
                    t
                    for t in ts
                    if self.box(t)[3] <= y + 1
                    and y - self.box(t)[3] < sz
                    and r0 - 1 <= _cx(self.box(t)) <= r1 + 1
                ]
                below = [
                    t
                    for t in ts
                    if self.box(t)[1] >= y - 1
                    and self.box(t)[1] - y < sz
                    and r0 - 1 <= _cx(self.box(t)) <= r1 + 1
                ]
                if above and below:
                    al.flag(
                        "fraction-mismatch",
                        "fractions",
                        b,
                        sp,
                        [t.u for t in above + below if t.u is not None],
                        "bar on page, no fraction in MathML",
                    )
                    break

    # -------------------------------------------------------------------------- letter style
    def style(self, b: Block, sp: Span) -> None:
        for t in sp.toks:
            if t.u is None or not t.firm or not t.k.isalpha():
                continue
            want = latex_class(t)
            if not want:
                continue
            g = self.U[t.u].g
            got = glyph_class(g)
            if got and not compatible(want, got):
                self.al.flag(
                    "style-mismatch",
                    "style",
                    b,
                    sp,
                    [t.u],
                    f"{t.k!r}: answer {want}, page {got} ({g.font.split('+')[-1]})",
                )

    # ---------------------------------------------------------------------------- overlines
    def overline(self, b: Block, sp: Span) -> None:
        U, pg, al = self.U, self.pg, self.al
        ts = [t for t in sp.toks if t.u is not None and t.firm and t.k.isalnum()]
        if not ts:
            return

        def inroot(t: Tok) -> bool:
            return any(a <= t.idx < c for a, c in sp.roots)

        def inover(t: Tok) -> bool:
            return any(a <= t.idx < c for a, c in sp.overs)

        # candidates: drawn rules, then macron glyphs
        cands: list[tuple[float, float, float, int | None]] = [
            (r0, r1, y, None) for r0, r1, y in pg.rules + pg.image_rules
        ]
        cands += [
            (u.g.box[0] - 0.3 * u.g.size, u.g.box[2] + 0.3 * u.g.size, u.g.base, i)
            for i, u in enumerate(U)
            if u.g.ch in MACRON
        ]
        mine = {t.u for t in sp.toks if t.u is not None}
        covered: set[int] = set()
        for r0, r1, y, mu in cands:
            if mu is not None:  # an accent sits at its letter's baseline, or raised over a capital
                cov = [
                    t
                    for t in ts
                    if t.u is not None
                    and r0 <= _cx(U[t.u].g.box) <= r1
                    and -0.3 * U[t.u].g.size < U[t.u].g.base - y < 0.9 * U[t.u].g.size
                ]
            else:
                cov = [
                    t
                    for t in ts
                    if t.u is not None
                    and r0 - 1 <= _cx(U[t.u].g.box) <= r1 + 1
                    and 0.35 * U[t.u].g.size < U[t.u].g.base - y < 1.5 * U[t.u].g.size
                ]
            if not cov:
                continue
            if mu is None:
                spread = max(U[t.u].g.box[2] for t in cov if t.u is not None) - min(
                    U[t.u].g.box[0] for t in cov if t.u is not None
                )
                if (
                    r1 - r0 > spread + 5
                ):  # longer than what it covers: a table rule or a fraction bar
                    continue
                sz = median(U[t.u].g.size for t in cov if t.u is not None)
                if any(r[0] == "den" for t in cov for r in t.roles) or all(inroot(t) for t in cov):
                    continue  # a fraction's bar, a root's top
                if any(
                    u.k.isalnum()
                    and u.g.ch not in MACRON
                    and r0 - 1 <= _cx(u.g.box) <= r1 + 1
                    and y - 1.5 * sz < u.g.base < y + 0.5
                    for i, u in enumerate(U)
                    if pg.claimed[i] is None or i in mine
                ):
                    continue  # unplaced or this span's glyphs above it: a fraction bar
                if any(
                    (u.k == "√" or unknown(u.k))
                    and abs(u.g.box[2] - r0) < 4
                    and u.g.box[1] - 2 <= y <= u.g.box[3]
                    for u in U
                ):
                    continue  # a radical's top rule
            covered.update(t.idx for t in cov)
            if not any(inover(t) for t in cov):
                what = "accent bar" if mu is not None else "overline"
                al.flag(
                    "overline-mismatch",
                    "overline",
                    b,
                    sp,
                    [t.u for t in cov if t.u is not None],
                    f"page has an {what} over {''.join(t.k for t in cov)!r}, the answer has none",
                )
        for a, c in sp.overs:  # the answer has \overline: the page must have a bar over it
            cov = [t for t in ts if a <= t.idx < c]
            if cov and not any(t.idx in covered for t in cov):
                al.flag(
                    "overline-mismatch",
                    "overline",
                    b,
                    sp,
                    [t.u for t in cov if t.u is not None],
                    f"answer has an overline over {''.join(t.k for t in cov)!r}, the page has none",
                )


def _cx(box: tuple[float, float, float, float]) -> float:
    return (box[0] + box[2]) / 2


# ------------------------------------------------------------------------------ entry point


@dataclass
class Checked:
    """One page's checks: the alignment (with every flag, words and characters included, in memory
    for a measurement script) and the counts of what it could judge."""

    page: int
    alignment: Alignment

    @property
    def flags(self) -> list[Flag]:
        return self.alignment.flags

    def record(self) -> PageChecks:
        """The content-free record kept on the run result."""
        al = self.alignment
        toks = [t for b in al.blocks for sp in b.spans if sp.ok for t in sp.toks]
        out = PageChecks(
            page=self.page,
            lines=len(al.pg.lines),
            lines_accounted=al.accounted,
            firm_tokens=sum(t.firm for t in toks),
            cannot_tell=sum(not t.firm for t in toks),
            no_text_layer=al.no_text_layer,
        )
        for f in al.flags:
            out.flags.append(
                PageCheckFlag(
                    kind=f.kind,
                    part=f.part,
                    line=None if f.line is None else f"L{f.line}",
                    span=f.span.id if f.span else None,
                    element=f.block.id if f.block else None,
                    host=f.block.host if f.block else None,
                )
            )
        return out


def check_page(
    page_index: int,
    page: CheckPage,
    readings: Sequence[Reading],
    lost: Mapping[str, Collection[int]] | None = None,
) -> Checked:
    """Run every report-only check on one anchored page the page reader read: align the answer
    (`readings`: one per picture of the page, two for halves) with the page's glyphs, then check
    the maths structure of the firm tokens. `lost`: the page's ledger (`PageLedger.lost`)."""
    return check_alignment(page_index, align_page(page, readings, lost))


def check_alignment(page_index: int, al: Alignment) -> Checked:
    """The maths checks on an aligned page (`page_align.Prepared.align`)."""
    if not al.no_text_layer:
        _Maths(al).run()
    return Checked(page_index, al)


def run_checks(
    pdf_bytes: bytes,
    readings: Mapping[int, Sequence[Reading]],
    ledgers: Mapping[int, PageLedger] | None = None,
) -> list[PageChecks]:
    """The checks on every page the page reader read (`readings`: the answers by 0-based page),
    as the content-free records for the run result, in page order. A page the checks raise on is
    recorded as failed (the error's class goes to the log, never its text): the checks are
    report-only and never stop a job."""
    out: list[PageChecks] = []
    for number in sorted(readings):
        try:
            page = layout.check_page(pdf_bytes, number)
            if page is None:
                out.append(PageChecks(page=number, no_text_layer=True))
                continue
            ledger = (ledgers or {}).get(number)
            lost = ledger.lost if ledger else None
            out.append(check_page(number, page, readings[number], lost).record())
        except Exception as error:  # report-only: whatever goes wrong on a page, the job goes on
            log.warning("page checks failed on page %d: %s", number, type(error).__name__)
            out.append(PageChecks(page=number, failed=True))
    return out
