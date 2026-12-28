"""The transcriber's note (`Element.notes`, `TableCell.notes`): words the page reader wrote
about the page, kept apart from the element's text, written in the student's page in their own
two-ended form wherever the block they belong to stands, spoken by Listen, and still anchored
after a reviewer edits the words around them. A note of kind "slip" is for the reviewer and not
in the student's page."""

from __future__ import annotations

import re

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
from readablestem.pipeline import page_reader_build, text_words
from readablestem.pipeline.assemble import render_html
from readablestem.pipeline.page_reader_answer import parse_answer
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


def test_a_note_in_the_pages_language_is_not_read_out_as_english():
    """What the model writes about a page that is not English is in either language: each part
    says which it is."""
    words = "Berechnen Sie die Arbeit, die das Gas beim Ausdehnen verrichtet, und geben Sie sie an."
    elements = [
        element("p", Kind.PARAGRAPH, 0, text=words, notes=[note("Das Wort ist durchgestrichen.")]),
        element("q", Kind.PARAGRAPH, 1, text=words, notes=[note("The word is crossed out.")]),
    ]
    ball = element("n", Kind.PARAGRAPH, 0, text=words, notes=[note("En ball faller fra et tårn.")])
    norwegian = render_html(title="Ark", lang="nb-NO", elements=[ball], fixes=[], crops={})
    assert not re.search(r'lang="en"[^>]*>[^<]*En ball', norwegian)
    html = render_html(title="Blatt", lang="de", elements=elements, fixes=[], crops={})
    spoken = re.findall(r'lang="en"[^>]*>([^<]*(?:word is|Wort ist)[^<]*)', html)
    assert spoken == ["Transcriber's note: The word is crossed out. end note"]
    assert "Das Wort ist durchgestrichen." in html
    # Listen speaks English itself, so its own words are no change of language.
    said = [i.say for i in listen.build_transcript(html)]
    assert any("Das Wort ist durchgestrichen. end note" in s for s in said)
    assert not any("Language changes" in s for s in said)


def test_a_note_on_a_box_stands_apart_and_says_no_more_than_the_page():
    tn = '<p><span class="tn" data-kind="look">{}</span></p>'.format
    answer = parse_answer(
        "<page_html><ul><li>First goal</li>"
        + tn("An empty line for the date.")
        + "<li>Second goal</li></ul>"
        + tn("A box encloses the next part, from Teacher Support through “Name the stage.”")
        + "<h2>Teacher Support</h2><p>Ask the class.</p>"
        + "<ol><li>True</li><li>False</li></ol>"
        + tn("The question below and its two options are in a separate box.")
        + "<p>Name the stage.</p>"
        + tn("The next part, Sample Proof, is in a box.")
        + "<h2>Worked by hand</h2><p>Add both sides.</p>"
        + tn("The next part, Warning, is in a box.")
        + "<p>Read every warning before the lab.</p>"
        + tn("An empty box for the answer.")
        + "</page_html>"
    )
    built = page_reader_build.build_page(
        0, page_reader_build.Piece(answer, None), box=(0, 0, 612, 792), png=None, model="m"
    )
    assert built is not None
    html = render_html(title="T", lang="en", elements=built.elements, fixes=[], crops={})
    said = [i.say for i in listen.build_transcript(html)]
    assert "List, 2 items" in " ".join(said)  # a note between two items does not end their list
    assert any("through “Name the stage.”" in s for s in said)  # nothing else says where it ends
    assert "Transcriber's note: The next part is in a box. end note" in said
    # (a name the page does not print as one is said nowhere else)
    assert "Transcriber's note: The next part, Sample Proof, is in a box. end note" in said
    assert "Transcriber's note: The next part, Warning, is in a box. end note" in said
    assert "Transcriber's note: An empty box for the answer. end note" in said  # says more
    assert any(s.endswith("False") for s in said) and "Name the stage." in said
