"""Draft 3's recorded page-reader answers, replayed through today's parser and build ($0).

    env -u ANTHROPIC_API_KEY .venv/bin/python scripts/arxiv_replay.py replay \\
        --out OUT --arm NAME [--bridge 0|1|2|3] [--only PAPER]
    env -u ANTHROPIC_API_KEY .venv/bin/python scripts/arxiv_replay.py score \\
        --scorer PROTO_DIR --arm NAME [--where OUT] [--json-dir DIR] [--audit-dir DIR] [--modes ...]

Draft 3's reader (the experiment branch `t3/near-perfect-conversion-accuracy`, frozen arm `v2c`
on the realworld `dev` part) recorded each model answer under `runs/dev/v2-answers/`, keyed by a
hash of the request. This script takes the frozen arm's own HTML (one `<section data-page>` per
page), finds the recorded answer each page came from, runs that answer through
`page_reader_answer.parse_answer` and `page_reader_build.build_page` as a v7 answer goes, renders
the page's elements with `assemble.render_html`, and writes an arm folder the experiment's own
scorer (`score_arm.py`, `PROTO_DIR/scripts/v2`) reads like any other arm. No model is called: the
equation step, the heading step and the figure close-up calls of the live pass are not run, so
what the replay shows is what the parser and the builder do with the answer.

The bridge (this file only, never the product) turns a draft-3 answer into the shape `parse_answer`
takes:
- level 0, the format only: the answer's fenced HTML fragment goes inside `<page_html>`, and an
  empty `<page_report>{}</page_report>` follows (draft 3 had no report);
- level 1 adds the tags v7's vocabulary lacks, written as `span` (the words stay; `i` and `b`
  are written as `em` and `strong`), so a page is not refused for them;
- level 2 adds the words draft 3 wrote between blocks (a line of maths on its own, outside any
  `<p>`), which v7 has no place for: each run of them is written as a `<p>`; and the
  `\\tag{n}` draft 3 wrote inside maths, which v7's list of LaTeX commands refuses, is taken out
  of the maths (v7 writes the number in `data-label`; the number is not carried here);
- level 3 is an ablation, not a bridge: the figure and table elements are also written as plain
  blocks (`LIFTED`), to measure what the product's figure and table forms cost the score.
Draft 3's own `numbers_out` post-processing is not applied.

Terminal output and the files written hold counts, names and scores only: no page text.
"""

from __future__ import annotations

import argparse
import html
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf

ROOT = Path.home() / ".cache" / "readablestem" / "realworld"
PART = "dev"
FROZEN_ARM = "v2c-sonnet-med"
MODEL = "claude-sonnet-5-5"
SECTION = re.compile(r'<section data-page="(\d+)">\n(.*?)\n</section>', re.S)

# --------------------------------------------------------------- draft 3's own post-processing
# (the experiment's `numbers_out` as the frozen arm's HTML holds it, so a frozen page can be
# matched to its answer: a displayed equation's `\\tag{n}` moved out to a label after it. The
# branch's last commit also escapes `<` `>` in maths and writes pasted Unicode as LaTeX; the arm
# was made before those, and its 114 pages match their answers only without them.)

_DISPLAY = re.compile(r"\\\[(.+?)\\\]", re.S)
_TAG = re.compile(r"\\tag\*?\{([^{}]*)\}")


def fenced(text: str) -> str:
    found = re.findall(r"```(?:html)?[ \t]*\n(.*?)```", text, flags=re.S | re.I)
    if found:
        return max(found, key=len)
    m = re.search(r"```(?:html)?[ \t]*\n(.*)$", text, flags=re.S | re.I)
    return m.group(1) if m else text


def numbers_out(fragment: str) -> str:
    def move(m: re.Match[str]) -> str:
        tags = _TAG.findall(m.group(1))
        if not tags:
            return m.group(0)
        body = _TAG.sub("", m.group(1)).rstrip()
        label = "".join(f' <span class="eq-number">({t})</span>' for t in tags)
        return f"\\[{body}\\]{label}"

    return _DISPLAY.sub(move, fragment)


def recorded_answers(part: str = PART) -> dict[str, str]:
    """The frozen page fragment each recorded answer made -> that answer's text."""
    found: dict[str, str] = {}
    for path in sorted((ROOT / "runs" / part / "v2-answers").glob("*.json")):
        text = json.loads(path.read_text("utf-8"))["text"]
        found.setdefault(numbers_out(fenced(text)).strip(), text)
    return found


# ------------------------------------------------------------------------------ the bridge


def vocabulary_tags() -> frozenset[str]:
    from readablestem.pipeline.page_reader import VOCABULARY

    return VOCABULARY.elements | VOCABULARY.unwrapped


