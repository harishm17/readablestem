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


def _nodes(body: str, replay: Any, tags: Counter[str]) -> list[Any]:
    """A recorded page fragment as the product's answer nodes (the replay's bridge, level 2)."""
    known = replay.vocabulary_tags()

    def rename(m: re.Match[str]) -> str:
        name = m.group(2).lower()
        if name in known or name in {"page_html", "page_report"}:
            return m.group(0)
        tags[name] += 1
        return f"<{m.group(1)}{ {'i': 'em', 'b': 'strong'}.get(name, 'span') }"

    fragment = re.sub(r"<(/?)([A-Za-z][A-Za-z0-9]*)", rename, body)
    return replay.parse(
        f"<page_html>{fragment}</page_html><page_report>{{}}</page_report>", 2, Counter()
    ).nodes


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
        nodes = _nodes(self.sections[pn], replay, Counter())
        return prepare(page, [Reading(nodes)], self.lost.get(pn - 1))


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


def committable(key: str) -> bool:
    """A census or corpus file whose pages may go into a judging item: a manifest entry that
    may be committed. A census file has no manifest entry, so it is not."""
    from readablestem.eval.corpus import load_manifest

    entry = load_manifest().get(key.split(":")[1])
    return bool(entry and entry.may_commit)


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
    return " ".join(it.raw if isinstance(it, Word) else f"${it.tex}$" for it in b.items)


def cmd_packets(args: argparse.Namespace) -> None:
    """One judging item (PNG crop + text, no flag kind) per flag of the arXiv set and per flag
    of a seeded sample of the committable course pages; the key of each set is kept outside."""
    import pymupdf

    replay = _replay_module()
    all_items = {it.key: it for it in items()}
    load_ledgers(args.out, list(all_items.values()))
    rows = json.loads((args.out / "flags.json").read_text())
    skipped: Counter[str] = Counter()
    chosen: dict[str, list[dict[str, Any]]] = {"arxiv": [], "course": []}
    chosen["arxiv"] = [r for r in rows if r["set"] == "arxiv"]
    course = [r for r in rows if r["set"] == "course"]
    ok = {key for key in {r["page"] for r in course} if committable(key)}
    skipped["course flags on files that may not be committed"] = sum(
        1 for r in course if r["page"] not in ok
    )
    skipped["course files that may not be committed"] = len(
        {r["page"] for r in course if r["page"] not in ok}
    )
    pool = [r for r in course if r["page"] in ok]
    chosen["course"] = random.Random(SAMPLE_SEED).sample(pool, min(SAMPLE_MAX, len(pool)))
    print("course flags", len(course), "committable pool", len(pool), dict(skipped))
    for group, flags in chosen.items():
        folder = PACKETS / group
        folder.mkdir(parents=True, exist_ok=True)
        key: dict[str, Any] = {}
        runs: dict[tuple[str, int], tuple[Run, Any]] = {}
        for i, r in enumerate(flags, 1):
            it = all_items[r["page"]]
            if (r["page"], r["pn"]) not in runs:
                prep = it.prepared(r["pn"], replay)
                assert prep is not None
                runs[(r["page"], r["pn"])] = (Run(prep), None)
            run = runs[(r["page"], r["pn"])][0]
            al = run.al
            box = r["box"]
            if box is None:
                skipped[f"{group} flags with no box"] += 1
                continue
            # the lines of the page that overlap the flagged box sideways: two above, two below
            ext: dict[int, list[float]] = {}
            for u in al.U:
                e = ext.setdefault(u.g.line, [*u.g.box])
                e[0], e[1] = min(e[0], u.g.box[0]), min(e[1], u.g.box[1])
                e[2], e[3] = max(e[2], u.g.box[2]), max(e[3], u.g.box[3])
            side = [e for e in ext.values() if e[0] < box[2] and e[2] > box[0]]
            above = sorted((e for e in side if e[3] <= box[1] + 1), key=lambda e: e[3])[-2:]
            below = sorted((e for e in side if e[1] >= box[3] - 1), key=lambda e: e[1])[:2]
            top = min([box[1], *[e[1] for e in above]]) - 1
            bottom = max([box[3], *[e[3] for e in below]]) + 1
            doc = pymupdf.open(stream=it.pdf, filetype="pdf")
            page = doc[r["pn"] - 1]
            rect = pymupdf.Rect(0, max(0, top), page.rect.width, min(page.rect.height, bottom))
            name = f"{i:03d}"
            page.get_pixmap(dpi=200, clip=rect).save(folder / f"{name}.png")
            # the blocks that hold the flagged place, and those of the lines around it
            claimed = al.pg.claimed
            by_id = {b.id: b for b in al.blocks}
            here: list[str] = []
            near: list[str] = []
            for ui, u in enumerate(al.U):
                bid = claimed[ui]
                if bid is None or bid not in by_id:
                    continue
                gb = u.g.box
                if gb[3] < rect.y0 or gb[1] > rect.y1:
                    continue
                inside = gb[1] >= box[1] - 1 and gb[3] <= box[3] + 1
                target = here if inside else near
                if bid not in target:
                    target.append(bid)
            if r["block"] and r["block"] in by_id and r["block"] not in here:
                here.append(r["block"])
            near = [b for b in near if b not in here]
            if r["kind"] == "omitted" and not r["block"]:
                held = "(no block holds this line)"
                here = []
            else:
                held = "\n".join(block_text(by_id[b]) for b in here) or "(no block holds this line)"
            text = f"Original page excerpt: {name}.png.\nConversion at this place: {held}\n"
            if near:
                text += "Conversion of the lines around it:\n" + "\n".join(
                    block_text(by_id[b]) for b in near
                )
                text += "\n"
            (folder / f"{name}.txt").write_text(text, "utf-8")
            key[name] = {
                k: r[k] for k in ("page", "pn", "kind", "part", "line", "box", "block", "span")
            }
        KEYS.mkdir(parents=True, exist_ok=True)
        (KEYS / f"key-{group}.json").write_text(json.dumps(key, indent=1))
        print(group, "items", len(key), "kinds", dict(Counter(v["kind"] for v in key.values())))
    print("skipped", dict(skipped))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "cmd", choices=("ledgers", "parity", "planted", "deletions", "real", "flags", "packets")
    )
    ap.add_argument("--out", type=Path, required=True)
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
    }[args.cmd](args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
