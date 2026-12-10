"""The transcriber's note (`Element.notes`, `TableCell.notes`): words the page reader wrote
about the page, kept apart from the element's text, written in the student's page in their own
two-ended form wherever the block they belong to stands, spoken by Listen, and still anchored
after a reviewer edits the words around them. A note of kind "slip" is for the reviewer and not
in the student's page."""

from __future__ import annotations

from readablestem.core.types import (
    Element,
    Fix,
    Kind,
    Note,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline import text_words
from readablestem.pipeline.assemble import render_html
from readablestem.web import listen


def element(id_: str, kind: Kind, order: int, **fields: object) -> Element:
    return Element(id=id_, kind=kind, page=0, bbox=(0, 0, 1, 1), order=order, **fields)  # ty: ignore[invalid-argument-type]


def note(text: str, at: int = 0, kind: str = "look") -> Note:
    return Note(at=at, text=text, kind=kind)  # ty: ignore[invalid-argument-type]


def build() -> tuple[str, list[Element]]:
    cell = TableCell(row=0, col=0, text="cell words", notes=[note("cell look", at=4)])
    grid = TableGrid(rows=1, cols=1, cells=[cell])
    elements = [
        element("h", Kind.HEADING, 0, text="Heading words", heading_level=1,
                notes=[note("heading look")]),
        element("p", Kind.PARAGRAPH, 1, text="First second",
                notes=[note("paragraph look", at=5), note("slip only", at=0, kind="slip")]),
        element("c", Kind.PARAGRAPH, 2, text="x = 1", preformatted=True, code_kind="program",
                notes=[note("code look")]),
        element("t", Kind.TABLE, 3),
    ]  # fmt: skip
    fixes = [
        Fix(element_id="t", kind=Kind.TABLE, status=Status.ACCEPTED, table=TableFix(grid=grid))
    ]
    html = render_html(title="Notes", lang="en", elements=elements, fixes=fixes, crops={})
    return html, elements


def test_a_note_is_written_in_its_own_form_for_each_block_and_spoken_but_a_slip_is_not():
    html, elements = build()
    for words in ("heading look", "paragraph look", "code look", "cell look"):
        assert f"Transcriber's note: {words} end note" in html
    assert "slip only" not in html  # for the reviewer (`web.reading_chips.slip_notes`)
    assert "Heading words Heading" not in html
    said = " ".join(i.say for i in listen.build_transcript(html))
    assert "Transcriber's note: paragraph look end note" in said
    assert "Transcriber's note: cell look end note" in said
    # The note is not in the element's words, so no check that compares them sees it.
    assert all("look" not in (e.text or "") for e in elements)
    # An edit of the words around its anchor keeps it, at the same place in the words.
    paragraph = elements[1]
    update, dropped = text_words.remap_spans("First second", "Well First second", paragraph)
    assert not dropped
    assert [(n.text, n.at) for n in update["notes"] if n.kind == "look"] == [("paragraph look", 10)]