# Level 3 (an ablation, not a bridge): what a figure and a table hold is written as plain blocks,
# so the maths in them is in the page's words and not in a figure's description or a cell.
LIFTED = {
    "figure": "div",
    "figcaption": "p",
    "caption": "p",
    "table": "div",
    "thead": "div",
    "tbody": "div",
    "tr": "p",
    "th": "span",
    "td": "span",
}


def parse(bridged: str, level: int, bare: Counter[str]) -> Any:
    """`parse_answer(bridged)`; from level 2 the words between blocks (which the parser drops
    and counts in `Answer.outside_chars`) are read as a `<p>` each, and counted in `bare`."""
    from readablestem.pipeline import page_reader_answer as pra

    if level < 2:
        return pra.parse_answer(bridged)
    original = pra._Tree.read

    def read(self: Any, html: str) -> list[Any]:
        self.feed(html)
        self.close()
        for at, child in enumerate(self._root.children):
            if isinstance(child, str) and child.strip():
                bare["runs"] += 1
                bare["chars"] += len(child.strip())
                self._root.children[at] = pra.Node("p", children=[child])
        return [c for c in self._root.children if isinstance(c, pra.Node)]

    pra._Tree.read = read  # ty: ignore[invalid-assignment]
    try:
        return pra.parse_answer(bridged)
    finally:
        pra._Tree.read = original  # ty: ignore[invalid-assignment]


def bridge(text: str, level: int, tags: Counter[str]) -> str:
    """A draft-3 answer in the shape `parse_answer` takes (see the module's words)."""
    fragment = fenced(text)
    known = vocabulary_tags()

    def rename(m: re.Match[str]) -> str:
        name = m.group(2).lower()
        if level == 3 and name in LIFTED:
            return f"<{m.group(1)}{LIFTED[name]}"
        if name in known or name in {"page_html", "page_report"}:
            return m.group(0)
        tags[name] += 1
        if level == 0:
            return m.group(0)
        into = {"i": "em", "b": "strong"}.get(name, "span")
        return f"<{m.group(1)}{into}"

    # (the tag's name only: its attributes and its text are not touched)
    fragment = re.sub(r"<(/?)([A-Za-z][A-Za-z0-9]*)", rename, fragment)
    return f"<page_html>{fragment}</page_html><page_report>{{}}</page_report>"


# --------------------------------------------------------------------------------- replay


def replay_paper(
    paper: str, sections: list[tuple[int, str]], answers: dict[str, str], level: int
) -> tuple[str, dict[str, Any]]:
    from readablestem.pipeline import assemble, page_reader, page_reader_build
    from readablestem.pipeline.page_reader_answer import AnswerRefused

    pdf = (ROOT / "gold" / PART / "pdfs" / f"{paper}.pdf").read_bytes()
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    stats: Counter[str] = Counter()
    sections_out: list[str] = []
    seen: Counter[str] = Counter()
    pages: dict[int, dict[str, Any]] = {}
    for number, fragment in sections:
        stats["pages"] += 1
        text = answers.get(fragment.strip())
        pages[number] = row = {}
        if text is None:
            stats["unmatched"] += 1
            sections_out.append(f'<section data-page="{number}">\n\n</section>')
            continue
        tags: Counter[str] = Counter()
        bare: Counter[str] = Counter()
        bridged = bridge(text, level, tags)
        if level >= 2:  # (v7 writes an equation's number in `data-label`, not in its maths)
            bridged, removed = _TAG.subn("", bridged)
            bare["tags_removed"] += removed
        stats["pages_outside_tags"] += bool(tags)
        row["tags"] = dict(tags)
        for name, count in tags.items():
            seen[f"tag:{name}"] += count
        try:
            answer = parse(bridged, level, bare)
        except AnswerRefused as refused:
            stats[f"refused:{refused.code}"] += 1
            row["refused"] = refused.code
            sections_out.append(f'<section data-page="{number}">\n\n</section>')
            continue
        for key, count in answer.dropped.items():
            seen[f"dropped:{key}"] += count
        for key, count in answer.unwrapped.items():
            seen[f"unwrapped:{key}"] += count
        row["outside_chars"] = answer.outside_chars
        row["bare"] = dict(bare)
        for key, count in bare.items():
            seen[f"bare:{key}"] += count
        seen["outside_chars"] += answer.outside_chars
        row["dropped"] = dict(answer.dropped)
        row["unwrapped"] = dict(answer.unwrapped)
        index = number - 1
        read = page_reader.build_request(pdf, index, model=MODEL)
        rect = doc[index].rect
        piece = page_reader_build.Piece(answer, read, bridged)
        built = page_reader_build.build_page(
            index,
            [piece],
            box=(rect.x0, rect.y0, rect.x1, rect.y1),
            png=read.request.images[0],
            model=MODEL,
        )
        if built is None:
            stats["built_nothing"] += 1
            row["built_nothing"] = True
            sections_out.append(f'<section data-page="{number}">\n\n</section>')
            continue
        for key, count in (built.record.reader or {}).items():
            seen[f"build:{key}"] += count
        row["build"] = dict(built.record.reader or {})
        page_html = assemble.render_html(
            title=paper,
            lang="en",
            elements=built.elements,
            fixes=list(built.fixes.values()),
            crops={},
        )
        found = re.search(r"<main[^>]*>(.*)</main>", page_html, re.S)
        # (the scorer cuts a page at the first `</section>`: the page's own sections are divs)
        body = re.sub(r"<(/?)section\b", r"<\1div", found.group(1) if found else page_html)
        sections_out.append(f'<section data-page="{number}">\n{body}\n</section>')
        stats["built"] += 1
    document = (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><title>'
        f"{html.escape(paper)}</title></head><body>\n"
        + "\n".join(sections_out)
        + "\n</body></html>\n"
    )
    return document, {"stats": dict(stats), "seen": dict(seen), "pages": pages}


