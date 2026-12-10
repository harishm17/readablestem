"""Measure the report-only page checks (S1e) on recorded answers ($0, no model call).

    env -u ANTHROPIC_API_KEY .venv/bin/python -I scripts/page_checks_measure.py CMD --out DIR

CMD is one of

- `ledgers`: read each paper and course file's layout once and keep the glyph ledgers
  (`DIR/lost.json`);
- `parity`: the product's flags on the prototype's pages against the prototypes' `results.json`;
- `planted`: the prototypes' planted prose, maths, style and overline errors through the checks;
- `deletions`: a whole prose line, table row, list item and heading taken out of a recorded answer;
- `real`: the maths kinds on the gold audit's wrong and right equations.

Inputs are the recorded answers and PDFs of the prototypes (`proto-align`, `proto-style`); the
arXiv pages are read and the numbers printed. Course pages are counted only: no text of them is
printed. Results go to `DIR` as JSON; every line printed is a count, an id or an interval.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import html
import importlib.util
import json
import math
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from readablestem.pipeline import layout
from readablestem.pipeline.page_align import (
    Alignment,
    Block,
    Prepared,
    Reading,
    Span,
    Word,
    prepare,
)
from readablestem.pipeline.page_check_maths import check_alignment
from readablestem.pipeline.text_layer_compare import symbol_seq

SEED = 20261208
BRIEFS = Path("/home/harish/code/rs-wt/briefs/wave-16")
CACHE = Path.home() / ".cache" / "readablestem"
REAL = CACHE / "realworld"
COURSE_ANSWERS = CACHE / "wave16-recorded" / "course-hard"
COURSE_FILES = CACHE / "course-census" / "files"
COURSE = ("f0006", "f0084", "f0091", "f0140", "f0147", "f0350")
SECTION = re.compile(r'<section data-page="(\d+)">\n(.*?)\n</section>', re.S)
MATHS_KINDS = ("script-mismatch", "fraction-mismatch", "style-mismatch", "overline-mismatch")


# ------------------------------------------------------------------------------ statistics


def _cdf(k: int, n: int, p: float) -> float:
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def clopper_pearson(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """The exact two-sided interval for k of n (bisection on the binomial tails)."""

    def bisect(ok: Any) -> float:
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            if ok(mid):
                lo = mid
            else:
                hi = mid
        return lo

    lower = 0.0 if k == 0 else bisect(lambda p: 1 - _cdf(k - 1, n, p) < alpha / 2)
    upper = 1.0 if k == n else bisect(lambda p: _cdf(k, n, p) > alpha / 2)
    return lower, upper


def fmt(k: int, n: int) -> str:
    if not n:
        return "0/0"
    lo, hi = clopper_pearson(k, n)
    return f"{k}/{n} [{lo * 100:.0f}-{hi * 100:.0f}%]"


# ---------------------------------------------------------------------------------- inputs


def _replay_module() -> Any:
    spec = importlib.util.spec_from_file_location(
        "arxiv_replay", Path(__file__).with_name("arxiv_replay.py")
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["arxiv_replay"] = module
    spec.loader.exec_module(module)
    return module


def _bridged(body: str, replay: Any) -> str:
    """A recorded page fragment in the shape `parse_answer` takes (the replay's bridge, level 2:
    tags outside the vocabulary written as `span`)."""
    known = replay.vocabulary_tags()

    def rename(m: re.Match[str]) -> str:
        name = m.group(2).lower()
        if name in known or name in {"page_html", "page_report"}:
            return m.group(0)
        return f"<{m.group(1)}{ {'i': 'em', 'b': 'strong'}.get(name, 'span') }"

    fragment = re.sub(r"<(/?)([A-Za-z][A-Za-z0-9]*)", rename, body)
    return f"<page_html>{fragment}</page_html><page_report>{{}}</page_report>"


def _nodes(body: str, replay: Any) -> list[Any]:
    """A recorded page fragment as the product's answer nodes."""
    return replay.parse(_bridged(body, replay), 2, Counter()).nodes


class Item:
    """One recorded document: its PDF, its pages' answers (nodes) and its layout ledgers."""

    def __init__(self, key: str, pdf: Path, html: Path) -> None:
        self.key, self.pdf_path, self.html_path = key, pdf, html
        self.pdf = pdf.read_bytes()
        self.sections = {int(n): body for n, body in SECTION.findall(html.read_text("utf-8"))}
        self.lost: dict[int, dict[str, set[int]]] = {}
        self._pages: dict[int, Any] = {}

    @property
    def course(self) -> bool:
        return self.key.startswith("course:")

    def check_page(self, pn: int) -> Any:
        if pn not in self._pages:
            self._pages[pn] = layout.check_page(self.pdf, pn - 1)
        return self._pages[pn]

    def prepared(self, pn: int, replay: Any) -> Prepared | None:
        page = self.check_page(pn)
        if page is None:
            return None
        nodes = _nodes(self.sections[pn], replay)
        return prepare(page, [Reading(nodes)], self.lost.get(pn - 1))


MODEL = "claude-sonnet-5-5"


def built_html(it: Item, pn: int, replay: Any) -> str:
    """The student's HTML of one page, built from the recorded answer as the replay builds it
    (the parser and `build_page`, then `render_html`; no model call). Empty when nothing is
    built."""
    import pymupdf

    from readablestem.pipeline import assemble, page_reader, page_reader_build

    bridged = replay._TAG.sub("", _bridged(it.sections[pn], replay))
    answer = replay.parse(bridged, 2, Counter())
    read = page_reader.build_request(it.pdf, pn - 1, model=MODEL)
    rect = pymupdf.open(stream=it.pdf, filetype="pdf")[pn - 1].rect
    built = page_reader_build.build_page(
        pn - 1,
        [page_reader_build.Piece(answer, read, bridged)],
        box=(rect.x0, rect.y0, rect.x1, rect.y1),
        png=read.request.images[0],
        model=MODEL,
    )
    if built is None:
        return ""
    return assemble.render_html(
        title="page",
        lang="en",
        elements=built.elements,
        fixes=list(built.fixes.values()),
        crops={},
    )


def papers() -> list[tuple[str, str]]:
    """The prototype's twelve papers: (slug, part), from its results and where the files are."""
    results = json.loads((BRIEFS / "proto-align" / "results.json").read_text())
    slugs = sorted({p["id"].split(":")[1] for p in results["pages"] if p["id"].startswith("arxiv")})
    found = []
    for slug in slugs:
        part = next(
            p
            for p in ("fresh8", "fresh9", "fresh10")
            if (REAL / "gold" / p / "pdfs" / f"{slug}.pdf").exists()
        )
        found.append((slug, part))
    return found


def items(only: str | None = None) -> list[Item]:
    out: list[Item] = []
    for fid in COURSE:
        if only in (None, "course"):
            out.append(
                Item(f"course:{fid}", COURSE_FILES / f"{fid}.pdf", COURSE_ANSWERS / f"{fid}.html")
            )
    for slug, part in papers():
        if only in (None, "arxiv"):
            html = (
                REAL
                / "runs"
                / part
                / "chat"
                / "systems"
                / "v2i-sonnet-med"
                / f"arxiv__{slug}.run1.html"
            )
            out.append(Item(f"arxiv:{slug}", REAL / "gold" / part / "pdfs" / f"{slug}.pdf", html))
    return out


def load_ledgers(out: Path, all_items: list[Item]) -> None:
    path = out / "lost.json"
    if path.exists():
        saved = json.loads(path.read_text())
        for it in all_items:
            it.lost = {
                int(p): {r: set(ids) for r, ids in d.items()} for p, d in saved[it.key].items()
            }
        return
    saved = {}
    for it in all_items:
        doc = layout.analyze(it.pdf)
        it.lost = {p: {r: set(ids) for r, ids in led.lost.items()} for p, led in doc.glyphs.items()}
        saved[it.key] = {p: {r: sorted(ids) for r, ids in d.items()} for p, d in it.lost.items()}
        print("ledgers", it.key, len(it.lost), flush=True)
    path.write_text(json.dumps(saved))


