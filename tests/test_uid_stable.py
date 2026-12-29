"""Stable element ids (`core.uid`, WS9.1) through the pipeline's public entry.

Generated three-page PDFs go through `convert_pdf` with a page reader's made-up answers: the
same file twice gives the same uids, and a small change to one element (a paragraph added, one
paragraph's words changed, one of two identical equations removed) changes the uids of that
element only, while the positional ids after it on its page move.
"""

from __future__ import annotations

import re

import pymupdf
import pytest

from readablestem.config import Settings
from readablestem.core import uid
from readablestem.core.types import DocumentResult, Element, Kind
from readablestem.pipeline.run import convert_pdf
from steps_support import reader_client


def convert(
    *, added: bool = False, edited: bool = False, one_equation: bool = False
) -> DocumentResult:
    """Three pages, each a heading, three paragraphs, two identical display equations and a
    captioned figure. `added`: a paragraph more at the top of page 3. `edited`: one word of
    page 2's middle paragraph changed. `one_equation`: page 1's second equation left out."""
    doc = pymupdf.open()
    pages: list[str] = []
    for number in range(3):
        page = doc.new_page(width=612, height=792)
        heading = f"Section {number + 1} Motion"
        page.insert_text((72, 80), heading, fontsize=18, fontname="hebo")
        paragraphs = [f"Paragraph {i} on page {number + 1} is about the cart." for i in range(3)]
        if added and number == 2:
            paragraphs.insert(0, "A new paragraph says the track is level.")
        if edited and number == 1:
            paragraphs[1] = paragraphs[1].replace("cart", "trolley")
        read, y = [f"<h1>{heading}</h1>"], 120
        for words in paragraphs:
            page.insert_text((72, y), words, fontsize=11)
            read.append(f"<p>{words}</p>")
            y += 30
        for _ in range(1 if one_equation and number == 0 else 2):
            read.append(r"<p>\[v = \frac{d}{t}\]</p>")
        page.draw_rect(pymupdf.Rect(150, y, 350, y + 100), color=(0, 0, 1), fill=(0.8, 0.8, 1))
        # (in the pixels of the picture the reader is shown, 1688 wide)
        box = ",".join(str(round(v * 1688 / 612)) for v in (150, y, 350, y + 100))
        read.append(
            f'<figure data-role="diagram" data-src="box:{box}"><p class="summary">A cart.</p>'
            f"<figcaption>Figure {number + 1} A cart.</figcaption></figure>"
        )
        pages.append("".join(read))
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    client = reader_client(*pages)
    return convert_pdf(doc.tobytes(), settings=settings, client=client, concurrency=1).result


def uids(result: DocumentResult) -> dict[str, Element]:
    found = uid.assign(result)
    return {found.by_id[e.id]: e for e in result.elements}


@pytest.fixture(scope="module")
def base() -> DocumentResult:
    return convert()


def test_the_same_file_twice_gives_the_same_uids_and_no_text_in_them(base):
    again = convert()
    assert [e.id for e in again.elements] == [e.id for e in base.elements]
    first, second = uids(base), uids(again)
    assert list(first) == list(second)
    assert len(first) == len(base.elements)  # one uid per element, never shared
    assert all(re.fullmatch(r"u1-[0-9a-f]{16}", u) for u in first)
    # Identical items on one page (the two equations) still get two uids.
    equations = [u for u, e in first.items() if e.kind is Kind.EQUATION and e.page == 0]
    assert len(equations) == 2


@pytest.mark.parametrize(
    ("variant", "gone", "new", "renamed_page"),
    [
        # A paragraph added at the top of page 3: one new uid; every positional id after it
        # on page 3 moves.
        ({"added": True}, 0, 1, 2),
        # One word of a paragraph on page 2: its uid changes, nothing else does.
        ({"edited": True}, 1, 1, None),
        # The second of page 1's two identical equations removed: only its uid goes, and
        # the figure after it, renamed by position, keeps its uid.
        ({"one_equation": True}, 1, 0, 0),
    ],
    ids=["paragraph added", "words changed", "equal equation removed"],
)
def test_a_change_to_one_element_changes_only_its_uid(base, variant, gone, new, renamed_page):
    before, after = uids(base), uids(convert(**variant))
    assert len(set(before) - set(after)) == gone
    assert len(set(after) - set(before)) == new
    kept = set(before) & set(after)
    assert len(kept) == len(before) - gone
    for u in kept:
        assert after[u].kind is before[u].kind and after[u].page == before[u].page
    moved = {before[u].page for u in kept if before[u].id != after[u].id}
    assert moved == (set() if renamed_page is None else {renamed_page})