def cmd_replay(args: argparse.Namespace) -> int:
    answers = recorded_answers()
    frozen = ROOT / "runs" / PART / "chat" / "systems" / FROZEN_ARM
    arm = args.out / "chat" / "systems" / args.arm
    arm.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {"bridge": args.bridge, "papers": {}}
    for meta_path in sorted(frozen.glob("arxiv__*.run1.json")):
        meta = json.loads(meta_path.read_text("utf-8"))
        stem = meta_path.name.removesuffix(".json")
        paper = meta["section"].split("/", 1)[1]
        if args.only and paper not in args.only:
            continue
        sections = [
            (int(n), body)
            for n, body in SECTION.findall((frozen / f"{stem}.html").read_text("utf-8"))
        ]
        document, found = replay_paper(paper, sections, answers, args.bridge)
        (arm / f"{stem}.html").write_text(document, encoding="utf-8")
        meta.update(arm=args.arm, cost_usd=0.0, checks=[])
        (arm / f"{stem}.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
        report["papers"][paper] = found
        print(paper, found["stats"], flush=True)
    (args.out / f"replay-{args.arm}.json").write_text(
        json.dumps(report, indent=1), encoding="utf-8"
    )
    return 0


# ---------------------------------------------------------------------------------- score


def cmd_score(args: argparse.Namespace) -> int:
    """The experiment's scorer, unchanged, on an arm: registered, paged, tolerant and printed.
    One thing is different: the scorer reads each paper's LaTeX source (`realworld/papers/`) to
    know which non-ASCII characters a pdfTeX paper declares; that folder is not read here, so no
    paper's gold is adjusted that way. The frozen arm is scored the same way."""
    sys.path.insert(0, str(args.scorer / "scripts" / "v2"))
    spec = importlib.util.spec_from_file_location(
        "score_arm", args.scorer / "scripts" / "v2" / "score_arm.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["score_arm"] = module
    spec.loader.exec_module(module)
    module._pdftex_drops = lambda arxiv_id: None  # (see above)
    flags = {
        "registered": [],
        "paged": ["--paged"],
        "tolerant": ["--paged", "--tolerant"],
        "printed": ["--paged", "--printed"],
    }
    status = 0
    for mode in args.modes:
        argv = ["score_arm", "--part", PART, "--arm", args.arm, *flags[mode]]
        if args.where:
            argv += ["--where", str(args.where)]
        if args.json_dir:
            argv += ["--json", str(args.json_dir / f"{args.arm}.{mode}.json")]
        if args.audit_dir:
            argv += ["--audit", str(args.audit_dir / f"{args.arm}.{mode}.audit.jsonl")]
        sys.argv = argv
        print(f"## {args.arm} {mode}", flush=True)
        status |= int(module.main())
    return status


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    rp = sub.add_parser("replay")
    rp.add_argument("--out", type=Path, required=True)
    rp.add_argument("--arm", default="s1d2-replay")
    rp.add_argument("--bridge", type=int, choices=(0, 1, 2, 3), default=2)
    rp.add_argument("--only", action="append", default=[], help="a paper id (repeatable)")
    sp = sub.add_parser("score")
    sp.add_argument("--scorer", type=Path, required=True)
    sp.add_argument("--arm", required=True)
    sp.add_argument("--where", type=Path)
    sp.add_argument("--json-dir", type=Path)
    sp.add_argument("--audit-dir", type=Path, help="every gold equation's verdict, per mode")
    sp.add_argument(
        "--modes",
        type=lambda v: v.split(","),
        default=["registered", "paged", "tolerant", "printed"],
    )
    for p in (rp,):
        p.add_argument("--scorer", type=Path)
    args = ap.parse_args()
    return cmd_replay(args) if args.cmd == "replay" else cmd_score(args)


if __name__ == "__main__":
    raise SystemExit(main())
