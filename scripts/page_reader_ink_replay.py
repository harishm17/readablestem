"""Replay the ink omission check on pages the page reader read from their picture, at no cost.

    uv run --no-sync python scripts/page_reader_ink_replay.py
    uv run --no-sync python scripts/page_reader_ink_replay.py --pages PAGES.json --pdfs DIR

Each page's recorded reader answer is built as the product builds it (`page_reader_build.
build_page`, with the page's picture as the reader saw it), and the regions of ink that no block
accounts for (`page_reader_build.ink_omissions`, the image-page pass's own check) are printed
per page with their boxes in thousandths of the page (x0, y0, x1, y1), so the flags can be
held against the gold by hand: a flag on a known loss block is caught, any other is a false
flag. The bar for `page_reader_build.READER_INK_CHECK_REQUIRED` is at least 2 of the 3 known
loss blocks caught with at most 2 false flags on the 14 clean pages (OP-46 step 1).

The pages are the OP-46 step 1 set as its harness keeps them
(`briefs/wave-17/op46/common.py`): `pages.json` maps a key "f0005_p8" (file, page from 1) to
an entry whose "file" is the recorded reading (a JSON object with the answer's "text" and the
picture's "whole_px") and whose "split" says what the gold calls the page; the PDFs are
"<file>.pdf" in `--pdfs`. A page whose answer was cut off is closed as that harness closes it.
A page with a text layer is not checked by the product (the layer is what it is held
against), and is listed as such. Nothing is sent to a model.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import pymupdf

from readablestem.pipeline import image_page, page_reader, page_reader_build
from readablestem.pipeline.layout import access
from readablestem.pipeline.page_reader import ReaderPage
from readablestem.pipeline.page_reader_answer import AnswerRefused, parse_answer

OP46 = Path.home() / ".cache" / "readablestem" / "op46" / "pages.json"
CENSUS = Path.home() / ".cache" / "readablestem" / "course-census" / "files"


def answer_of(text: str):
    """The recorded answer, a cut-off one closed (as the OP-46 harness reads it)."""
    try:
        return parse_answer(text), False
    except AnswerRefused as refused:
        if refused.code != "unclosed":
            raise
        return parse_answer(text + "</page_html>"), True


def one(key: str, entry: dict, pdfs: Path) -> dict:
    found = re.fullmatch(r"(.+)_p(\d+)", key)
    if found is None:
        raise SystemExit(f"{key}: not a key of the form <file>_p<page>")
    pdf = (pdfs / f"{found.group(1)}.pdf").read_bytes()
    index = int(found.group(2)) - 1
    reading = json.loads(Path(entry["file"]).read_text("utf-8"))
    picture, png = page_reader.encode_picture(page_reader.picture_of(pdf, index))
    whole = tuple(reading.get("whole_px") or picture.size)
    layer = page_reader.layer_lines(access.page_blocks(pdf, index))
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        rect = doc[index].rect
    box = (float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
    answer, closed = answer_of(reading["text"])
    request = ReaderPage(
        None,  # type: ignore[arg-type]  # (the build reads the numbers, not the request)
        (int(whole[0]), int(whole[1])),
        len(layer),
        tuple(layer),
        whole_size=(int(whole[0]), int(whole[1])),
    )
    found_regions: list = []
    shared = image_page.omitted_regions

    def spy(boxes, ink, page=None):  # (what the product's own call returned)
        regions = shared(boxes, ink, page)
        found_regions.extend(regions)
        return regions

    image_page.omitted_regions = spy
    try:
        built = page_reader_build.build_page(
            index,
            [page_reader_build.Piece(answer, request, reading["text"])],
            box=box,
            png=png,
            model=None,
        )
    finally:
        image_page.omitted_regions = shared
    reader = built.record.reader if built is not None else {}
    return {
        "key": key,
        "split": entry.get("split"),
        "closed": closed,
        "layer_lines": len(layer),
        "picture_matches": list(picture.size) == list(whole),
        "blocks": built.record.blocks if built is not None else 0,
        "unjudged": bool(reader.get("ink_unjudged")),
        "regions": [
            {"box": [r.x0, r.y0, r.x1, r.y1], "cells": r.cells, "share": round(r.share, 3)}
            for r in found_regions
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--pages", type=Path, default=OP46, help="the page set's pages.json")
    parser.add_argument("--pdfs", type=Path, default=CENSUS, help="the folder of its PDFs")
    parser.add_argument("--json", type=Path, help="also write the results here")
    args = parser.parse_args(argv)
    pages = json.loads(args.pages.read_text("utf-8"))
    results = [one(key, pages[key], args.pdfs) for key in sorted(pages)]
    for r in results:
        state = (
            f"not checked: a text layer of {r['layer_lines']} lines"
            if r["layer_lines"]
            else "not judged: a block has no box"
            if r["unjudged"]
            else f"{len(r['regions'])} flag(s)"
        )
        extra = " (answer was cut off)" if r["closed"] else ""
        extra += "" if r["picture_matches"] else " (picture size differs from the recording)"
        print(f"{r['key']:14} split={r['split']!s:8} blocks={r['blocks']:3}  {state}{extra}")
        for region in r["regions"]:
            x0, y0, x1, y1 = region["box"]
            print(
                f"    region x0={x0:4} y0={y0:4} x1={x1:4} y1={y1:4}"
                f"  cells={region['cells']:4} share={region['share']}"
            )
    judged = [r for r in results if not r["layer_lines"] and not r["unjudged"]]
    print(
        f"pages {len(results)}, judged {len(judged)}, flagged "
        f"{sum(bool(r['regions']) for r in judged)}, flags {sum(len(r['regions']) for r in judged)}"
    )
    if args.json is not None:
        args.json.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
