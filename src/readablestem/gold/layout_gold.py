"""Reading-order gold sets: the files a set is made of, its registry, and the page margins.

A set of documents is a folder outside the repository (`files/<id>.pdf`, `gold/<id>.json`)
with a registry of hashes in the repository (`data/gold/layout/<set>.json`, checked by
`verify_set`): the text of someone else's document is never committed. A gold file lists a
document's pages and, per page, its blocks in the source's reading order, each with its
`role` (heading, body, list, caption or footnote), its `text` (the PDF's own text of its lines)
and `mtext` (the same with every token that is not a source word replaced by `zqzq`, which the
scorer skips). `eval/order.py` scores a reader's output against these pages, and counts an
element that reads one of the page's `margin_lines` and holds no word of a gold block.

The builders that made the gold from a paper's LaTeXML or an OpenStax section, and the
commands that drew, registered and sampled a set, were removed (in git at bfe933e8).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf

from readablestem.pipeline import glyph_boxes

Line = dict[str, Any]


def margin_lines(page: pymupdf.Page) -> list[str]:
    """The lines printed in a page's top and bottom margins, and the lines set at an angle
    at one of its edges: where running heads, page numbers and stamps stand. (A line set at
    an angle inside the page is a drawing's label.) `eval/order.py` counts an element that
    reads one of them and holds no word of a gold block."""
    lines, stamps, (width, height) = pdf_lines(page)

    def at_an_edge(box: tuple[float, float, float, float]) -> bool:
        across = box[2] < 0.07 * width or box[0] > 0.93 * width
        return across or box[3] < 0.07 * height or box[1] > 0.94 * height

    in_bands = [line["text"] for line in lines if line.get("zone")]
    return in_bands + [stamp["text"] for stamp in stamps if at_an_edge(stamp["box"])]


def pdf_lines(page: pymupdf.Page) -> tuple[list[Line], list[Line], tuple[float, float]]:
    """The page's text lines as PyMuPDF reports them, the lines set at an angle (stamps), and
    the page's size. No reading order is taken from this."""
    height, width = page.rect.height, page.rect.width
    lines: list[Line] = []
    stamps: list[Line] = []
    flags = pymupdf.TEXT_PRESERVE_LIGATURES | pymupdf.TEXT_PRESERVE_WHITESPACE
    for block in glyph_boxes.dict_blocks(page, flags=flags):  # the boxes layout reads
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            text = "".join(span["text"] for span in line["spans"])
            if not text.strip():
                continue
            box = tuple(line["bbox"])
            across, _down = line.get("dir", (1, 0))
            size = max((s["size"] for s in line["spans"] if s["text"].strip()), default=10.0)
            record: Line = dict(box=box, text=" ".join(text.split()), size=size)
            if abs(across) < 0.95:
                stamps.append(record)
                continue
            if box[3] < 0.07 * height:
                record["zone"] = "top"
            elif box[1] > 0.94 * height:
                record["zone"] = "bottom"
            else:
                record["zone"] = None
            lines.append(record)
    return lines, stamps, (width, height)


# ---------------------------------------------------------------------- a set and its registry


def canonical(gold: dict[str, Any]) -> bytes:
    """The bytes a gold file's hash is taken of."""
    return json.dumps(gold, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def documents(root: Path) -> Iterator[tuple[str, Path, dict[str, Any]]]:
    """A set folder's documents: id, PDF and gold, in id order."""
    for path in sorted((root / "gold").glob("*.json")):
        gold = json.loads(path.read_text(encoding="utf-8"))
        yield gold["id"], root / "files" / f"{gold['id']}.pdf", gold


def verify_set(root: Path, registry: dict[str, Any]) -> list[str]:
    """What differs between a set folder and its registry; empty when nothing does."""
    problems = []
    found = {doc_id: (pdf, gold) for doc_id, pdf, gold in documents(root)}
    listed = {row["id"]: row for row in registry["documents"]}
    for doc_id in sorted(set(found) - set(listed)):
        problems.append(f"{doc_id}: in the folder, not in the registry")
    for doc_id, row in listed.items():
        if doc_id not in found:
            problems.append(f"{doc_id}: no gold file")
            continue
        pdf, gold = found[doc_id]
        if sha256(canonical(gold)) != row["gold_sha256"]:
            problems.append(f"{doc_id}: the gold differs from the registered gold")
        if not pdf.is_file():
            problems.append(f"{doc_id}: no PDF")
        elif sha256(pdf.read_bytes()) != row["pdf_sha256"]:
            problems.append(f"{doc_id}: the PDF differs from the registered PDF")
    return problems