# ------------------------------------------------------------------------------- one page


class Run:
    """The checks run on one page's blocks (as read, or an edited copy)."""

    def __init__(self, prep: Prepared, blocks: list[Block] | None = None) -> None:
        self.prep = prep
        al = prep.align(blocks)
        self.checked = check_alignment(0, al)
        self.al: Alignment = al

    @property
    def flags(self) -> list[Any]:
        return self.checked.flags

    def clean_blocks(self) -> set[str]:
        """Blocks the checks leave alone and the alignment placed (the pool of a planted error)."""
        bad = {f.block.id for f in self.flags if f.block is not None}
        return {
            b.id
            for b in self.al.blocks
            if b.id not in bad
            and self.al.region.get(b.id) is not None
            and b.id not in self.al.exempt
        }

    def line_flags(self, lines: set[int], kind: str = "omitted") -> int:
        return sum(1 for f in self.flags if f.kind == kind and f.line in lines)


def box_of(al: Alignment, units: list[int]) -> list[float] | None:
    boxes = [al.U[i].g.box for i in units]
    if not boxes:
        return None
    return [
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    ]


def flag_box(run: Run, flag: Any) -> list[float] | None:
    box = box_of(run.al, flag.units)
    if box is None and flag.kind == "omitted" and flag.line is not None:
        ids = [i for i, u in enumerate(run.al.U) if u.g.line == flag.line]
        box = box_of(run.al, ids)
    if box is None and flag.block is not None:
        ids = [i for i, c in enumerate(run.al.pg.claimed) if c == flag.block.id]
        box = box_of(run.al, ids)
    return box


def touches(a: list[float] | None, b: list[float] | None, slack: float = 2.0) -> bool:
    if a is None or b is None:
        return False
    return (
        a[0] - slack <= b[2]
        and b[0] - slack <= a[2]
        and a[1] - slack <= b[3]
        and b[1] - slack <= a[3]
    )


# ------------------------------------------------------------------------------- parity


def cmd_parity(args: argparse.Namespace) -> None:
    replay = _replay_module()
    proto = {}
    for name in ("proto-align", "proto-style"):
        proto[name] = json.loads((BRIEFS / name / "results.json").read_text())
    theirs = [
        f
        for name, d in proto.items()
        for f in d["flags"]
        if f["page"].startswith("arxiv") and f["kind"] in ("omitted", "unsupported", *MATHS_KINDS)
    ]
    # proto-style repeats proto-align's flags: one copy of each
    seen: set[tuple] = set()
    unique = []
    for f in theirs:
        key = (
            f["page"],
            f["kind"],
            f["part"],
            f["span"],
            tuple(round(x) for x in (f["box"] or [])),
            f.get("detail", "")[:30],
        )
        if key not in seen:
            seen.add(key)
            unique.append(f)
    theirs = unique
    mine: list[dict[str, Any]] = []
    pages = Counter()
    all_items = items("arxiv")
    load_ledgers(args.out, all_items)
    for it in all_items:
        slug = it.key.split(":")[1]
        for pn in sorted(it.sections):
            prep = it.prepared(pn, replay)
            if prep is None:
                continue
            run = Run(prep)
            pages[it.key] += 1
            for f in run.flags:
                mine.append(
                    dict(
                        page=f"arxiv:{slug}:{pn}",
                        kind=f.kind,
                        part=f.part,
                        line=f.line,
                        box=flag_box(run, f),
                        detail=f.detail[:120],
                        span=f.span.id if f.span else None,
                    )
                )
    (args.out / "parity-flags.json").write_text(json.dumps(mine))
    print("pages", sum(pages.values()), "papers", len(pages))
    for kind in ("omitted", "unsupported", *MATHS_KINDS):
        p = [f for f in theirs if f["kind"] == kind]
        m = [f for f in mine if f["kind"] == kind]
        both_p = [
            f
            for f in p
            if any(
                g["page"] == f["page"] and touches(f["box"], g["box"])
                for g in m
                if g["kind"] == kind
            )
        ]
        both_m = [
            g for g in m if any(g["page"] == f["page"] and touches(f["box"], g["box"]) for f in p)
        ]
        print(
            f"{kind:20s} prototype {len(p):3d} product {len(m):3d} both {len(both_p):3d} "
            f"(product side {len(both_m):3d}) "
            f"only prototype {len(p) - len(both_p):3d} only product {len(m) - len(both_m):3d}"
        )
    (args.out / "parity-only.json").write_text(
        json.dumps(
            {
                "only_prototype": [
                    f
                    for f in theirs
                    if not any(
                        g["page"] == f["page"]
                        and g["kind"] == f["kind"]
                        and touches(f["box"], g["box"])
                        for g in mine
                    )
                ],
                "only_product": [
                    g
                    for g in mine
                    if not any(
                        f["page"] == g["page"]
                        and f["kind"] == g["kind"]
                        and touches(f["box"], g["box"])
                        for f in theirs
                    )
                ],
            },
            default=str,
        )
    )


# ------------------------------------------------------------------------------- mutations


def brace_arg(s: str, i: int) -> int | None:
    if i >= len(s) or s[i] != "{":
        return None
    depth = 0
    for j in range(i, len(s)):
        depth += (s[j] == "{") - (s[j] == "}")
        if depth == 0:
            return j
    return None


def m_not(b: Block) -> bool:
    ws = [i for i, it in enumerate(b.items) if isinstance(it, Word)]
    if len(ws) < 8:
        return False
    b.items.insert(ws[len(ws) // 2] + 1, Word("not", symbol_seq("not")))
    return True


def m_sentence(b: Block) -> bool:
    if len([it for it in b.items if isinstance(it, Word)]) < 8:
        return False
    for w in [
        "The",
        "committee",
        "later",
        "approved",
        "the",
        "revised",
        "budget",
        "without",
        "further",
        "objection.",
    ]:
        b.items.append(Word(w, symbol_seq(w)))
    return True


def m_digits_prose(b: Block) -> bool:
    for i, it in enumerate(b.items):
        if isinstance(it, Word):
            m = re.search(r"(\d)(?!\1)(\d)", it.raw)
            if m:
                raw = it.raw[: m.start()] + m.group(2) + m.group(1) + it.raw[m.end() :]
                b.items[i] = Word(raw, symbol_seq(raw))
                return True
    return False


def tex_mut(fn: Any) -> Any:
    def apply(b: Block) -> bool:
        for i, it in enumerate(b.items):
            if isinstance(it, Span) and it.ok and not it.skip:
                t = fn(it.tex)
                if t and t != it.tex:
                    new = Span(t, it.display, it.id)
                    if new.ok and len(new.toks) == len(it.toks) and not new.skip:
                        b.items[i] = new
                        return True
        return False

    return apply


def d_sign(t: str) -> str | None:
    m = re.search(r"(?<=[\w\)\}\]])\s*([+\-])\s*(?=[\w\\(\[{])", t)
    return t[: m.start(1)] + ("-" if m.group(1) == "+" else "+") + t[m.end(1) :] if m else None


def d_frac(t: str) -> str | None:
    for m in re.finditer(r"\\d?frac", t):
        i = m.end()
        j = brace_arg(t, i)
        if j is None:
            continue
        k = brace_arg(t, j + 1)
        if k is None:
            continue
        a, c = t[i : j + 1], t[j + 1 : k + 1]
        if a != c:
            return t[:i] + c + a + t[k + 1 :]
    return None


def d_exp(t: str) -> str | None:
    m = re.search(r"\^(\{[^{}]*\}|[A-Za-z0-9])", t)
    if not m:
        return None
    return (
        t[: m.start()] + (m.group(1) if len(m.group(1)) == 1 else m.group(1)[1:-1]) + t[m.end() :]
    )


def d_sub(t: str) -> str | None:
    m = re.search(r"_(\{[^{}]*\}|[A-Za-z0-9])", t)
    if not m or t[m.end() : m.end() + 1] == "^" or "^" in t[: m.start()][-3:]:
        return None
    return t[: m.start()] + "^" + m.group(1) + t[m.end() :]


MUT_PROSE_MATHS: dict[str, Any] = {
    "inserted not": m_not,
    "invented sentence": m_sentence,
    "swapped digits (prose)": m_digits_prose,
    "flipped sign": tex_mut(d_sign),
    "num/den swapped": tex_mut(d_frac),
    "exponent moved to base": tex_mut(d_exp),
    "subscript made superscript": tex_mut(d_sub),
}

STYLES = ("mathcal", "mathbb", "mathbf", "boldsymbol", "mathrm")


def _style_of(tok: Any) -> str | None:
    from readablestem.pipeline.page_check_maths import latex_class

    return latex_class(tok) if tok.k.isalpha() else None


def strip_cmd(cmds: tuple[str, ...]) -> Any:
    def apply(t: str, sp: Span) -> Span | None:
        for m in re.finditer(r"\\(?:" + "|".join(cmds) + r")\s*\{", t):
            j = brace_arg(t, m.end() - 1)
            if j is None:
                continue
            new = Span(t[: m.start()] + t[m.end() : j] + t[j + 1 :], sp.display, sp.id)
            if (
                new.ok
                and len(new.toks) == len(sp.toks)
                and [_style_of(x) for x in new.toks] != [_style_of(x) for x in sp.toks]
            ):
                return new
        return None

    return apply


def drop_overline(t: str, sp: Span) -> Span | None:
    if not sp.overs:
        return None
    for m in re.finditer(r"\\(?:overline|bar|widebar|overbar)\s*\{", t):
        j = brace_arg(t, m.end() - 1)
        if j is None:
            continue
        new = Span(t[: m.start()] + t[m.end() : j] + t[j + 1 :], sp.display, sp.id)
        if new.ok and len(new.overs) < len(sp.overs):
            return new
    return None


def add_overline(t: str, sp: Span) -> Span | None:
    if sp.overs:
        return None
    for m in re.finditer(r"(?<![\\A-Za-z{])([A-Za-z])(?![A-Za-z])", t):
        if re.search(r"\\(?:text|mathrm|operatorname|begin|end)\{[^{}]*$", t[: m.start()]):
            continue
        new = Span(
            t[: m.start()] + "\\overline{" + m.group(1) + "}" + t[m.end() :], sp.display, sp.id
        )
        if new.ok and new.overs:
            return new
    return None


MUT_STYLE: dict[str, tuple[str, Any]] = {
    **{f"strip \\{c}": ("style-mismatch", strip_cmd((c,))) for c in STYLES},
    "remove overline/bar": ("overline-mismatch", drop_overline),
    "add overline": ("overline-mismatch", add_overline),
}


def copy_block(b: Block) -> Block:
    new = copy.copy(b)
    new.items = list(b.items)
    return new


def pages_of(args: argparse.Namespace) -> list[tuple[Item, int, Prepared, Run]]:
    """Every page with a text layer, its read answer and its baseline run."""
    replay = _replay_module()
    all_items = items()
    load_ledgers(args.out, all_items)
    out = []
    for it in all_items:
        for pn in sorted(it.sections):
            prep = it.prepared(pn, replay)
            if prep is None:
                continue
            run = Run(prep)
            if run.al.no_text_layer:
                continue
            out.append((it, pn, prep, run))
    return out


def cmd_planted(args: argparse.Namespace) -> None:
    pages = pages_of(args)
    pool: dict[str, list[tuple[int, str, int]]] = defaultdict(list)
    spool: dict[str, list[tuple[int, str, int]]] = defaultdict(list)
    for pi, (_it, _pn, _prep, run) in enumerate(pages):
        ok = run.clean_blocks()
        for b in run.al.blocks:
            if b.id not in ok:
                continue
            for name, fn in MUT_PROSE_MATHS.items():
                if fn(copy_block(b)):
                    pool[name].append((pi, b.id, -1))
            for i, item in enumerate(b.items):
                if isinstance(item, Span) and item.ok:
                    for name, (_, fn) in MUT_STYLE.items():
                        if fn(item.tex, item) is not None:
                            spool[name].append((pi, b.id, i))
    rng = random.Random(SEED)
    out: dict[str, Any] = {}
    for name, fn in MUT_PROSE_MATHS.items():
        cand = pool[name]
        pick = rng.sample(cand, min(30, len(cand)))
        caught = 0
        found: Counter[str] = Counter()
        for pi, bid, _ in pick:
            _it, _pn, prep, _base = pages[pi]
            blocks = [copy_block(b) for b in prep.blocks]
            b = next(x for x in blocks if x.id == bid)
            fn(b)
            run = Run(prep, blocks)
            got = {f.kind for f in run.flags if f.block is not None and f.block.id == bid}
            caught += bool(got)
            found.update(got)
        out[name] = dict(pool=len(cand), n=len(pick), caught=caught, kinds=dict(found))
        print(
            f"{name:28s} pool {len(cand):4d} n {len(pick):2d} "
            f"caught {fmt(caught, len(pick))} {dict(found)}",
            flush=True,
        )
    rng = random.Random(SEED)
    for name, (kind, fn) in MUT_STYLE.items():
        cand = spool[name]
        pick = rng.sample(cand, min(30, len(cand)))
        caught = 0
        for pi, bid, i in pick:
            _it, _pn, prep, _base = pages[pi]
            blocks = [copy_block(b) for b in prep.blocks]
            b = next(x for x in blocks if x.id == bid)
            old = b.items[i]
            assert isinstance(old, Span)
            b.items[i] = fn(old.tex, old)
            run = Run(prep, blocks)
            caught += any(
                f.kind == kind
                and f.span is not None
                and f.span.id == old.id
                and f.block is not None
                and f.block.id == bid
                for f in run.flags
            )
        out[name] = dict(pool=len(cand), n=len(pick), caught=caught)
        print(
            f"{name:28s} pool {len(cand):4d} n {len(pick):2d} caught {fmt(caught, len(pick))}",
            flush=True,
        )
    (args.out / "planted.json").write_text(json.dumps(out, indent=1))


# ------------------------------------------------------------------------------- deletions


def _lines_of(al: Alignment, block_ids: set[str]) -> set[int]:
    """The layout lines the blocks' letters stand on, leaving out letters the checks exempt
    (furniture, figure text, declared records): a deletion there is not meant to be caught."""
    return {al.U[i].g.line for i, c in enumerate(al.pg.claimed) if c in block_ids and al._named(i)}


def cmd_deletions(args: argparse.Namespace) -> None:
    pages = pages_of(args)
    pool: dict[str, list[tuple[int, Any]]] = defaultdict(list)
    for pi, (_it, _pn, _prep, run) in enumerate(pages):
        al = run.al
        flagged_lines = {f.line for f in run.flags if f.line is not None}
        clean = run.clean_blocks()
        by_row: dict[str, list[Block]] = defaultdict(list)
        for b in al.blocks:
            if b.row:
                by_row[f"{b.row}"].append(b)
            claimed = [i for i, c in enumerate(al.pg.claimed) if c == b.id and al._named(i)]
            if len(claimed) < 4 or b.id not in clean or b.box is not None:
                continue
            lines = _lines_of(al, {b.id})
            if lines & flagged_lines:
                continue
            if b.host.startswith("h") and len(b.host) == 2 and b.host[1].isdigit():
                pool["heading"].append((pi, (frozenset({b.id}), frozenset(lines))))
            elif b.host == "li":
                pool["list item"].append((pi, (frozenset({b.id}), frozenset(lines))))
            elif b.host == "p" and not b.row:
                # one whole layout line inside the block: its words, a line with at least 4 of them
                got = al.word_units.get(b.id, [])
                words = [k for k in range(len(got)) if got[k]]
                by_line: dict[int, list[int]] = defaultdict(list)
                for k in words:
                    us = got[k]
                    if len({al.U[u].g.line for u in us}) == 1:
                        by_line[al.U[us[0]].g.line].append(k)
                for line, ks in by_line.items():
                    ids = [i for i in range(len(al.U)) if al.U[i].g.line == line and al._named(i)]
                    if len(ks) >= 4 and ids and all(al.pg.claimed[i] == b.id for i in ids):
                        pool["prose line"].append((pi, (b.id, frozenset(ks), line)))
        for bs in by_row.values():
            ids = {b.id for b in bs}
            lines = _lines_of(al, ids)
            if (
                len(bs) >= 2
                and ids <= clean
                and lines
                and not lines & flagged_lines
                and all(
                    len([i for i, c in enumerate(al.pg.claimed) if c == b.id and al._named(i)]) >= 1
                    for b in bs
                )
            ):
                pool["table row"].append((pi, (frozenset(ids), frozenset(lines))))
    rng = random.Random(SEED)
    out: dict[str, Any] = {}
    for name in ("prose line", "table row", "list item", "heading"):
        cand = pool[name]
        pick = rng.sample(cand, min(30, len(cand)))
        caught = 0
        for pi, spec in pick:
            _it, _pn, prep, _base = pages[pi]
            blocks = [copy_block(b) for b in prep.blocks]
            if name == "prose line":
                bid, drop, line = spec
                b = next(x for x in blocks if x.id == bid)
                kept = []
                wi = 0
                for item in b.items:
                    if isinstance(item, Word):
                        if wi not in drop:
                            kept.append(item)
                        wi += 1
                    else:
                        kept.append(item)
                b.items = kept
                lines = {line}
            else:
                ids, lines = spec
                blocks = [b for b in blocks if b.id not in ids]
            run = Run(prep, blocks)
            caught += run.line_flags(set(lines)) > 0
        out[name] = dict(pool=len(cand), n=len(pick), caught=caught)
        print(
            f"{name:12s} pool {len(cand):4d} n {len(pick):2d} caught {fmt(caught, len(pick))}",
            flush=True,
        )
    (args.out / "deletions.json").write_text(json.dumps(out, indent=1))


# ----------------------------------------------------------------------------- real errors


def cmd_real(args: argparse.Namespace) -> None:
    replay = _replay_module()
    rows = json.loads((BRIEFS / "proto-style" / "m2.json").read_text())
    by_slug: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_slug[r["slug"]].append(r)
    all_items = items("arxiv")
    load_ledgers(args.out, all_items)
    norm = lambda t: re.sub(r"\\tag\*?\{[^{}]*\}|\\(?:left|right|,|;|!|:|\s)|\s+", "", t or "")  # noqa: E731
    tally = Counter()
    detail: list[dict[str, Any]] = []
    for it in all_items:
        slug = it.key.split(":")[1]
        used: dict[int, set[str]] = defaultdict(set)
        for pn in sorted({r["page"] for r in by_slug[slug]}):
            prep = it.prepared(pn, replay) if pn in it.sections else None
            if prep is None:
                continue
            run = Run(prep)
            flags_by_span: dict[str, list[Any]] = defaultdict(list)
            for f in run.flags:
                if f.span is not None and f.kind in MATHS_KINDS:
                    flags_by_span[f.span.id].append(f)
            spans = [(b, sp) for b in run.al.blocks for sp in b.spans]
            for r in [x for x in by_slug[slug] if x["page"] == pn]:
                match = next(
                    (
                        sp
                        for b, sp in spans
                        if sp.id not in used[pn] and norm(sp.tex) == norm(r["out"])
                    ),
                    None,
                )
                if match is None:
                    tally[("right" if r["right"] else "wrong", "unmapped")] += 1
                    continue
                used[pn].add(match.id)
                flagged = flags_by_span.get(match.id, [])
                gold, out = norm(r["gold"]), norm(r["out"])
                diff = Counter(re.findall(r"\\[A-Za-z]+|.", gold)) - Counter(
                    re.findall(r"\\[A-Za-z]+|.", out)
                )
                diff += Counter(re.findall(r"\\[A-Za-z]+|.", out)) - Counter(
                    re.findall(r"\\[A-Za-z]+|.", gold)
                )
                at = any(
                    re.sub(r"[{}]", "", d.detail.split("'")[1] if "'" in d.detail else "") in diff
                    or d.kind in ("fraction-mismatch", "overline-mismatch")
                    for d in flagged
                )
                tally[("right" if r["right"] else "wrong", "flagged" if flagged else "clear")] += 1
                if flagged and not r["right"]:
                    tally[("wrong", "flagged at the difference")] += int(at)
                detail.append(
                    dict(
                        id=r["id"],
                        right=r["right"],
                        kinds=sorted({f.kind for f in flagged}),
                        at=at,
                        skip=sorted(match.skip),
                        firm=sum(t.firm for t in match.toks),
                        ntok=len(match.toks),
                    )
                )
    (args.out / "real.json").write_text(json.dumps(detail, indent=1))
    wrong = tally[("wrong", "flagged")] + tally[("wrong", "clear")]
    right = tally[("right", "flagged")] + tally[("right", "clear")]
    print(
        "mapped wrong",
        wrong,
        "mapped right",
        right,
        "unmapped",
        {k: v for k, v in tally.items() if k[1] == "unmapped"},
    )
    print("wrong flagged by a maths kind", fmt(tally[("wrong", "flagged")], wrong))
    print(
        "wrong flagged at the real difference",
        fmt(tally[("wrong", "flagged at the difference")], wrong),
    )
    print("right flagged", fmt(tally[("right", "flagged")], right))
    print("by kind (all mapped)", dict(Counter(k for d in detail for k in d["kinds"])))


# ------------------------------------------------------------------- flags and judging packets

FLAG_KINDS = ("omitted", "unsupported", "src-contradicted", *MATHS_KINDS)
PACKETS = Path("/tmp/blind/s3-flags-20261210")
KEYS = Path("/home/harish/code/rs-wt/briefs/wave-17/s3-out")
SAMPLE_SEED = 20261210
SAMPLE_MAX = 60


def poisson_interval(k: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """The exact (Garwood) interval for k flags over n pages, as flags a page."""

    def cdf(m: int, lam: float) -> float:
        return sum(math.exp(-lam) * lam**i / math.factorial(i) for i in range(m + 1))

    def bisect(ok: Any, hi: float) -> float:
        lo = 0.0
        for _ in range(80):
            mid = (lo + hi) / 2
            if ok(mid):
                lo = mid
            else:
                hi = mid
        return lo

    lower = 0.0 if k == 0 else bisect(lambda lam: 1 - cdf(k - 1, lam) < alpha / 2, k + 10.0)
    upper = bisect(lambda lam: cdf(k, lam) > alpha / 2, 3 * k + 30.0)
    return lower / n, upper / n


def rate(k: int, n: int) -> str:
    if not n:
        return "0 flags / 0 pages"
    lo, hi = poisson_interval(k, n)
    return f"{k} flags / {n} pages = {k / n:.2f} a page [{lo:.2f}-{hi:.2f}]"


KEEP_OUT = BRIEFS.parent / "wave-15" / "step0" / "fresh-keep-out.txt"


def judgeable(key: str) -> str | None:
    """None when a course file may go into a judging item, else why not (a short reason, never
    an id): it must be a census file (in the census manifest with its download URL, its PDF under
    `course-census/files`), not a corpus entry, not on the fresh keep-out list, and not one of
    the owner's own files (those are not in the census manifest, and their folder is not read)."""
    from readablestem.eval.corpus import load_manifest

    fid = key.split(":")[1]
    census = {
        json.loads(line)["id"]
        for line in (CACHE / "course-census" / "manifest.jsonl").read_text().splitlines()
        if line.strip()
    }
    if fid in load_manifest():
        return "a corpus entry"
    if fid not in census or not (COURSE_FILES / f"{fid}.pdf").exists():
        return "not a census file"
    kept_out = {t for t in re.split(r"\W+", KEEP_OUT.read_text()) if t}
    if fid in kept_out:
        return "on the keep-out list"
    return None


def style_font(flag: Any) -> str | None:
    """The page font a style flag names, without its subset prefix and with its size and
    digits dropped (a family, never a letter of the page)."""
    m = re.search(r"\(([^()]*)\)\s*$", flag.detail) if flag.kind == "style-mismatch" else None
    return re.sub(r"\d+$", "", m.group(1)) if m else None


def style_pair(flag: Any) -> str | None:
    """The two letter styles a style flag compares, "answer>page" (no letter, no page text)."""
    if flag.kind != "style-mismatch":
        return None
    m = re.search(r"answer (\w+), page (\w+)", flag.detail)
    return f"{m.group(1)}>{m.group(2)}" if m else "?"


def collect(args: argparse.Namespace) -> tuple[list[dict[str, Any]], dict[str, Counter[str]]]:
    """Every flag of every page of the arXiv and course sets (kind, page, line, box, block and
    span ids), plus per-set page counts. Nothing of a page's text is kept."""
    replay = _replay_module()
    all_items = items()
    load_ledgers(args.out, all_items)
    rows: list[dict[str, Any]] = []
    pages: dict[str, Counter[str]] = {"arxiv": Counter(), "course": Counter()}
    for it in all_items:
        group = "course" if it.course else "arxiv"
        for pn in sorted(it.sections):
            prep = it.prepared(pn, replay)
            if prep is None:
                pages[group]["no text layer or page"] += 1
                continue
            run = Run(prep)
            pages[group]["checked"] += 1
            pages[group][f"{it.key} pages"] += 1
            for f in run.flags:
                box = flag_box(run, f)
                rows.append(
                    dict(
                        set=group,
                        page=it.key,
                        pn=pn,
                        kind=f.kind,
                        part=f.part,
                        line=f.line,
                        box=box,
                        block=f.block.id if f.block else None,
                        host=f.block.host if f.block else None,
                        span=f.span.id if f.span else None,
                        pair=style_pair(f),
                        font=style_font(f),
                    )
                )
    return rows, pages


def cmd_flags(args: argparse.Namespace) -> None:
    rows, pages = collect(args)
    (args.out / "flags.json").write_text(json.dumps(rows))
    (args.out / "flag-pages.json").write_text(json.dumps({k: dict(v) for k, v in pages.items()}))
    before = json.loads((BRIEFS / "s1e-out" / "parity-flags.json").read_text())
    for group in ("arxiv", "course"):
        n = pages[group]["checked"]
        mine = [r for r in rows if r["set"] == group]
        print(f"== {group}: pages checked {n}; not checked {pages[group]['no text layer or page']}")
        if group == "arxiv":
            old = Counter(f["kind"] for f in before)
            print("   S1e (before OP-26):", rate(len(before), n), dict(old))
        print("   now:", rate(len(mine), n))
        for kind in FLAG_KINDS:
            k = sum(1 for r in mine if r["kind"] == kind)
            on = len({(r["page"], r["pn"]) for r in mine if r["kind"] == kind})
            line = f"   {kind:18s} {rate(k, n)}; pages with one: {fmt(on, n)}"
            if group == "arxiv":
                line += f"; S1e {sum(1 for f in before if f['kind'] == kind)}"
            print(line)
        if group == "arxiv":
            per = Counter((r["page"], r["pn"]) for r in mine)
            print("   flags per page:", dict(sorted(Counter(per.values()).items())))


def block_text(b: Block) -> str:
    """The block as the student's text shows it: its words, maths as LaTeX."""
    return " ".join(
        it.raw if isinstance(it, Word) else (f"$${it.tex}$$" if it.display else f"${it.tex}$")
        for it in b.items
    )


def line_extents(run: Run) -> dict[int, list[float]]:
    """The box of each layout line of the page, from its characters."""
    ext: dict[int, list[float]] = {}
    for u in run.al.U:
        e = ext.setdefault(u.g.line, [*u.g.box])
        e[0], e[1] = min(e[0], u.g.box[0]), min(e[1], u.g.box[1])
        e[2], e[3] = max(e[2], u.g.box[2]), max(e[3], u.g.box[3])
    return ext


def control_lines(run: Run, flagged: list[dict[str, Any]]) -> list[tuple[int, list[float]]]:
    """Lines of the page that carry no flag and are not furniture: the pool a control is drawn
    from (a line needs at least three letters or digits; a line most of whose glyphs layout let
    go of as furniture is left out)."""
    letters: Counter[int] = Counter()
    gone: Counter[int] = Counter()
    for u in run.al.U:
        if u.p:
            letters[u.g.line] += 1
            gone[u.g.line] += u.g.gid in run.prep.hidden or u.g.furn
    out = []
    for n, box in sorted(line_extents(run).items()):
        if letters[n] < 3 or gone[n] * 2 > letters[n]:
            continue
        if any(f["line"] == n or touches(f["box"], box, 0.0) for f in flagged):
            continue
        out.append((n, box))
    return out


def crop_of(run: Run, box: list[float], width: float, height: float) -> tuple[float, float]:
    """The vertical extent of the excerpt: the target plus two lines above and two below that
    overlap it sideways."""
    side = [e for e in line_extents(run).values() if e[0] < box[2] and e[2] > box[0]]
    above = sorted((e for e in side if e[3] <= box[1] + 1), key=lambda e: e[3])[-2:]
    below = sorted((e for e in side if e[1] >= box[3] - 1), key=lambda e: e[1])[:2]
    return (
        max(0.0, min([box[1], *[e[1] for e in above]]) - 1),
        min(height, max([box[3], *[e[3] for e in below]]) + 1),
    )


def conversion_of(run: Run, top: float, bottom: float) -> str:
    """Every answer block that cites a line inside the excerpt, or holds a glyph inside it, in
    answer order: nothing that says which block the flag is on, or whether any block holds it."""
    al = run.al
    inside = {
        al.pg.claimed[i]
        for i, u in enumerate(al.U)
        if al.pg.claimed[i] and top <= (u.g.box[1] + u.g.box[3]) / 2 <= bottom
    }
    shown = []
    for b in al.blocks:
        cites = any(
            n in b.layer and top <= (b.layer[n][1] + b.layer[n][3]) / 2 <= bottom
            for n in b.src_lines
        )
        if cites or b.id in inside:
            shown.append(block_text(b))
    return "\n".join(shown)


JUDGES = KEYS / "judges"
# what a judge's verdict must be for a kind of flag to count as confirmed
CONFIRMS = {
    "omitted": {"missing"},
    "unsupported": {"extra", "changed"},
    "style-mismatch": {"changed"},
    "overline-mismatch": {"changed"},
    "fraction-mismatch": {"changed"},
    "script-mismatch": {"changed"},
    "src-contradicted": {"changed", "extra", "missing"},
}
PAGES = {"arxiv": 52, "course": 10}  # pages the checks ran on, per set


def judged(group: str) -> dict[str, tuple[str, list[str]]]:
    """Item -> (majority verdict of the three judges, their verdicts)."""
    stem = "arxiv-judge" if group == "arxiv" else "course-merged"
    votes: dict[str, list[str]] = defaultdict(list)
    for n in (1, 2, 3):
        for line in (JUDGES / f"{stem}-{n}.txt").read_text("utf-8").splitlines():
            m = re.match(r"(\d+):\s*(\w+)", line)
            if m:
                votes[m.group(1)].append(m.group(2).lower())
    out = {}
    for name, v in votes.items():
        top, count = Counter(v).most_common(1)[0]
        out[name] = (top if count >= 2 else "split", v)
    return out


def tally_line(k: int, n: int, pages: int) -> str:
    """precision k/n [CP], and the false flags a page with its exact interval."""
    if not n:
        return "no flags"
    lo, hi = poisson_interval(n - k, pages)
    rate_ = (n - k) / pages
    return (
        f"precision {fmt(k, n)}; false flags {n - k} / {pages} pages = {rate_:.2f} a page "
        f"[{lo:.2f}-{hi:.2f}]"
    )


def passes(k: int, n: int, pages: int) -> bool:
    return bool(n) and k / n >= 0.5 and (n - k) / pages <= 0.2


def cmd_verdicts(args: argparse.Namespace) -> None:
    """Precision per kind and set from the judges' verdicts, by code. A flag is confirmed when
    the three judges' majority verdict is the one its kind predicts; a control is a line with no
    flag, judged faulty when the majority is not "ok"."""
    rows = json.loads((args.out / "flags.json").read_text())
    summary: dict[str, Any] = {}
    cells: dict[tuple[str, str], list[int]] = defaultdict(lambda: [0, 0])  # (set, cell) -> k, n
    split_items = []
    styles: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    fonts: dict[tuple[str, str, str], list[int]] = defaultdict(lambda: [0, 0])
    controls: dict[str, Counter[str]] = {}
    for group in ("arxiv", "course"):
        key = json.loads((KEYS / f"key-{group}.json").read_text())
        verdict = judged(group)
        pool = [r for r in rows if r["set"] == group]
        controls[group] = Counter()
        for name, v in sorted(key.items()):
            top, votes = verdict[name]
            if top == "split" or len(set(votes)) > 1:
                split_items.append((group, name, votes))
            if v["control"]:
                controls[group][top] += 1
                continue
            ok = top in CONFIRMS[v["kind"]]
            cell = v["kind"] + (f" ({v['part']})" if v["kind"] == "omitted" else "")
            for c in {v["kind"], cell}:
                cells[(group, c)][0] += ok
                cells[(group, c)][1] += 1
            if v["kind"] == "style-mismatch":
                match = next(
                    r
                    for r in pool
                    if (r["page"], r["pn"], r["kind"], r["line"], r["box"], r["span"])
                    == (v["page"], v["pn"], v["kind"], v["line"], v["box"], v["span"])
                )
                styles[match["pair"]][0] += ok
                styles[match["pair"]][1] += 1
                fonts[(match["pair"], match["font"], group)][0] += ok
                fonts[(match["pair"], match["font"], group)][1] += 1
    kinds = [
        "omitted (words)",
        "omitted (maths)",
        "omitted",
        "unsupported",
        "style-mismatch",
        "overline-mismatch",
        "fraction-mismatch",
        "script-mismatch",
        "src-contradicted",
    ]
    for cell in kinds:
        k_all = n_all = 0
        for group in ("arxiv", "course"):
            k, n = cells[(group, cell)]
            k_all, n_all = k_all + k, n_all + n
            print(f"{cell:18s} {group:6s} {tally_line(k, n, PAGES[group])}")
            summary[f"{cell}|{group}"] = dict(k=k, n=n, passes=passes(k, n, PAGES[group]))
        print(f"{cell:18s} pooled {tally_line(k_all, n_all, 62)}")
        both = all(passes(cells[(g, cell)][0], cells[(g, cell)][1], PAGES[g]) for g in PAGES)
        print(f"{'':18s} meets the bar on both sets: {both}")
        summary[f"{cell}|both"] = both
    for group in ("arxiv", "course"):
        c = controls[group]
        n = sum(c.values())
        print(
            f"controls {group}: {n} judged; majority verdicts {dict(c)}; "
            f"faulty {fmt(n - c['ok'], n)}"
        )
    print(
        "style pairs (answer>page, font family, set): confirmed/n",
        {" ".join(p): tuple(v) for p, v in sorted(fonts.items())},
        "\nstyle pairs (answer>page): confirmed/n",
        {p: tuple(v) for p, v in sorted(styles.items())},
    )
    print("items where the judges did not all agree:", [(g, n, v) for g, n, v in split_items])
    (args.out / "verdicts.json").write_text(
        json.dumps(
            dict(
                summary=summary,
                styles={p: v for p, v in styles.items()},
                controls={g: dict(c) for g, c in controls.items()},
            ),
            indent=1,
        )
    )


SCALE = 200 / 72  # 200 dpi, pixels per point
RED = (255, 0, 0)
THICK = 4  # pixels of the red outline


def is_red(px: tuple[int, ...]) -> bool:
    return px[0] > 200 and px[1] < 150 and px[2] < 150


def outline_px(box: list[float], pix: Any) -> tuple[int, int, int, int]:
    """The red outline's edges in the pixels of a crop's pixmap: the target box grown by
    1.5 pt sideways and 0.5 pt vertically, kept inside the pixmap. The crop and the page share
    one frame (display coordinates, as layout reports them), so no page turn or offset enters."""
    edge = THICK // 2 + 1
    x0 = round((box[0] - 1.5) * SCALE) - pix.x
    y0 = round((box[1] - 0.5) * SCALE) - pix.y
    x1 = round((box[2] + 1.5) * SCALE) - pix.x
    y1 = round((box[3] + 0.5) * SCALE) - pix.y
    return (
        max(x0, edge),
        max(y0, edge),
        min(x1, pix.width - 1 - edge),
        min(y1, pix.height - 1 - edge),
    )


def draw_outline(pix: Any, box: list[float]) -> None:
    x0, y0, x1, y1 = outline_px(box, pix)
    for t in range(-(THICK // 2), THICK - THICK // 2):
        for x in range(x0 - THICK // 2, x1 + THICK - THICK // 2):
            pix.set_pixel(x, y0 + t, RED)
            pix.set_pixel(x, y1 + t, RED)
        for y in range(y0 - THICK // 2, y1 + THICK - THICK // 2):
            pix.set_pixel(x0 + t, y, RED)
            pix.set_pixel(x1 + t, y, RED)


def ink_in(pix: Any, box: list[float]) -> int:
    """Pixels darker than a light grey inside the target box of a crop rendered without it."""
    x0 = max(0, round(box[0] * SCALE) - pix.x)
    x1 = min(pix.width, round(box[2] * SCALE) - pix.x)
    y0 = max(0, round(box[1] * SCALE) - pix.y)
    y1 = min(pix.height, round(box[3] * SCALE) - pix.y)
    return sum(1 for y in range(y0, y1) for x in range(x0, x1) if min(pix.pixel(x, y)[:3]) < 160)


def render_crop(it: Item, pn: int, run: Run, box: list[float], png: Path | None) -> tuple[Any, Any]:
    """The crop around the target at 200 dpi: (pixmap without the box, crop rectangle). With
    `png`, the red outline is drawn on a copy and saved there."""
    import pymupdf

    page = pymupdf.open(stream=it.pdf, filetype="pdf")[pn - 1]
    top, bottom = crop_of(run, box, page.rect.width, page.rect.height)
    rect = pymupdf.Rect(0, top, page.rect.width, bottom)
    base = page.get_pixmap(dpi=200, clip=rect)
    if png is not None:
        drawn = pymupdf.Pixmap(base, 0)
        draw_outline(drawn, box)
        drawn.save(png)
    return base, rect


def verify_png(it: Item, pn: int, run: Run, box: list[float], png: Path) -> list[str]:
    """Why an item's picture is wrong, by code: the box must lie inside the crop, hold ink of the
    page, and the picture must show the red outline where the box is."""
    import pymupdf

    why: list[str] = []
    if not png.exists():
        return ["no picture"]
    base, rect = render_crop(it, pn, run, box, None)
    if not (rect.y0 <= box[1] and box[3] <= rect.y1 and rect.x0 <= box[0] and box[2] <= rect.x1):
        why.append("box not inside the crop")
    if ink_in(base, box) < 8:
        why.append("no ink in the box")
    shown = pymupdf.Pixmap(str(png))
    if (shown.width, shown.height) != (base.width, base.height):
        why.append("picture is not the crop")
        return why
    x0, y0, x1, y1 = outline_px(box, base)
    tol = THICK + 1

    def red_along(points: list[tuple[int, int]], dx: int, dy: int) -> float:
        hit = sum(
            1
            for x, y in points
            if any(
                is_red(shown.pixel(x + dx * k, y + dy * k))
                for k in range(-tol, tol + 1)
                if 0 <= x + dx * k < shown.width and 0 <= y + dy * k < shown.height
            )
        )
        return hit / max(len(points), 1)

    xs = [(x, y0) for x in range(x0, x1 + 1, 2)]
    xb = [(x, y1) for x in range(x0, x1 + 1, 2)]
    ys = [(x0, y) for y in range(y0, y1 + 1, 2)]
    yr = [(x1, y) for y in range(y0, y1 + 1, 2)]
    if (
        min(red_along(xs, 0, 1), red_along(xb, 0, 1), red_along(ys, 1, 0), red_along(yr, 1, 0))
        < 0.8
    ):
        why.append("red outline not at the box")
    return why


def cmd_fixpackets(args: argparse.Namespace) -> None:
    """Check every judging item by code (box inside the crop, ink of the page in the box, the
    red outline in the picture where the box is) and redraw only the pictures that fail, plus
    `--also NAME` ones. An item that still fails is dropped in the key. Counts only."""
    replay = _replay_module()
    all_items = {it.key: it for it in items()}
    load_ledgers(args.out, list(all_items.values()))
    runs: dict[tuple[str, int], Run] = {}

    def run_of(page: str, pn: int) -> Run:
        if (page, pn) not in runs:
            prep = all_items[page].prepared(pn, replay)
            assert prep is not None
            runs[(page, pn)] = Run(prep)
        return runs[(page, pn)]

    for group in ("arxiv", "course"):
        folder = PACKETS / group
        path = KEYS / f"key-{group}.json"
        key = json.loads(path.read_text())
        failing: dict[str, list[str]] = {}
        live = [n for n, v in key.items() if not v.get("dropped")]
        for name in live:
            v = key[name]
            why = verify_png(
                all_items[v["page"]],
                v["pn"],
                run_of(v["page"], v["pn"]),
                v["box"],
                folder / f"{name}.png",
            )
            if why:
                failing[name] = why
        redo = sorted({*failing, *(n for n in args.also or [] if n in live and group == "arxiv")})
        kinds = Counter(w for ws in failing.values() for w in ws)
        dropped = 0
        for name in redo:
            v = key[name]
            it, run = all_items[v["page"]], run_of(v["page"], v["pn"])
            render_crop(it, v["pn"], run, v["box"], folder / f"{name}.png")
            if verify_png(it, v["pn"], run, v["box"], folder / f"{name}.png"):
                v["dropped"] = "; ".join(failing.get(name, ["checked after redraw"]))
                (folder / f"{name}.png").unlink()
                (folder / f"{name}.txt").unlink()
                dropped += 1
        path.write_text(json.dumps(key, indent=1))
        after = [
            n
            for n, v in key.items()
            if not v.get("dropped")
            and not verify_png(
                all_items[v["page"]],
                v["pn"],
                run_of(v["page"], v["pn"]),
                v["box"],
                folder / f"{n}.png",
            )
        ]
        print(
            group,
            "items",
            len(key),
            "failing before",
            len(failing),
            dict(kinds),
            "redrawn",
            len(redo),
            "dropped",
            dropped,
            "verified after",
            len(after),
            "of",
            len(key) - dropped,
        )


def cmd_packets(args: argparse.Namespace) -> None:
    """One judging item (PNG with the target in a red box, and the conversion of that part of the
    page) per flag, and as many controls: lines of the same pages with no flag. Flags and
    controls are shuffled together (seed 20261210) before they are numbered. The key of each
    set, saying which items are controls, is kept outside `/tmp/blind`."""
    replay = _replay_module()
    all_items = {it.key: it for it in items()}
    load_ledgers(args.out, list(all_items.values()))
    rows = json.loads((args.out / "flags.json").read_text())
    skipped: Counter[str] = Counter()
    course = [r for r in rows if r["set"] == "course"]
    why = {key: judgeable(key) for key in {r["page"] for r in course}}
    for key, reason in why.items():
        if reason:
            skipped[f"course files skipped: {reason}"] += 1
            skipped[f"course flags skipped: {reason}"] += sum(1 for r in course if r["page"] == key)
    sets = {
        "arxiv": [r for r in rows if r["set"] == "arxiv"],
        "course": [r for r in course if not why[r["page"]]],
    }
    runs: dict[tuple[str, int], Run] = {}

    def run_of(page: str, pn: int) -> Run:
        if (page, pn) not in runs:
            prep = all_items[page].prepared(pn, replay)
            assert prep is not None
            runs[(page, pn)] = Run(prep)
        return runs[(page, pn)]

    for group, flags in sets.items():
        if args.group and group != args.group:
            continue
        usable = []
        for r in flags:
            if r["box"] is None:
                skipped[f"{group} flags with no box"] += 1
            else:
                usable.append(r)
        # controls: lines of the pages that carry a flag, none of them flagged
        pool = []
        for page, pn in sorted({(r["page"], r["pn"]) for r in flags}):
            flagged = [r for r in flags if (r["page"], r["pn"]) == (page, pn) and r["box"]]
            for n, box in control_lines(run_of(page, pn), flagged):
                pool.append(
                    dict(set=group, page=page, pn=pn, kind=None, part=None, line=n, box=box)
                )
        picked = random.Random(SAMPLE_SEED).sample(pool, min(len(usable), len(pool)))
        entries: list[dict[str, Any]] = [{**r, "control": False} for r in usable] + [
            {**r, "control": True} for r in picked
        ]
        random.Random(SAMPLE_SEED).shuffle(entries)
        folder = PACKETS / group
        folder.mkdir(parents=True, exist_ok=True)
        for old in [*folder.glob("*.png"), *folder.glob("*.txt")]:
            old.unlink()
        key: dict[str, Any] = {}
        for i, r in enumerate(entries, 1):
            name = f"{i:03d}"
            it, run, box = all_items[r["page"]], run_of(r["page"], r["pn"]), r["box"]
            _base, rect = render_crop(it, r["pn"], run, box, folder / f"{name}.png")
            top, bottom = rect.y0, rect.y1
            text = (
                f"Original page excerpt: {name}.png (the content in the red box is the "
                "question).\nConversion of this part of the page:\n"
                f"{conversion_of(run, top, bottom)}\n"
            )
            (folder / f"{name}.txt").write_text(text, "utf-8")
            key[name] = {
                k: r.get(k)
                for k in ("control", "page", "pn", "kind", "part", "line", "box", "block", "span")
            }
        KEYS.mkdir(parents=True, exist_ok=True)
        (KEYS / f"key-{group}.json").write_text(json.dumps(key, indent=1))
        print(
            group,
            "flags",
            len(flags),
            "with a box",
            len(usable),
            "control pool",
            len(pool),
            "controls",
            len(picked),
            "items",
            len(key),
            "kinds",
            dict(Counter(v["kind"] for v in key.values() if not v["control"])),
        )
    print("skipped", dict(skipped))


# --------------------------------------------------------------------------- diagnosis

# The faults the judges found on controls and confirmed flags, grouped by what is missing. Items
# are judging-item numbers (the key says which line, page and kind each one is).
GROUPS: dict[str, dict[str, list[str]]] = {
    "a punctuation after inline maths": {
        "arxiv": ["012", "022", "036", "053", "080"],
        "course": ["004", "012"],
    },
    "b list or part labels": {"arxiv": ["063", "108"], "course": ["009", "011"]},
    "c subfigure labels and subcaptions": {
        "arxiv": ["008", "013", "014", "067", "069", "071", "072", "078", "079", "102"],
        "course": [],
    },
    "d near-duplicate line": {"arxiv": [], "course": ["010", "014"]},
    "e calligraphic to plain, bar lost": {
        "arxiv": ["009", "025", "043", "052", "060", "065", "098", "099"],
        "course": [],
    },
    "f control inside a figure": {"arxiv": ["005", "031", "035", "110"], "course": []},
}
STAGES = ("recorded answer", "parser", "build", "check reader", "packet excerpt")
PUNCT = ".,:;)"


def squash(s: str) -> str:
    """Lower case, markup, maths delimiters and white space removed: text to compare by."""
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\\[()\[\]]|\s+", "", s).lower()


def flatten(nodes: Any) -> str:
    """The text of parsed nodes, a block's `data-label` before its words."""
    out = []
    for node in nodes:
        if isinstance(node, str):
            out.append(node)
        else:
            out.append(node.attrs.get("data-label", ""))
            out.append(flatten(node.children))
    return " ".join(out)


def cover(stage: str, target: str, expect: int) -> int:
    """How many times `target` is in `stage` as at least 90% of its letters, up to `expect`
    (each found place is blanked before the next search)."""
    found = 0
    text = stage
    for _ in range(expect):
        m = difflib.SequenceMatcher(None, text, target, autojunk=False)
        blocks = [b for b in m.get_matching_blocks() if b.size]
        if sum(b.size for b in blocks) < 0.9 * len(target):
            break
        found += 1
        for b in blocks:
            text = text[: b.a] + "\x00" * b.size + text[b.a + b.size :]
    return found


def after_maths(text: str) -> int:
    """Pieces of a string where punctuation follows a formula straight away (`\\(x\\):`)."""
    return len(re.findall(r"(?:\\\)|\\\])\s*(?:<[^>]+>)*\s*[.,:;)]", text))


def cmd_diagnose(args: argparse.Namespace) -> None:
    """For every listed judged item, in which stage the faulty place is lost: the recorded
    answer, the parser, the build, the check's own reader (the packet's blocks) or the packet's
    choice of blocks. Counts and stage names only; no course text is printed."""

    replay = _replay_module()
    all_items = {it.key: it for it in items()}
    load_ledgers(args.out, list(all_items.values()))
    parts = dict(papers())
    raws: dict[str, dict[str, str]] = {}
    cache: dict[tuple[str, int], dict[str, Any]] = {}

    def views(page: str, pn: int) -> dict[str, Any]:
        if (page, pn) in cache:
            return cache[(page, pn)]
        it = all_items[page]
        body = it.sections[pn]
        raw = None
        if not it.course:
            part = parts[page.split(":")[1]]
            raws.setdefault(part, replay.recorded_answers(part))
            raw = raws[part].get(body.strip())
        prep = it.prepared(pn, replay)
        assert prep is not None
        answer = replay.parse(replay._TAG.sub("", _bridged(body, replay)), 2, Counter())
        try:
            built = built_html(it, pn, replay)
        except Exception as exc:
            print("build failed", type(exc).__name__)
            built = None
        cache[(page, pn)] = dict(
            raw=raw,
            arm=body,
            parsed=flatten(answer.nodes),
            built=built,
            blocks="\n".join(block_text(b) for b in prep.blocks),
            prep=prep,
            layer="".join(u.k for u in Run(prep).al.U).lower(),
        )
        return cache[(page, pn)]

    out: dict[str, Any] = {}
    for group, per in GROUPS.items():
        print(f"== {group}")
        for sset, names in per.items():
            if not names:
                continue
            key = json.loads((KEYS / f"key-{sset}.json").read_text())
            stages: Counter[str] = Counter()
            detail = {}
            for name in names:
                v = key[name]
                view = views(v["page"], v["pn"])
                packet = (PACKETS / sset / f"{name}.txt").read_text("utf-8")
                run = Run(view["prep"])
                line = "".join(u.k for u in run.al.U if u.g.line == v["line"]).lower()
                tl = re.sub(r"\s+", "", line)
                where = "no stage"
                counts: dict[str, Any] = {}
                if group.startswith("a "):
                    counts = {
                        "recorded answer": after_maths(view["raw"] or view["arm"]),
                        "arm": after_maths(view["arm"]),
                        "build": len(
                            re.findall(r"</math>(?:<[^>]+>)*\s*[.,:;)]", view["built"] or "")
                        ),
                        "check reader": sum(
                            1
                            for b in run.prep.blocks
                            for i, it_ in enumerate(b.items[:-1])
                            if isinstance(it_, Span)
                            and isinstance(b.items[i + 1], Word)
                            and b.items[i + 1].raw[:1] in PUNCT
                        ),
                    }
                    if counts["recorded answer"] == 0:
                        where = "recorded answer"
                    elif counts["build"] < counts["recorded answer"]:
                        where = "parser or build"
                    elif counts["check reader"] < counts["build"]:
                        where = "check reader"
                    else:
                        where = "kept everywhere"
                elif group.startswith("e "):
                    where = diagnose_style(view, v)
                    counts = {}
                else:
                    layer = view["layer"]
                    expect = max(1, layer.count(tl)) if len(tl) < 12 else 1
                    prev = [
                        "".join(u.k for u in run.al.U if u.g.line == n).lower()
                        for n in (v["line"] - 1,)
                    ]
                    if (
                        prev
                        and prev[0]
                        and difflib.SequenceMatcher(None, prev[0], line).ratio() > 0.9
                    ):
                        expect = max(expect, 2)
                    tl = squash(tl)
                    order = [
                        ("recorded answer", squash(view["raw"] or view["arm"])),
                        ("parser", squash(view["parsed"])),
                        ("build", squash(view["built"] or "")),
                        ("check reader", squash(view["blocks"])),
                        ("packet excerpt", squash(packet)),
                    ]
                    counts = {}
                    for stage, text in order:
                        counts[stage] = cover(text, tl, expect)
                    where = "kept everywhere"
                    for stage, _ in order:
                        if counts[stage] < expect:
                            where = stage
                            break
                    counts["expect"] = expect
                stages[where] += 1
                detail[name] = dict(stage=where, counts=counts)
            print(f"  {sset}: {len(names)} items; first stage that lacks it: {dict(stages)}")
            for name, d in detail.items():
                print(f"     {sset} {name}: {d['stage']} {d['counts']}")
            out[f"{group}|{sset}"] = detail
    (args.out / "diagnose.json").write_text(json.dumps(out, indent=1))


def diagnose_style(view: dict[str, Any], v: dict[str, Any]) -> str:
    """Letter style and bar: whether the recorded answer wrote the calligraphic letter or the
    bar at all (counts over the page), and whether the build keeps what the answer wrote."""
    raw = view["raw"] or view["arm"]
    cal_raw = len(re.findall(r"\\mathcal", raw))
    cal_built = len(
        re.findall(r'mathvariant="script"|[\U0001d49c-\U0001d4cf]', view["built"] or "")
    )
    bar_raw = len(re.findall(r"\\(?:overline|bar|widebar|overbar)\b", raw))
    bar_built = len(re.findall(r"<mover\b", view["built"] or ""))
    cal_blocks = len(re.findall(r"\\mathcal", view["blocks"]))
    print(
        f"     style item {v['kind']}: page has \\mathcal raw {cal_raw} blocks {cal_blocks} "
        f"built {cal_built}; bars raw {bar_raw} built {bar_built}"
    )
    if v["kind"] == "overline-mismatch":
        return "recorded answer" if bar_raw < bar_built or bar_raw == 0 else "parser or build"
    return "recorded answer" if cal_raw == 0 else ("build" if cal_built < cal_raw else "kept")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "cmd",
        choices=(
            "ledgers",
            "parity",
            "planted",
            "deletions",
            "real",
            "flags",
            "packets",
            "fixpackets",
            "verdicts",
            "diagnose",
        ),
    )
    ap.add_argument("--also", nargs="*", help="fixpackets: arXiv items to redraw as well")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--group", choices=("arxiv", "course"), help="packets: one set only")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.cmd == "ledgers":
        load_ledgers(args.out, items())
        return 0
    {
        "parity": cmd_parity,
        "planted": cmd_planted,
        "deletions": cmd_deletions,
        "real": cmd_real,
        "flags": cmd_flags,
        "packets": cmd_packets,
        "fixpackets": cmd_fixpackets,
        "verdicts": cmd_verdicts,
        "diagnose": cmd_diagnose,
    }[args.cmd](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
