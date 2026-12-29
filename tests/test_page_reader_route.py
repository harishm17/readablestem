"""The page reader's route (`feature_page_reader`): the answer it gives becomes a page's
elements and decisions, and a page with no usable answer is served as its picture with its own
words."""

from __future__ import annotations

import dataclasses
import io
import json
import re
import threading
import zipfile
from html import unescape
from typing import Any

import pymupdf
import pytest
from PIL import Image

from image_page_support import block, cell, math, png_of, scan_pdf, text
from readablestem.config import Settings
from readablestem.core import triage
from readablestem.core.budget import InMemorySpendGuard, JobBudget
from readablestem.core.types import (
    ConversionOptions,
    DocumentResult,
    Element,
    Kind,
    PageRoute,
    Status,
    inline_marker,
)
from readablestem.models.base import VisionRequest
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import (
    assemble,
    checked,
    layout,
    output_chars,
    page_reader_build,
    page_reader_pass,
    page_type,
    reader_route,
    run,
)
from readablestem.pipeline.export_docx import export_docx
from readablestem.pipeline.export_epub import export_epub
from readablestem.pipeline.image_page import Built
from readablestem.pipeline.layout import access
from readablestem.pipeline.page_reader import LayerLine, ReaderPage
from readablestem.pipeline.page_reader_answer import AnswerRefused, parse_answer
from readablestem.web import listen, page_edits, review
from test_tables_detect import grid_table

LINK = '<p><a href="https://example.test/x">kept words</a></p>'
PAGE_HTML = (
    "<page_html>"
    "<h1>Motion</h1>"
    '<p>The speed \\(v\\) is <mark class="unsure" data-alt="3|8">\\unsure{5}</mark> m/s.</p>'
    '<ol><li data-label="(a)">First part</li><li>Second <u>part</u></li></ol>'
    '<table class="data"><thead><tr><th>t</th><th>d</th></tr></thead>'
    '<tbody><tr><td>1</td><td colspan="2">5</td></tr></tbody></table>'
    f"{LINK}"
    "</page_html>"
    '<page_report>{"left_out": [], "unreadable": []}</page_report>'
)

CLEAN = PAGE_HTML.replace(LINK, "")


def test_an_element_outside_the_vocabulary_is_read_dropped_or_unwrapped_by_what_losing_it_costs():
    """Raised text is rewritten into maths when its base is unambiguous and otherwise kept under
    a decision (unwrapped, 10<sup>5</sup> would read "105"); a script, a `math` or an `img` goes
    with its body and leaves a decision; any other tag keeps its words, apart from the paragraph
    before it. A printed label the build has no field for (an option's number on a table cell,
    or on a paragraph in one) is kept as the first words of what it labels, where the build
    reads them; a raised text's follows it, so its base and it are still one formula."""
    answer = parse_answer(
        "<page_html>"
        "<p>Power 10<sup>5</sup> and <i>slanted</i> and <s>struck</s>.</p>"
        "<p>A note<sup>1</sup> in prose.</p>"
        "<p>Gone<script>var a = 1 < 2;</script> and<math><mi>q</mi></math> more.</p>"
        "<p>Before<blockquote>quoted words</blockquote>"
        '<ol><li data-label="(a)">First part</li><li>Second <u>part</u></li></ol>'
        '<table><tr><td data-label="1.">Release</td></tr>'
        '<tr><td><p data-label="(3)">Hold</p></td></tr>'
        '<tr><td data-label="(4)"><p class="tn">faint</p>Set</td></tr>'
        '<tr><td><span class="checkbox" data-label="B."></span> Keep</td></tr></table>'
        '<p>Area x<sup data-label="(1)">2</sup> here</p>'
        # a label between the rows of a row group is the next row's, not the group's
        '<table><tbody><tr><td>Mix</td></tr><span data-label="S"></span><tr><td>Rest</td></tr>'
        "</tbody></table>"
        # a figure keeps its data tables, and none when it is a decoration: the labels in the
        # table it drops go with it (counted lost, not shown)
        '<figure data-role="decoration"><table class="data"><tr><td data-label="(7)">v</td></tr>'
        "</table></figure>"
        '<figure><p class="summary">A line.</p><table class="data"><tr><td data-label="(8)">u</td>'
        '</tr></table><table class="data"><tr><td data-label="(9)">w</td></tr></table></figure>'
        "</page_html><page_report>{}</page_report>"
    )
    text = [n.text() for n in answer.nodes]
    assert text[0] == "Power \\(10^{5}\\) and slanted and struck."  # the base was a number
    assert text[1] == "A note1 in prose."  # a word is no base: kept, with a decision
    assert "var" not in text[2] and "q" not in text[2]  # the script's body and the math's go
    assert text[3:5] == ["Before", "quoted words"]  # the quote does not merge into the paragraph
    assert answer.marked == 3  # (the sup with a word for base, the script, the math)
    assert answer.unwrapped["sup"] == 3 and answer.unwrapped["blockquote"] == 1
    assert answer.unwrapped["u"] == 1  # <u>: the words stay
    with pytest.raises(AnswerRefused):  # an answer with no closed <page_html> is no page
        parse_answer(PAGE_HTML.replace("</page_html>", ""))
    assert answer.dropped["tag:script"] == 1 and answer.dropped["tag:math"] == 1

    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(answer, None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    reader = built.record.reader
    assert (reader["unwrapped_sup"], reader["unwrapped_i"], reader["tags_dropped"]) == (3, 1, 2)
    items = [e for e in built.elements if e.kind is Kind.LIST_ITEM]
    assert [e.list_marker for e in items] == [
        "(a)",
        "2.",
    ]  # a printed label kept, the other counted
    assert [e.text for e in items][1] == "Second part"
    cells = [c.text for f in built.fixes.values() if f.table for c in f.table.grid.cells]
    assert cells == ["1. Release", "(3) Hold", "(4) Set", "B. ☐ Keep", "Mix", "S Rest"]
    assert "Area \\(x^{2}\\) here" in [n.text() for n in answer.nodes]
    assert (reader["labels_as_text"], reader["labels_lost"]) == (8, 1)
    noted = [
        f for f in built.fixes.values() if any(c.name == "page_reader.doubt" for c in f.checks)
    ]
    assert len(noted) == 2 and reader["doubts"] == reader["doubts_raised"] == 3


def test_a_less_than_sign_that_is_not_markup_does_not_open_a_tag():
    """`HTMLParser` reads `<b\\)` as a tag and `<y_1\\) z</p>` swallows the closing `</p>`; a `<`
    inside a formula is less-than, whether or not a letter follows it. In code or text, a `<`
    that does not begin a tag is less-than too (`if a<b:` once cut the code short)."""
    answer = parse_answer(
        "<page_html><p>If \\(a<b\\) and \\(c>d\\) then \\(x<y_1\\) holds.</p>"
        "<p>Next \\[u < v\\] and <em>kept</em> markup.</p>"
        '<pre data-kind="program">if a<b: x=1\nfor (i=0;i<n && j>0;i++) {}</pre>'
        "<p>after</p>"
        # a name that is no HTML tag, and any tag but an inline one inside code, is text
        "<pre>#include <iostream>\nstd::vector<int> v; <p>x</pre><p>Use <foo>bar</foo>.</p>"
        "</page_html><page_report>{}</page_report>"
    )
    assert [n.tag for n in answer.nodes] == ["p", "p", "pre", "p", "pre", "p"]
    assert answer.nodes[4].text() == "#include <iostream>\nstd::vector<int> v; <p>x"
    assert answer.nodes[5].text() == "Use <foo>bar</foo>."
    assert answer.nodes[0].text() == "If \\(a<b\\) and \\(c>d\\) then \\(x<y_1\\) holds."
    assert answer.nodes[1].text() == "Next \\[u < v\\] and kept markup."
    assert answer.nodes[2].text() == "if a<b: x=1\nfor (i=0;i<n && j>0;i++) {}"
    assert not answer.unwrapped and not answer.dropped


def _said(built: Built) -> list[str]:
    """Everything a built page says, as "kind: words": each element's text or caption, an
    equation's LaTeX with its display and as it was read, a figure's alt, long description and
    facts, a cell's words."""
    said: list[str] = []
    for e in built.elements:
        if e.kind is Kind.EQUATION:
            said.append(f"{e.display}: {e.page_latex}")
        said.extend(f"{e.kind.value}: {t}" for t in (e.text, e.caption) if t)
    for f in built.fixes.values():
        if f.equation is not None:
            said.append(f"formula: {f.equation.latex}")
        if f.figure is not None:
            facts = [x.text for x in f.figure.facts]
            said.extend(f"figure: {t}" for t in (f.figure.alt, f.figure.long_description, *facts))
        if f.table is not None:
            said.extend(f"cell: {c.latex or c.text}" for c in f.table.grid.cells)
    return said


@pytest.mark.parametrize(
    ("html", "kept"),
    [
        # words standing on the page outside every block
        ("<ul><li>a</li></ul>and the result is 42 joules.", ["paragraph: and the result is 42"]),
        # a block in a list item is a block of the item, its code kept as it is printed
        (
            "<ol><li>What does this print?<pre>for i in range(3):\n    print(i)</pre></li></ol>",
            ["list_item: What does this print?", "paragraph: for i in range(3):\n    print(i)"],
        ),
        # a program keeps what it shows as a formula and in bold
        (
            "<pre>x = <b>read</b>()\ny = \\(a_1\\)</pre>",
            ["paragraph: x = read()\ny = "],
        ),
        # display maths that ends an item is a display
        ("<ol><li>Show that \\[a^2+b^2=c^2\\]</li><li>Next</li></ol>", ["block: a^2+b^2=c^2"]),
        # paragraphs in a cell keep a space between them
        (
            "<table><tr><th>Step</th></tr><tr><td><p>Heat it.</p><p>Wait.</p></td></tr></table>",
            ["cell: Heat it. Wait."],
        ),
        # the space before a formula that ends a cell stays
        (
            "<table><tr><td><p>The angle is \\(120^{\\circ}\\)</p>\n</td></tr></table>",
            ["cell: \\text{The angle is } 120"],
        ),
        # a unit in a table's head that needs no markup keeps its letters
        (
            "<table><tr><th>Velocity \\((c)\\)</th></tr><tr><td>0.5</td></tr></table>",
            ["cell: Velocity (c)"],
        ),
        # a plain table in a described figure is a table, and the figure keeps its description
        (
            '<figure data-role="plot"><p class="summary">A rising line.</p>'
            '<ul class="facts"><li>peak 9</li></ul>'
            "<table><tr><th>t</th></tr><tr><td>1</td></tr></table></figure>",
            ["figure: A rising line.", "figure: peak 9", "cell: t"],
        ),
        # any other part of a figure is a line of its long description
        (
            '<figure data-role="diagram"><p class="summary">A cycle.</p>'
            "<h3>Stages</h3><ol><li>First</li><li>Then</li></ol></figure>",
            ["figure: Stages\n1. First"],
        ),
        # a formula in it stands apart from a word it touches, not from a comma or a bracket
        (
            '<figure data-role="diagram"><p class="summary">A key.</p><div class="long">'
            "Forces \\(N\\), \\(w\\) (and \\(f\\)) act on\\(m\\).</div></figure>",
            [r"figure: Forces \(N\), \(w\) (and \(f\)) act on \(m\)."],
        ),
        # and a list in a list keeps its place, each paragraph a line of its own
        (
            '<figure data-role="diagram"><p class="summary">A key.</p><div class="long">'
            "<p>Two groups.</p><p>Above them:</p><ul><li>Sun<ul><li>Mars</li></ul></li>"
            "<li>Moon</li></ul></div></figure>",
            ["figure: Two groups.\nAbove them:\n• Sun\n  • Mars\n• Moon"],
        ),
        # a caption beside its table or figure is its caption
        (
            "<caption>Table 1: values</caption><table><tr><td>1</td></tr></table>"
            '<figure data-role="diagram"><p class="summary">A box.</p></figure>'
            "<figcaption>Figure 3: the box</figcaption>",
            ["table: Table 1: values", "figure: Figure 3: the box"],
        ),
        # words printed in a blank to fill in are read after it, a box's own tick is not
        (
            '<p>Pay <span class="blank">amount in dollars</span> to '
            '<span class="checkbox">x</span> cash</p>',
            ["amount in dollars to"],
        ),
        # two displays in a cell stand on lines of their own
        (
            "<table><tr><th>Rule</th></tr><tr><td>\\[a=b\\]\\[c=d\\]</td></tr></table>",
            ["a=b \\text{\n"],
        ),
        # a formula in a sentence keeps its signs
        ("<p>Then \\(x-1<0\\) holds.</p>", ["formula: x-1<0"]),
        # signs typed in the words of a formula are signs
        ("<p>\\(\\text{if x >= 3}\\)</p>", ["formula: \\text{if x } \\ge \\text{ 3}"]),
        # code in a figure is code of the page, and the figure keeps its description
        (
            '<figure data-role="diagram"><p class="summary">Two boxes.</p>'
            "<pre>if x:\n    y()</pre></figure>",
            ["figure: Two boxes.", "paragraph: if x:\n    y()"],
        ),
        # a diagram nobody described stays a diagram beside its code
        (
            '<figure data-role="diagram"><figcaption>Figure 2: memory</figcaption>'
            "<pre>a = 1</pre></figure>",
            ["figure: Figure 2: memory", "paragraph: a = 1"],
        ),
        # a picture of writing is that writing, with its caption
        (
            '<figure data-role="text-image"><figcaption>Figure 3: a loop</figcaption>'
            "<p>Add two numbers.</p><pre>a = 1\nb = 2</pre></figure>",
            [
                "paragraph: Figure 3: a loop",
                "paragraph: Add two numbers.",
                "paragraph: a = 1\nb = 2",
            ],
        ),
    ],
    ids=[
        "root",
        "li-block",
        "code",
        "li-display",
        "td-blocks",
        "td-space",
        "td-unit",
        "figure-table",
        "figure-parts",
        "figure-spaces",
        "figure-lists",
        "caption",
        "blank",
        "td-displays",
        "inline-sign",
        "typed-sign",
        "figure-code",
        "figure-undescribed",
        "figure-writing",
    ],
)
def test_no_word_of_the_answer_is_lost_wherever_the_reader_puts_it(html: str, kept: list[str]):
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(parse_answer(f"<page_html>{html}</page_html>"), None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    said = "\n".join(_said(built))
    assert all(words in said for words in kept), said


def test_a_running_head_and_foot_are_put_back_with_every_line_the_page_does_not_say():
    """In the PDF's words where the report's leave a blank out, in the report's where they are
    the same letters; the page's number stays out of both."""
    lines = {20: "Algebra", 40: "Due 3/2018, Paper P1", 60: "Sheet 1", 740: "Name ____ Score ____"}
    lines |= {750: "Dr. Andr´e Roy, Room 1", 760: "Page 1 / 2"}  # noqa: RUF001
    lines |= {140: "Checked by A. Lee", 200: "Algebra, in due course."}  # (below the band)
    layer = tuple(
        LayerLine(n, words, (72, y, 200, y + 10), tuple(("F", c) for c in words))
        for n, (y, words) in enumerate(lines.items(), 1)
    )
    answer = parse_answer(
        "<page_html><h1>Sheet 1</h1><p>Algebra, in due course.</p></page_html><page_report>"
        '{"page_label": "1", "left_out": ['
        '{"what": "running head", "where": "L1-L3, L7", "why": ""},'
        '{"what": "Footer: Name, Score", "where": "L4", "why": ""},'
        '{"what": "Footer (Dr. André Roy, Room 1, Page 1 / 2)", "where": "L5-L6", "why": ""}'
        "]}</page_report>"
    )
    request = ReaderPage(None, (1, 1), 3, layer)  # type: ignore[arg-type]
    piece = page_reader_build.Piece(answer, request)
    page_reader_build.keep_head(piece, (0.0, 0.0, 612.0, 792.0))
    assert [n.children for n in piece.answer.nodes[:2]] == [  # type: ignore[union-attr]
        ["Due 3/2018, Paper P1, Checked by A. Lee"],
        ["Name ____ Score ____, Dr. André Roy, Room 1"],
    ]


def test_a_formula_in_a_sentence_is_where_the_page_prints_it():
    """Not on its whole paragraph, which the review screen would frame and show for each of them.
    One with no words of the page around it (handwriting) keeps the paragraph's place."""
    lines = ("Let F(x)=2x be the map and", "take G=3 as its bound.")
    layer = tuple(
        LayerLine(
            n,
            words,
            (100.0, 100.0 * n, 100.0 + 10 * len(words), 100.0 * n + 12),
            tuple(("F", c) for c in words),
            across=tuple((100.0 + 10 * k, 110.0 + 10 * k) for k in range(len(words))),
        )
        for n, words in enumerate(lines, 1)
    )
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(
            parse_answer(
                "<page_html><p data-src='L1-L2'>Let \\(F(x)=2x\\) be the map and take \\(G=3\\) "
                "as its bound.</p><p data-src='box:100,500,500,560'>So \\(z=1\\).</p>"
                "</page_html><page_report>{}</page_report>"
            ),
            ReaderPage(None, (1000, 1000), 2, layer),  # type: ignore[arg-type]
        ),
        box=(0.0, 0.0, 1000.0, 1000.0),
        png=None,
        model="m",
    )
    assert built is not None
    first, second, unplaced = (e.bbox for e in built.elements if e.kind is Kind.EQUATION)
    assert first == (140.0, 100.0, 210.0, 112.0)  # the seven characters of "F(x)=2x"
    assert second == (150.0, 200.0, 180.0, 212.0)
    assert unplaced == next(e.bbox for e in built.elements if "So " in (e.text or ""))


def test_a_formulas_own_number_becomes_the_equations_label_and_a_check_mark_converts():
    r"""`\tag{n}` / `\tag*{n}` is the number of the display it is in (each display has its own;
    one that differs from the block's `data-label` is a decision); in words, a cell or a
    description it stays as plain text; `\checkmark` converts."""
    answer = parse_answer(
        "<page_html>"
        "<p data-label='(7)'>Then \\[a=b \\tag{2.1}\\] and \\[c=d \\tag*{B}\\] hold.</p>"
        "<p class='footnote' data-label='17'>One has \\[e=f\\] there.</p>"
        "<p>Done \\(\\checkmark\\) and \\(x=1 \\tag{3}\\) here.</p>"
        "<figure data-role='diagram'><p class='summary'>A box.</p>"
        "<div class='long'>It shows \\(y=2 \\tag{4}\\) and \\(\\checkmark\\).</div></figure>"
        "</page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(answer, None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    shown = {
        e.page_latex: e.equation_label
        for e in built.elements
        if e.kind is Kind.EQUATION and e.display == "block"
    }
    # the page's label stands; \tag* has no brackets; a footnote's number is the footnote's
    assert shown == {"a=b": "(7)", "c=d": "B", "e=f": None}
    assert any(e.text and e.text.startswith("17") for e in built.elements)
    reader = built.record.reader
    assert reader["maths_tags_disagree"] == 1 and reader["maths_tags_labels"] == 2
    assert reader["maths_tags_kept"] == 2 and reader.get("unconverted", 0) == 0
    paragraph = next(e for e in built.elements if e.text and e.text.startswith("Done"))
    assert paragraph.text is not None and "(3)" in paragraph.text
    assert not any(f.status.value == "failed" for f in built.fixes.values())
    assert reader["doubts"] == reader["doubts_raised"] == 1  # (7) against (2.1)


def test_a_display_with_several_numbers_has_no_invented_label_and_keeps_them_as_words():
    """Rows tagged `1` and `2` in one display are not a label "1 2": the equation has no label,
    the numbers stay on the page as words, and a reviewer decides."""
    answer = parse_answer(
        "<page_html><p>Then \\[\\begin{aligned}a&=b \\tag{1}\\\\ c&=d \\tag{2}\\end{aligned}\\] "
        "and \\[e=f \\tag{3}\\].</p></page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(answer, None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    shown = [e for e in built.elements if e.kind is Kind.EQUATION and e.display == "block"]
    assert [e.equation_label for e in shown] == [None, "(3)"]
    assert len(shown[0].doubts) == 1 and not shown[1].doubts
    words = [e.text for e in built.elements if e.kind is Kind.PARAGRAPH and e.text]
    assert "(1) (2)" in words


def test_a_figure_captions_maths_is_maths_and_a_plain_table_in_a_figure_is_a_table():
    """A formula in a figure's caption is an inline equation of the figure (the caption keeps
    its spoken words and gains a marked text); a `<table>` in a figure with no summary, or in
    a `table-image` figure, is a table of the page with the figcaption for its caption, while a
    `<table class="data">` stays the chart's values."""
    answer = parse_answer(
        "<page_html>"
        '<figure data-role="diagram"><figcaption>Fig 1: the speed \\(v=2\\), rising.</figcaption>'
        '<p class="summary">A box.</p></figure>'
        '<figure data-role="table-image"><figcaption>Table 2: results</figcaption>'
        "<table><tr><th>a</th><th>b</th></tr><tr><td>1</td><td>2</td></tr></table></figure>"
        '<figure data-role="plot"><p class="summary">A line.</p>'
        '<table class="data"><tr><th>t</th></tr><tr><td>3</td></tr></table></figure>'
        "</page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(answer, None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    figures = [e for e in built.elements if e.kind is Kind.FIGURE and e.id in built.fixes]
    assert len(figures) == 2  # (the table-image figure is the table below)
    caption = figures[0]
    assert caption.caption is not None and "\\(" not in caption.caption
    inline = [e for e in built.elements if e.parent_id == caption.id]
    assert len(inline) == 1 and caption.caption_marked is not None
    assert f"the speed ⟦{inline[0].id}⟧, rising" in caption.caption_marked
    tables = [e for e in built.elements if e.kind is Kind.TABLE]
    assert [t.caption for t in tables] == ["Table 2: results"]
    chart = next(f.figure for f in built.fixes.values() if f.figure and f.figure.data_table)
    assert chart.data_basis == "estimated"


def test_a_typed_pages_display_ships_the_readers_latex_and_a_scans_waits_for_its_crop():
    """On a page with a text layer a display with a box is the reader's reading, made at the
    build (no crop is read for it) and asked about only when the reader doubted it; on a scan,
    or for LaTeX that does not convert, the equation step still reads the crop. What the PDF
    stores for it is kept when its block cites that and no other words, and nothing is claimed
    about the PDF's text when it is not."""
    html = (
        "<page_html>"
        '<p data-src="box:100,100,500,160">So \\[a=b+1\\] holds.</p>'
        '<p data-src="box:100,300,500,360">\\[\\frac{a\\] broken</p>'
        '<p data-src="L2-L4" data-label="(2.5)">\\[c=d\\]</p>'
        "</page_html><page_report>{}</page_report>"
    )

    def build(layer_lines: int):
        reader_page = ReaderPage(
            None,  # type: ignore[arg-type]
            (1000, 1000),
            layer_lines,
            layer=tuple(
                LayerLine(
                    n,
                    f"⟨{text}⟩",  # (as the prompt marks a run in a maths font)
                    (100.0, 100.0 + 20 * n, 300.0, 115.0 + 20 * n),
                    tuple(("F", char) for char in text),
                )
                for n, text in enumerate(["So a=b+1 holds.", "c", "=d", "(2.5)"][:layer_lines], 1)
            ),
        )
        built = page_reader_build.build_page(
            0,
            page_reader_build.Piece(parse_answer(html), reader_page),
            box=(0.0, 0.0, 612.0, 792.0),
            png=None,
            model="m",
        )
        assert built is not None
        return [e for e in built.elements if e.kind is Kind.EQUATION], built.fixes

    equations, fixes = build(12)  # a typed page
    shipped = [e for e in equations if e.id in fixes]
    assert [fixes[e.id].equation.latex for e in shipped if fixes[e.id].equation] == [
        "a=b+1",
        "c=d",
    ]
    assert fixes[shipped[0].id].review == "optional" and not fixes[shipped[0].id].calls
    assert len(equations) == 3 and len(shipped) == 2  # (the broken one waits for its crop)
    assert [e.text for e in shipped] == [None, "c =d"]
    assert [listen.text_layer_unknown(e, fixes[e.id]) for e in shipped] == [True, False]
    scan_equations, scan_fixes = build(0)
    assert len(scan_equations) == 3 and not any(e.id in scan_fixes for e in scan_equations[:2])
    # Two displays of one line: neither is said to hold the other's characters. A fraction the
    # PDF has as a row of characters, or two rows run into one, is never given out as the formula.
    html = (
        '<page_html><p data-src="L2">\\[c\\]</p><p data-src="L2">\\[d\\]</p>'
        '<p data-src="L3">\\[\\frac{c}{d}\\]</p>'
        '<p data-src="L1,L4">\\[\\begin{aligned}a&amp;=b\\\\c&amp;=d\\end{aligned}\\]</p>'
        "</page_html><page_report>{}</page_report>"
    )
    (one, two, *kept), fixes = build(12)
    assert one.text is None and two.text is None
    assert len(kept) == 2 and all(e.text for e in kept)
    assert all("not converted" in assemble.equation_alt(e).lower() for e in kept)


def test_every_note_in_an_answer_is_placed_once_wherever_it_stands():
    """A note in a heading, a caption, a figure's description, a list between its items, after
    a block, inside another note or in a cell is the note of the block it is in (or the one
    before it): none is lost and none lands on a block it is not in."""
    answer = parse_answer(
        "<page_html>"
        '<h1>Motion <span class="tn" data-kind="slip">in the heading</span></h1>'
        '<p>Some <span class="tn">outer <span class="tn">inner</span> words</span> here.</p>'
        '<ul><li>Item</li><p class="tn" data-kind="look">between items</p><li>Next</li></ul>'
        '<figure data-role="diagram"><figcaption>Fig <span class="tn">in the caption</span>'
        '</figcaption><p class="summary">A box. <span class="tn">in the summary</span></p>'
        "</figure>"
        '<table><caption>Cap <span class="tn">in the table caption</span></caption>'
        '<tbody><tr><td>1 <span class="tn">in the cell</span></td></tr></tbody></table>'
        '<p class="tn">after the table</p>'
        "</page_html>"
        '<page_report>{"reviewer_notes": ["a slip in question 2"]}</page_report>'
    )
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(answer, None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    reader = built.record.reader
    assert (reader["notes_found"], reader["notes_placed"], reader["notes_lost"]) == (8, 8, 0)
    assert reader["notes_look"] == 1  # a paragraph note may say its kind
    notes: dict[Kind, list[str]] = {}
    for e in built.elements:
        notes.setdefault(e.kind, []).extend(n.text for n in e.notes)
    assert notes[Kind.HEADING] == ["in the heading"]
    assert notes[Kind.PARAGRAPH] == ["outer inner words"]  # one note, all its words
    assert notes[Kind.FIGURE] == ["in the caption", "in the summary"]
    assert notes[Kind.LIST_ITEM] == ["between items"]
    assert sorted(notes[Kind.TABLE]) == ["after the table", "in the table caption"]
    table = next(f.table for f in built.fixes.values() if f.table is not None)
    assert [n.text for c in table.grid.cells for n in c.notes] == ["in the cell"]


READS, OTHER = "claude-sonnet-5-6", "claude-opus-5-6"


def settings(**kw: Any) -> Settings:
    kw.setdefault("model_provider", "anthropic")  # the reader runs on Claude only (Settings)
    kw.setdefault("page_reader_scans", True)  # (most tests here read a scan with the reader)
    # (each test turns on the routes it is about: the others show what the reader replaces)
    kw.setdefault("feature_page_reader", False)
    kw.setdefault("page_reader_typed_pages", False)
    return Settings(_env_file=None, feature_image_pages=True, **kw)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    "refused",
    [
        {"anthropic_step_models": {"page_reader": "claude-opus-5-6"}},
        {"anthropic_step_models": {"page_reader": "claude-sonnet-5-6:low"}},
        {"model_provider": "openai"},
    ],
)
def test_the_reader_does_not_start_on_a_model_or_provider_it_was_not_measured_on(refused):
    """Web, worker and CLI build `Settings`, so one refusal there covers all three; the
    reader's model is its own setting, whatever the main model is."""
    with pytest.raises(ValueError, match="FEATURE_PAGE_READER"):
        settings(feature_page_reader=True, **refused)
    reader_off = settings(**refused)  # off: nothing is checked
    assert not reader_off.feature_page_reader
    measured = settings(feature_page_reader=True, anthropic_main_model="claude-opus-5-6")
    assert measured.model_for("page_reader") == "claude-sonnet-5-6" != measured.main_model


def convert(answer: str) -> Any:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={"page_reader": lambda request: answer},
    )
    out = run.convert_pdf(scan_pdf(), settings=settings(feature_page_reader=True), client=fake)
    return out.result, fake


def test_a_scanned_page_is_read_by_the_reader_and_a_bad_answer_leaves_its_picture():
    told = CLEAN.replace(
        '{"left_out": [], "unreadable": []}',
        '{"left_out": [], "unreadable": [], "reviewer_notes": ["question 2 has a slip"]}',
    )
    result, fake = convert(told)
    record = result.image_pages.per_page[0]  # type: ignore[union-attr]
    assert record.route == "page_reader" and record.outcome == "converted"
    assert [r.step for r in fake.requests].count("page_reader") == 1
    # What the reader told the reviewer is kept with the result, and survives its storage.
    assert result.reader_notes == {0: ["question 2 has a slip"]}
    assert DocumentResult.model_validate_json(result.model_dump_json()).reader_notes == {
        0: ["question 2 has a slip"]
    }

    result, fake = convert("this is not an answer")
    record = result.image_pages.per_page[0]  # type: ignore[union-attr]
    assert record.route == "page_reader" and record.outcome == "invalid_output"
    # asked once more of the other model, and no older step reads the page instead
    asked = [(r.step, r.model) for r in fake.requests]
    assert asked == [("page_reader", READS), ("page_reader", OTHER)]
    assert [f.reason for f in result.fixes] == ["reader_answer_unusable"]


def test_what_the_reader_marks_on_a_page_reaches_the_student():
    """Printed numbers of a bulleted list, a passage's language, a footnote and its marks (in
    the text and in a table), and every table of a figure's values."""
    data = (
        '<table class="data"><caption>Panel {0}</caption><tr><th>t</th></tr>'
        "<tr><td>{1}</td></tr></table>"
    )
    result, _ = convert(
        '<page_html><ul><li data-label="3.1">Formula mass</li>'
        '<li data-label="3.2">Molarity</li></ul>'
        "<p>The next passage is in another language, as the reader says.</p>"
        '<p lang="fr">Bonjour.</p>'
        '<p>Methane is a gas<span class="noteref">1</span> at room temperature.</p>'
        '<table><tr><th>Gas</th></tr><tr><td>Neon<span class="noteref">1</span></td></tr></table>'
        '<p class="footnote" data-label="1">At one atmosphere.</p>'
        '<p>As others found<span class="noteref">14</span> before.</p>'
        '<figure data-role="plot"><p class="summary">Two panels.</p>'
        f"{data.format('a', 4817)}{data.format('b', 5926)}</figure>"
        "</page_html><page_report>{}</page_report>"
    )
    page = result.html
    assert re.search(r"3\.1\s*</span>\s*Formula mass", page)
    assert re.search(r'<p[^>]* lang="fr"[^>]*>Bonjour', page)
    note = re.search(
        r'<div[^>]* id="([^"]+)"[^>]* role="doc-footnote"|role="doc-footnote"[^>]* id="([^"]+)"',
        page,
    )
    assert note is not None and page.count(f'href="#{note[1] or note[2]}"') == 2
    assert re.search(r"found\s*<sup>14</sup>", page)  # its note is on another page
    assert "4817" in page and "5926" in page and "Panel a" in page and "Panel b" in page


def test_the_structure_the_reader_writes_is_the_structure_the_page_has():
    """Two lists are two lists, options with no printed letters get none, the lines of a cell with
    maths or code stay lines, a list starts at the number the reader gave it, the first of a
    series of headings is no title, a body row of only headers has one header, a table printed
    without headers has none, which is no question, and a blank is a word of its own."""
    result, _ = convert(
        "<page_html><h1>Problem 1.</h1><ol><li>First step</li><li>Second step</li></ol>"
        "<ol><li>Another start</li></ol>"
        '<ol><li>of the item before.</li><li data-label="3.">Third step</li></ol>'
        '<ol class="options"><li>Yes</li><li>No</li></ol>'
        "<table><tr><th>Shape</th><th>Area</th></tr>"
        r"<tr><th>Disc</th><th>\(\pi r^2\)<br>in metres</th></tr></table>"
        "<table><tr><td>red</td><td>4</td></tr><tr><td>blue</td><td><pre>a = 1\nb = 2</pre></td>"
        '</tr></table><p>More.</p><ol start="6"><li>Sixth step</li></ol>'
        "<h1>Problem 2.</h1><p>Score____ of 5</p></page_html><page_report>{}</page_report>"
    )
    page = result.html
    assert result.stats.required_decisions == 0
    assert len(re.findall(r"<ol\b", page)) == 4
    assert re.search(r"<ul\b[^>]*>\s*<li[^>]*>\s*(<span[^>]*>\s*)?Yes", page)
    assert re.search(r"</math>[^<]*(</span>)?\s*<br\s*/?>\s*in metres", page)
    assert re.search(r"a = 1(</\w+>)*\s*<br\s*/?>\s*(<\w+>)*b = 2", page)
    assert len(re.findall(r"<th\b", page)) == 3
    assert not re.search(r"<h1[^>]*>\s*Problem 1", page)
    heard = " ".join(i.say for i in listen.build_transcript(page))
    assert "Score blank of 5" in heard and "6. Sixth step" in heard
    assert "1. of the item before" not in heard


def test_problems_written_as_paragraphs_are_a_list_with_their_parts_and_answers_inside():
    """Paragraphs whose printed numbers count up, a number of the book's left out, are items that
    keep their numbers; a title with a number, and words about them all, are not. Lists of one item
    that count on, with an answer under each, are one list."""
    result, _ = convert(
        "<page_html><p><b>2.1 Example:</b> A block slides.</p>"
        r"<p>9.17. Find \(v\).</p><p>(a) At the start.</p><p>It is 3.</p><p>(b) At the end.</p>"
        "<p>9.18. Show it.</p><p>9.21. (a) Draw it.</p><p>(b) Name it.</p><h2>Notes</h2>"
        "<p>4 pts each.</p><h2>Quiz</h2><ol><li>Name it.</li></ol>"
        '<ol class="options"><li>Neon</li><li>Iron</li></ol>'
        '<ol start="2" data-medium="handwritten"><li>Weigh it.<table><tr><td>cup</td><td>2 g</td>'
        "</tr></table></li></ol><p>Two grams.</p>"
        '<ol start="3"><li>Heat it.</li><li>Cool it.</li></ol></page_html>'
        "<page_report>{}</page_report>"
    )
    heard = [i.say for i in listen.build_transcript(result.html)]
    first = heard.index("2.1 Example: A block slides.")
    assert heard[first + 1 : heard.index("4 pts each.")] == [
        "List, 3 items",
        "9.17. Find v.",
        "List, 2 items, nested",
        "(a) At the start.",
        "It is 3.",
        "(b) At the end.",
        "End of nested list",
        "9.18. Show it.",
        "9.21.",
        "List, 2 items, nested",
        "(a) Draw it.",
        "(b) Name it.",
        "Heading level 2: Notes",
    ]
    quiz = heard.index("Heading level 2: Quiz") + 1
    assert [h for h in heard[quiz:] if not h.startswith("Row")][:13] == [
        "List, 4 items", "1. Name it.", "List, 2 items, nested", "Neon", "Iron",
        "End of nested list", "2. Handwritten:", "Weigh it.", "Table, 1 row, 2 columns",
        "Printed:", "Two grams.", "3. Heat it.", "4. Cool it.",
    ]  # fmt: skip


def test_what_stands_after_or_inside_a_numbered_problem_keeps_its_own_place_and_marks():
    """The next problem and the closing words are not in the last part, a translation is not in
    the language of the sentence before it, a doubted number still asks, and a part that is only
    a formula is an equation."""
    result, _ = convert(
        '<page_html><p><strong>1<mark class="unsure" data-alt="7">1</mark>.</strong> Find.</p>'
        "<p><b>Problem 1.</b> Go.</p><p>(a) One.</p><p>Solution. A.</p><p>(b) Two.</p>"
        "<p>Solution. B.</p><p><b>Problem 2</b> Stop.</p><h2>Words</h2>"
        '<p lang="es">1. Tengo hambre.</p><p>I am hungry.</p><p lang="es">2. Tengo sed.</p>'
        "<p>I am thirsty.</p><p>Hand it in.</p><h2>Sums</h2>"
        r"<p>(a) \[x+y=1\]</p><p>(b) \[x-y=2\]</p><p>and so on.</p><p>The end.</p>"
        "<h2>Points</h2><p>1. (a) Up.</p><p>(b) Down.</p><p>2. (a) Left.</p><p>(b) Right.</p>"
        "</page_html><page_report>{}</page_report>"
    )
    by_text = {e.text: e for e in result.elements if e.text}
    assert by_text["Solution. B."].item_level == by_text["and so on."].item_level == 1
    assert by_text["I am hungry."].item_level == by_text["I am thirsty."].item_level == 1
    assert by_text["Down."].list_level == by_text["Right."].list_level == 2
    assert by_text["Tengo hambre."].lang == "es"
    assert by_text["I am hungry."].lang is None
    for flat in ("Problem 2 Stop.", "Hand it in.", "The end."):
        assert by_text[flat].kind is Kind.PARAGRAPH
        assert by_text[flat].item_level is None
    doubted = next(e for e in result.elements if e.kind is Kind.PARAGRAPH and e.text)
    assert doubted.doubts
    equations = [e for e in result.elements if e.kind is Kind.EQUATION]
    assert [(e.display, e.item_level) for e in equations] == [("block", 1)] * 2


@pytest.mark.parametrize(
    ("printed", "said"),
    [
        ("the source", "The value in line 1 is hard to read."),
        ("L_{1} = 4 mH", "The value in L1 is hard to read."),  # (an inductor of the page's own)
        (None, "The value in L1 is hard to read."),  # (a scan was sent without lines)
    ],
)
def test_a_note_to_the_reviewer_names_our_line_only_when_it_can_be_ours(printed, said):
    answer = parse_answer(
        "<page_html><p>Find it.</p></page_html>"
        '<page_report>{"reviewer_notes": ["The value in L1 is hard to read."]}</page_report>'
    )
    layer = () if printed is None else (LayerLine(1, printed, (0.0, 0.0, 9.0, 9.0)),)
    request: Any = ReaderPage(None, (9, 9), len(layer), layer)  # type: ignore[arg-type]
    report = page_reader_build.report_of(page_reader_build.Piece(answer, request))
    assert report.reviewer_notes == [said]


def test_what_a_table_says_is_what_its_page_prints():
    """A footnote's mark is no power of the formula before it, a sign beside a formula and a
    formula that does not convert are kept, a place for an answer is not an empty cell, and the
    values stand under the column headers printed above them, which a row in bold is not."""
    mark = '<span class="noteref">{}</span>'
    result, _ = convert(
        "<page_html><table><tr><th>Name</th><th>Value</th></tr>"
        rf"<tr><td>A</td><td>\(x^2\){mark.format('a')}</td></tr>"
        rf"<tr><td>B</td><td>\(5.2\){mark.format('a,b')}</td></tr>"
        rf"<tr><td>C</td><td>\(\beta_1\){mark.format('14')}</td></tr>"
        r"<tr><td>D</td><td>\(E_\gamma\) &gt; 14 MeV</td></tr>"
        rf"<tr><td>E</td><td>\(\lambdabar\){mark.format('b')}</td></tr>"
        '<tr><td>F</td><td><span class="blank"></span></td></tr><tr><td>G</td><td></td></tr>'
        "</table>"
        # two rows of headers with no thead, and a second set of headers further down
        "<table><tr><th>DF</th><th colspan='2'>a</th></tr>"
        "<tr><th>v</th><th>P=0.99</th><th>0.95</th></tr><tr><td>1</td><td>16</td><td>39</td></tr>"
        "<tr><th>Total</th><th>45</th><th>100</th></tr>"
        "<tr><th colspan='3'>Spring</th></tr><tr><th>DF</th><th>Low</th><th>High</th></tr>"
        "<tr><td>w</td><td>3</td><td>4</td></tr></table>"
        "<table><tr><th>City</th><th>2017</th></tr><tr><th colspan='2'>Use</th></tr>"
        "<tr><th>Best for</th><th>files</th></tr>"
        "<tr><td>Rome</td><td>5</td></tr><tr><th>Controls</th><th>Yes</th></tr>"
        "<tr><td>Oslo</td><td>6</td></tr><tr><th>City</th><th>2019</th></tr>"
        "<tr><td>Bern</td><td>7</td></tr></table>"
        '<p class="footnote" data-label="a">First.</p><p class="footnote" data-label="b">Next.</p>'
        "</page_html><page_report>{}</page_report>"
    )
    heard = [i.say.split(": ", 1)[-1] for i in listen.build_transcript(result.html)]
    for row in (
        "Name: A; Value: x squared link a",
        "Name: B; Value: 5.2 link a, link b",
        "Name: C; Value: beta sub 1 superscript 14",
        "Name: D; Value: cap E sub gamma, greater than 14 MeV",
        "Name: E; Value: [\\lambdabar] link b",
        "Name: F; Value: answer blank",
        "Name: G; Value: blank",
        "DF v: 1; a P=0.99: 16; a 0.95: 39",
        "Total; a P=0.99: 45; a 0.95: 100",
        "DF: w; Low: 3; High: 4",
        "Best for; 2017: files",
        "City: Rome; 2017: 5",
        "City: Oslo; 2017: 6",
        "City: Bern; 2019: 7",
    ):
        assert row in heard
    assert result.stats.required_decisions == 1  # (the formula that did not convert)


@pytest.mark.parametrize(
    "place",
    [
        "<p>{}</p>",
        "<ul><li>{}</li></ul>",
        "<table><tr><th>Where</th></tr><tr><td>{}</td></tr></table>",
        "<table><caption>{}</caption><tr><th>Where</th></tr><tr><td>here</td></tr></table>",
    ],
)
def test_a_mark_round_a_formula_holds_the_formula(place: str):
    """Handwritten and struck formulas are said as such with the words beside them, wherever they
    stand; bold ones are bold where the place holds bold words."""
    words = (
        r"""at <span data-medium="handwritten">Sew \(6'\)</span> was """
        r"<del>\(x^2\)</del>, now <strong>\(F = 0\)</strong>"
    )
    result, _ = convert(
        f"<page_html>{place.format(words)}</page_html><page_report>{{}}</page_report>"
    )
    heard = " ".join(i.say for i in listen.build_transcript(result.html))
    assert (
        "at handwritten: Sew 6 prime end handwritten was "
        "deleted: x squared end deleted, now cap F equals 0"
    ) in heard
    assert "<caption>" in place or re.search(r"<strong><math.*?</math></strong>", result.html, re.S)


def test_the_choice_the_page_sets_apart_is_said_as_marked():
    """The bold one of a list of options, of words that come again with another one bold, and of
    a row with slashes that is a question's or comes again; not of a title, a pair of words, a
    path, a unit in a column's header or a sentence."""
    result, _ = convert(
        "<page_html><p><strong>CS 6363</strong> / Fall / Homework 3</p>"
        "<p><strong>colour</strong> / color and /usr/<strong>local</strong>/bin at 5 m/s</p>"
        "<p><strong>Force</strong> is mass times acceleration.</p>"
        "<p>Force is <strong>mass</strong> times acceleration.</p>"
        "<p>From 4 to 2: increase / <strong>no change</strong> / decrease</p>"
        "<p>From 1 to 4: increase / <strong>no change</strong> / decrease</p>"
        "<p>Which is odd? <strong>the first</strong> / the second</p>"
        "<p>The rate will rise / <strong>fall</strong> / stay</p>"
        "<p>The mass will <strong>rise</strong> / fall / stay</p>"
        "<p><strong>comer</strong> / to eat / to dine</p>"
        "<p><strong>comer</strong> / to eat / to dine</p>"
        '<ol class="options"><li>Programmer</li><li><strong>Compiler</strong></li></ol>'
        "<ul><li>Read this</li><li><strong>Then this</strong></li></ul>"
        "<table><tr><th>Access</th><th><strong>Force</strong> / N</th></tr>"
        "<tr><td><strong>Hit</strong> Miss</td><td>T <strong>F</strong> F T</td></tr>"
        "<tr><td>Hit <strong>Miss</strong></td><td>F <strong>F</strong> T T</td></tr></table>"
        "</page_html><page_report>{}</page_report>"
    )
    heard = " ".join(i.say for i in listen.build_transcript(result.html))
    assert re.findall(r"marked: (.*?) end marked", heard) == [
        *("no change", "no change", "the first", "fall", "rise", "Compiler", "Hit", "Miss")
    ]


def figure_html(name: str, box: str = "box:40,60,300,260", role: str = "diagram") -> str:
    # alpha's reader says a description is not enough, and doubts a word, and notes a slip
    more = (
        ' data-enough="no"' if name == "alpha" else "",
        ' <mark class="unsure">maybe</mark><span class="tn">a slip</span>'
        if name == "alpha"
        else "",
    )
    return (
        f'<figure data-role="{role}" data-src="{box}" data-needs="find the angle"{more[0]}>'
        f'<p class="summary">{name} as first read.</p>'
        f'<div class="long">The reader saw {name}.{more[1]}</div></figure>'
    )


FIGURES_ANSWER = (
    "<page_html><p>Look at the figures.</p>"
    + figure_html("alpha")
    + figure_html("beta", "box:40,300,300,500")
    + figure_html("gamma", "box:40,520,300,700", role="decoration")
    + "</page_html><page_report>{}</page_report>"
)
CLOSE_UP = (
    '<figure data-role="diagram" data-src="box:1,1,2,2" data-enough="yes">'
    '<p class="summary">alpha after the close-up.</p>'
    '<div class="long">The close-up saw alpha.</div>'
    '<ul class="facts"><li data-kind="relation" data-basis="printed">B is above A</li></ul>'
    "</figure>"
)


def convert_figures(
    responder: Any, answer: str = FIGURES_ANSWER, **fake: Any
) -> tuple[Any, FakeVisionClient]:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    client = FakeVisionClient(
        budget=budget,
        text_responders={
            "page_reader": lambda request: answer,
            "page_reader_figure": responder,
        },
        **fake,
    )
    out = run.convert_pdf(scan_pdf(), settings=settings(feature_page_reader=True), client=client)
    return out.result, client


def test_each_figure_is_read_again_from_a_close_up_and_replaced_only_by_an_answer_that_parses():
    together = threading.Barrier(2, timeout=10)  # one after the other never gets past this

    def answer(request: VisionRequest) -> str:
        together.wait()
        # alpha gets a finished figure; beta's answer is not a figure the page can use
        return CLOSE_UP if "alpha" in (request.context_text or "") else "I cannot say."

    result, client = convert_figures(answer)
    sent = [r for r in client.requests if r.step == "page_reader_figure"]
    assert len(sent) == 2  # the decoration figure has no call
    assert all(r.free_text and len(r.images) == 1 for r in sent)
    # the reader's figure is the draft
    assert any("alpha as first read" in (r.context_text or "") for r in sent)
    figures = {f.figure.alt: f for f in result.fixes if f.figure is not None and f.figure.crop}
    shipped = figures["alpha after the close-up."]
    assert shipped.figure is not None and shipped.figure.crop is not None
    assert shipped.figure.crop.outcome == "replaced" and shipped.figure.crop.dpi > 0
    assert [c.step for c in shipped.calls] == [
        "page_reader_figure"
    ]  # on the fix, so it is paid for
    assert shipped.figure.first_reading is not None  # kept beside it, for whoever compares them
    assert shipped.figure.first_reading.alt == "alpha as first read."
    assert [f.kind for f in shipped.figure.facts] == ["relation"]
    # What the reader's figure said about itself is not lost to the close-up: its need, its
    # "not enough" (the close-up said "yes"), its note and its doubt.
    assert shipped.figure.needs == "find the angle" and shipped.figure.enough is False
    held = next(e for e in result.elements if e.id == shipped.element_id)
    assert [n.text for n in held.notes] == ["a slip"] and [d.reading for d in held.doubts] == [
        "maybe"
    ]
    stands = figures["beta as first read."]
    assert stands.figure is not None and stands.figure.crop is not None
    assert stands.figure.crop.outcome == "unparsed" and stands.figure.first_reading is None
    # nothing proves the figure the reader called decoration is: it has its words, asks nobody
    decoration = figures["gamma as first read."]
    assert decoration.figure is not None and decoration.figure.crop is not None
    assert decoration.review == "optional"
    assert decoration.figure.crop.outcome == "decoration" and not decoration.calls
    # The student reads the figure once, as the close-up described it; the first reading is not
    # on the page.
    assert "The close-up saw alpha" in result.html and "The reader saw alpha" not in result.html
    assert result.image_pages is not None
    reader = result.image_pages.per_page[0].reader
    assert (reader["figure_close_up_replaced"], reader["figure_close_up_unparsed"]) == (1, 1)
    again = DocumentResult.model_validate_json(result.model_dump_json())
    assert sum(1 for f in again.fixes if f.figure and f.figure.first_reading is not None) == 1


@pytest.mark.parametrize("basis", ["", ' data-basis="estimated"'], ids=["no-word", "estimated"])
def test_a_charts_data_table_survives_the_close_up_and_reaches_the_student(basis):
    """The reader gives a chart's values as a table; the close-up call, whose answer has no
    table of its own, does not lose it. Values not given as printed are written, and the
    caption says they are approximate."""
    table = (
        f'<table class="data"{basis}><thead><tr><th>Year</th><th>Sales</th></tr></thead>'
        "<tbody><tr><td>2019</td><td>4817</td></tr><tr><td>2020</td><td>5926</td></tr></tbody>"
        "</table>"
    )
    answer = (
        '<page_html><figure data-role="plot" data-src="box:40,60,300,260">'
        '<p class="summary">Sales by year.</p><div class="long">A bar chart.</div>'
        f"{table}</figure></page_html><page_report>{{}}</page_report>"
    )
    close_up = (
        '<figure data-role="plot" data-src="box:1,1,2,2">'
        '<p class="summary">Bars of sales by year, after the close-up.</p>'
        '<div class="long">Two bars.</div></figure>'
    )
    result, _ = convert_figures(lambda request: close_up, answer)
    (fix,) = (f for f in result.fixes if f.figure is not None)
    assert fix.figure is not None and fix.figure.alt.endswith("after the close-up.")
    assert fix.figure.crop is not None and fix.figure.crop.outcome == "replaced"
    assert fix.figure.data_table is not None  # the draft's table survived the close-up
    assert "5926" in result.html and "the values are approximate</caption>" in result.html


WORKING = '<p class="summary">Handwritten working.</p><div class="long"></div>'
LINES = " ".join(f"line{n} of the working written out" for n in range(8))  # 40 words
INSIDE = 'data-src="box:850,1050,950,1200"'  # inside the figure's box (pixels of the page picture)
OUTSIDE = 'data-src="box:140,1250,300,1350"'
NEIGHBOUR = 'data-src="box:850,1050,1300,1200"'  # centred in the figure's box, wider than it
TABLE = "<tbody>" + "<tr><td>one</td><td>two</td><td>three</td></tr>" * 12 + "</tbody>"  # 36 words


@pytest.mark.parametrize(
    ("figure", "elsewhere", "asks"),
    [
        (WORKING, "", True),  # nothing else holds its writing
        (
            '<p class="summary">Handwritten working.</p><div class="long">x = 3, so y = 9.</div>',
            "",
            False,
        ),  # its own long text holds it
        (WORKING, f"<p {INSIDE}>{LINES}</p>", False),  # the reader wrote it out beside the picture
        (WORKING, f"<p {INSIDE}>Working for problem 3</p>", True),  # a title is not the writing
        (WORKING, f"<table {INSIDE}>{TABLE}</table>", False),  # the reader placed it as a table
        (WORKING, f"<p {OUTSIDE}>{LINES}</p>", True),  # words that are elsewhere on the page
        (WORKING, f"<p {NEIGHBOUR}>{LINES}</p>", True),  # a neighbour's words, centred inside
        (WORKING, f"<p>{LINES}</p>", True),  # words with no place: they carry the whole page
    ],
    ids=[
        "nothing",
        "long-text",
        "written-out-inside",
        "title-inside",
        "table-inside",
        "elsewhere",
        "neighbour",
        "unplaced",
    ],
)
def test_a_picture_of_writing_the_reader_kept_is_a_decision_only_when_nothing_holds_its_writing(
    figure, elsewhere, asks
):
    answer = (
        '<page_html><figure data-role="text-image" data-src="box:700,900,1100,1400">'
        f"{figure}</figure>{elsewhere}</page_html><page_report>{{}}</page_report>"
    )
    result, _ = convert_figures(lambda request: None, answer)
    (fix,) = (f for f in result.fixes if f.figure is not None)
    assert ("picture_writing_lost" in {c.code for c in fix.failed_checks}) is asks
    assert (fix.review == "required") is asks


@pytest.mark.parametrize(
    ("box", "long", "looks"),
    [
        ("box:100,60,400,120", "", 0),
        ("box:100,60,1100,900", "", 1),  # room for lines of writing the summary may not hold
        ("box:100,60,400,120", "Two words on a shield.", 1),  # the reader had more to say of it
    ],
)
def test_a_logo_whose_words_the_reader_wrote_gets_no_close_up_and_asks_nobody(box, long, looks):
    logo = (
        f'<page_html><p>Hi.</p><figure data-role="text-image" data-src="{box}" data-enough="yes">'
        f'<p class="summary">Logo of the college.</p><div class="long">{long}</div></figure>'
        "</page_html><page_report>{}</page_report>"
    )
    result, client = convert_figures(lambda request: CLOSE_UP, logo)
    assert [r.step for r in client.requests].count("page_reader_figure") == looks
    if not looks:
        assert not triage.decisions(result) and "Logo of the college." in result.html


@pytest.mark.parametrize(
    ("fake", "outcome"),
    [({"text_outcomes": {"page_reader_figure": "cut_off"}}, "cut_off"), ({}, "refused")],
)
def test_a_close_up_that_is_cut_off_or_refused_leaves_the_readers_figure_and_is_counted(
    fake: dict[str, Any], outcome: str
):
    result, _ = convert_figures(lambda request: CLOSE_UP if fake else None, **fake)
    mine = [f for f in result.fixes if f.figure is not None and f.figure.crop is not None]
    assert {f.figure.alt for f in mine if f.figure} == {  # type: ignore[union-attr]
        "alpha as first read.",
        "beta as first read.",
        "gamma as first read.",
    }
    outcomes = sorted(f.figure.crop.outcome for f in mine if f.figure and f.figure.crop)
    assert outcomes == sorted([outcome, outcome, "decoration"])
    assert all(f.figure.first_reading is None for f in mine if f.figure)
    assert "The reader saw alpha" in result.html
    # the reviewer is told once for the page, as a note
    (told,) = (f for f in result.fixes for c in f.checks if c.name == "page_reader.close_ups")
    assert told.element_id == mine[0].element_id
    assert "fallback_answer" not in triage.tier_reasons(told)


def test_every_doubt_the_reader_writes_is_counted_once_and_asks_on_the_block_that_holds_it():
    """A doubt in a heading, a paragraph, a list item, a cell, a figure's summary or fact, a
    note or a formula is one entry on its block, which asks for a decision, but for a figure: its
    description stands for a label nobody could read. A cell keeps its struck words and blank as
    runs. Of a table cut where its headers change, the part with the doubtful cell asks."""
    answer = parse_answer(
        "<page_html>"
        '<h1>Motion <mark class="unsure">fast</mark></h1>'
        '<p>Is <mark class="unsure" data-alt="3|8">5</mark> m/s, and \\(a=\\unsure{2}{3}\\).</p>'
        '<ul><li>Item <mark class="unsure">one</mark></li></ul>'
        '<table><tbody><tr><td><del>9</del> 4 <span class="blank"></span></td>'
        '<td><mark class="unsure" data-alt="7">1</mark></td></tr></tbody></table>'
        "<table><tr><th>A</th><th>B</th></tr><tr><td>2</td><td>2</td></tr><tr><th>A</th>"
        '<th>D</th></tr><tr><td>2</td><td><mark class="unsure" data-alt="8">6</mark></td></tr>'
        "</table>"
        '<figure data-role="diagram"><p class="summary">A box <mark class="unsure">big</mark>.</p>'
        '<ul class="facts"><li>edge <mark class="unsure" data-alt="2">3</mark></li></ul></figure>'
        '<p>Note <span class="tn">a <mark class="unsure">slip</mark></span> here.</p>'
        "</page_html><page_report>{}</page_report>"
    )
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(answer, None),  # type: ignore[arg-type]
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    reader = built.record.reader
    held = sum(len(e.doubts) for e in built.elements)
    assert reader["doubts"] == reader["doubts_raised"] == held == 9
    for element in built.elements:
        if not element.doubts:
            continue
        fix = built.fixes.get(element.id)  # a heading has none yet: the step that makes it asks
        if fix is None:
            assert page_reader_build.DOUBT_REASON in element.reasons, element.kind
        else:
            assert any(c.name == "page_reader.doubt" for c in fix.checks), element.kind
            asks = "optional" if element.kind is Kind.FIGURE else "required"
            assert fix.review == asks, element.kind  # (also once somebody has answered)
    table, whole, part = (f.table for f in built.fixes.values() if f.table is not None)
    asking = [bool(e.doubts) for e in built.elements if e.kind is Kind.TABLE]
    assert asking == [True, False, True] and whole.grid.cells != part.grid.cells
    first = next(c for c in table.grid.cells if (c.row, c.col) == (0, 0))
    assert {r.kind for r in first.runs} == {"deleted", "blank"}


SCRIPT = r"<p>Let \(\unsure{\mathcal{L}}{L}\) be one.</p>"
DIAGRAM = '<figure data-role="diagram"><p class="summary">A box.</p>{}</figure>'
SIGN = '<figure data-role="text-image"><p class="summary">Turn {} off.</p></figure>'
MARK = '<mark class="unsure" data-alt="ten">two</mark>'


@pytest.mark.parametrize(
    ("block", "review"),
    [
        (r"<p>Let \(\unsure{\mathbf{v}}{v}\) be one.</p>", "optional"),
        (SCRIPT, "required"),
        ('<p>It fell 5<mark class="unsure" data-alt="">%</mark> in all.</p>', "required"),
        ('<p>It fell<mark class="unsure" data-alt=".">,</mark> we saw.</p>', "optional"),
        ('<p>It fell 3<mark class="unsure" data-alt=",">.</mark>5 m.</p>', "required"),
        (DIAGRAM.format(f'<ul class="facts"><li>edge {MARK}</li></ul>'), "optional"),
        (DIAGRAM.format(f"<figcaption>Boxes, {MARK} of them.</figcaption>"), "required"),
        (SIGN.format(MARK), "required"),  # the picture's words are what the student reads
        (r'<p data-label="(3)">\[a=b \tag{4}\]</p>', "optional"),
    ],
    ids=["bold", "script", "percent", "comma", "decimal", "label", "caption", "sign", "number"],
)
def test_a_doubt_is_a_decision_only_where_the_other_reading_would_tell_a_student_something_else(
    block: str, review: str
):
    built = page_reader_build.build_page(
        0,
        page_reader_build.Piece(
            parse_answer(f"<page_html>{block}</page_html><page_report>{{}}</page_report>"),
            None,  # type: ignore[arg-type]
        ),
        box=(0.0, 0.0, 612.0, 792.0),
        png=None,
        model="m",
    )
    assert built is not None
    (held,) = [e for e in built.elements if e.doubts]
    assert built.fixes[held.id].review == review


@pytest.mark.parametrize(
    ("first", "close_up", "unread", "reviews"),
    [
        # the close-up is sure of the doubted words, or reads others
        (f"Dose {MARK} mg.", "Dose two mg.", False, {"optional"}),
        (f"Dose {MARK} mg.", "Dose ten mg.", False, {"required"}),
        # a line the reader could not read: the close-up says no more, or has the line
        ("Dose two mg.", "Dose two mg.", True, {"optional", "required"}),
        ("Dose two mg.", "Dose two mg. Never after a meal.", True, {"optional"}),
    ],
    ids=["sure", "other", "still-unread", "read"],
)
def test_what_the_reader_doubted_in_a_picture_of_writing_asks_until_the_close_up_settles_it(
    first: str, close_up: str, unread: bool, reviews: set[str]
):
    sign = (
        '<figure data-role="text-image" data-src="box:10,10,80,40"><p class="summary">A label.</p>'
        '<div class="long">{}</div></figure>'
    )
    report = '{"unreadable": [{"where": "box:20,20,40,24"}]}' if unread else "{}"
    result, _ = convert_figures(
        lambda request: sign.format(close_up),
        f"<page_html>{sign.format(first)}</page_html><page_report>{report}</page_report>",
    )
    assert {f.review for f in result.fixes if f.kind is Kind.FIGURE} == reviews


def test_a_page_that_fails_after_calls_were_made_keeps_those_calls(
    monkeypatch: pytest.MonkeyPatch,
):
    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("the build failed")

    monkeypatch.setattr(page_reader_build, "build_page", broken)
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    client = FakeVisionClient(budget=budget, text_responders={"page_reader": lambda request: CLEAN})
    outcomes = page_reader_pass.read_pages(
        client,
        settings(feature_page_reader=True),
        scan_pdf(),
        [0],
        {},
        box_default=(0, 0, 612, 792),
    )
    assert outcomes[0].reason == "reader_answer_unusable" and outcomes[0].built is None
    assert [c.step for c in outcomes[0].calls] == ["page_reader"]  # paid for, so on the record


def maths_pdf(*, footnote: bool = False) -> bytes:
    """A typed page: sentences around one displayed formula (and a footnote that layout
    finds, its mark raised after the first sentence)."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for line in range(6):
        page.insert_text((72, 100 + 22 * line), f"Cart number {line} runs along the track.")
    page.insert_text((72, 260), "v = d / t", fontsize=14)
    for line in range(4):
        page.insert_text((72, 300 + 22 * line), f"Then cart {line} slows on rough ground.")
    if footnote:
        after = 72 + pymupdf.get_text_length("Cart number 0 runs along the track.", fontsize=11)
        page.insert_text((after, 95), "1", fontsize=7)
        page.insert_text((72, 720), "1 The track is level and dry.", fontsize=8)
    return doc.tobytes()


MATHS_ANSWER = (
    "<page_html><p>Reader words only.</p>"
    "<p>\\[v = \\frac{d}{t}\\]</p></page_html><page_report>{}</page_report>"
)


def last_first(request: VisionRequest) -> dict[str, Any]:
    """A page order answer that holds: every item of the page, alone, the last one first."""
    numbers = [int(n) for n in re.findall(r"^(\d+) \| ", request.context_text or "", re.M)]
    blocks = [{"kind": "paragraph", "items": [n]} for n in reversed(numbers)]
    return {"blocks": blocks, "furniture": []}


def convert_maths(
    answer: str, *, footnote: bool = False, **kw: Any
) -> tuple[Any, FakeVisionClient]:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={"page_reader": lambda request: answer},
        # (`last_first` makes every item a paragraph, the footnote too: the footnote page keeps
        # the fake's default order answer, so layout's note is what is checked)
        responders={} if footnote else {"page_order": last_first},
    )
    pdf = maths_pdf(footnote=footnote)
    out = run.convert_pdf(pdf, settings=settings(**kw), client=fake, options=None)
    return out.result, fake


def test_a_typed_maths_page_is_the_readers_when_it_is_on_and_stays_layouts_otherwise():
    # The decision is the same whatever the setting says: it is recorded on the result.
    off, fake = convert_maths(MATHS_ANSWER)
    assert [(r.page, r.route) for r in off.page_routes] == [(0, "r2")]
    assert not [r for r in fake.requests if r.step == "page_reader"] and off.image_pages is None
    layout_words = " ".join(e.text or "" for e in off.elements)
    assert "Cart number 0" in layout_words
    assert off.page_order.applied_pages == 1  # type: ignore[union-attr]  # in the model's order

    on, fake = convert_maths(MATHS_ANSWER, feature_page_reader=True)
    # the reader builds the page: nobody asks about the order of lines it does not use
    assert [r.step for r in fake.requests] == ["page_reader"]
    assert on.page_routes == off.page_routes
    record = on.image_pages.per_page[0]  # type: ignore[union-attr]
    assert (record.route, record.outcome) == ("page_reader", "converted")
    words = " ".join(e.text or "" for e in on.elements)
    # The lines the reader did not write are back, once each and in their places. The words are
    # the PDF's own, so each has a note and nobody is asked.
    assert "Reader words only." in words and on.html.count("Cart number 3 runs") == 1
    assert words.index("Cart number 0") < words.index("Then cart 3 slows")
    lost = [f for f in on.fixes if any(c.code == "text.lines_added" for c in f.checks)]
    assert len(lost) >= 2 and all(f.optional_note for f in lost)
    assert not [d for d in triage.decisions(on) if d.element_id in {f.element_id for f in lost}]
    # its words were held against its own text layer: it was not read from a picture
    assert "image-page-note" not in on.html
    assert not [n for n in on.notices if n.code == "image_page_converted"]
    assert not [c for f in on.fixes for c in f.checks if c.name.endswith(".no_text_layer")]

    # One short line left out is put back too, but not when the page has it all the same: in a
    # table's cell, or read otherwise than the PDF stores it.
    lines = [f"Cart number {n} runs along the track." for n in range(6)]
    lines += ["v = d / t", *(f"Then cart {n} slows on rough ground." for n in range(4))]
    whole = [f'<p data-src="L{n}">{text}</p>' for n, text in enumerate(lines, 1)]

    def added(page: list[str], left_out: list[dict[str, Any]] | None = None) -> list[str]:
        report = json.dumps({"left_out": left_out or []})
        answer = f"<page_html>{''.join(page)}</page_html><page_report>{report}</page_report>"
        result, _ = convert_maths(answer, feature_page_reader=True)
        back = {f.element_id for f in result.fixes if "text.lines_added" in triage.tier_reasons(f)}
        return [e.text or "" for e in result.elements if e.id in back]

    cell = f'<table class="data"><tbody><tr><td>{lines[2]}</td><td>A</td></tr></tbody></table>'
    misread = '<p data-src="L3">Kart nomber 2 rans olong tha trock.</p>'
    assert added(whole) == []
    assert added([*whole[:2], cell, *whole[3:]]) == []
    assert added([*whole[:2], misread, *whole[3:]]) == []
    assert added([*whole[:2], *whole[3:]]) == [lines[2]]
    # ... and also when the reader names it as left out, or a table that cites it lacks it.
    named = [{"where": "L3", "what": "a sentence", "why": "not needed"}]
    assert added([*whole[:2], *whole[3:]], named) == [lines[2]]
    short = cell.replace(lines[2], "B").replace("<table", '<table data-src="L3"')
    assert added([*whole[:2], short, *whole[3:]]) == [lines[2]]

    # No usable answer: neither layout's version nor another step's stands in for the page.
    failed, fake = convert_maths("not an answer", feature_page_reader=True)
    assert [r.step for r in fake.requests] == ["page_reader", "page_reader"]
    record = failed.image_pages.per_page[0]  # type: ignore[union-attr]
    assert (record.route, record.outcome, record.model) == ("page_reader", "invalid_output", OTHER)
    assert "Cart number 0" in " ".join(e.text or "" for e in failed.elements)

    # A footnote layout found is layout's: the reader numbers the page's elements again, so no
    # part of its reading is written (and announced) as that note.
    def notes(result: DocumentResult) -> int:
        return len(re.findall(r'<[^>]*\brole="doc-footnote"', result.html))

    longer = MATHS_ANSWER.replace("<p>\\[", "<p>Two.</p><p>Three.</p><p>Four.</p><p>\\[")
    assert notes(convert_maths(longer, footnote=True)[0]) == 1  # layout's page: its footnote
    assert notes(convert_maths(longer, footnote=True, feature_page_reader=True)[0]) == 0


def test_the_reader_takes_only_typed_maths_pages_unless_it_is_told_to_take_scans():
    """With the reader on and `page_reader_scans` off, a scanned page of a job that asked for
    scanned pages is read by the image-page pass as with the reader off, and the maths page
    beside it is still the reader's."""
    both = pymupdf.open()
    both.insert_pdf(pymupdf.open(stream=maths_pdf()))
    both.insert_pdf(pymupdf.open(stream=scan_pdf()))
    pdf = both.tobytes()

    def convert_both(**kw: Any) -> tuple[Any, FakeVisionClient]:
        budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
        fake = FakeVisionClient(
            budget=budget,
            text_responders={"page_reader": lambda request: MATHS_ANSWER},
            responders={
                "image_page": lambda request: {"blocks": [block("paragraph", runs=[text("Hi")])]}
            },
        )
        return run.convert_pdf(pdf, settings=settings(**kw), client=fake).result, fake

    def routes(result: Any) -> dict[int, tuple[str, str]]:
        return {r.page: (r.route, r.outcome) for r in result.image_pages.per_page}

    off, _ = convert_both(page_reader_scans=False)
    typed_only, fake = convert_both(feature_page_reader=True, page_reader_scans=False)
    assert routes(typed_only) == {0: ("page_reader", "converted"), 1: ("", "converted")}
    assert [r.step for r in fake.requests].count("page_reader") == 1  # not the scan too
    assert any(r.step == "image_page" for r in fake.requests)
    scan_page = [(e.kind, e.text) for e in typed_only.elements if e.page == 1]
    assert scan_page == [(e.kind, e.text) for e in off.elements if e.page == 1]  # as reader-off
    assert (Kind.PARAGRAPH, "Hi") in scan_page

    everything, fake = convert_both(feature_page_reader=True, page_reader_scans=True)
    assert routes(everything)[1][0] == "page_reader"
    assert [r.step for r in fake.requests].count("page_reader") == 2


def table_pdf() -> bytes:
    """A typed page with no maths: sentences above a ruled table."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for line in range(3):
        page.insert_text((72, 80 + 22 * line), f"Cart number {line} runs along the track.")
    grid_table(page, [["Cart", "Time"], ["one", "2.5"], ["two", "3.1"], ["three", "4.0"]])
    return doc.tobytes()


TABLE_ANSWER = (
    "<page_html><p>Reader words only.</p>"
    "<table><tr><th>Cart</th><th>Time</th></tr><tr><td>one</td><td>2.5</td></tr></table>"
    "</page_html><page_report>{}</page_report>"
)


def test_a_typed_page_with_a_table_is_the_readers_when_it_is_on_and_layouts_otherwise():
    def convert_table(**kw: Any) -> tuple[Any, FakeVisionClient]:
        budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
        fake = FakeVisionClient(
            budget=budget, text_responders={"page_reader": lambda request: TABLE_ANSWER}
        )
        out = run.convert_pdf(table_pdf(), settings=settings(**kw), client=fake, options=None)
        return out.result, fake

    off, fake = convert_table(page_reader_scans=False)
    assert off.page_routes == []
    assert not [r for r in fake.requests if r.step == "page_reader"]
    assert "Cart number 0" in " ".join(e.text or "" for e in off.elements)

    # the reader alone does not take a page with no maths: it is layout's, as with the reader off
    maths_only, fake = convert_table(feature_page_reader=True, page_reader_scans=False)
    assert not [r for r in fake.requests if r.step == "page_reader"]
    assert maths_only.page_routes == []  # and nothing new is stored for it
    assert [(e.kind, e.text) for e in maths_only.elements] == [
        (e.kind, e.text) for e in off.elements
    ]

    # with the setting for these pages it does, scans and the job's image-pages option both off
    on, fake = convert_table(
        feature_page_reader=True, page_reader_typed_pages=True, page_reader_scans=False
    )
    # (a page the reader reads has no table search, so its reason is its text)
    assert [(r.page, r.route) for r in on.page_routes] == [(0, "r3")]
    assert [r.step for r in fake.requests].count("page_reader") == 1
    record = on.image_pages.per_page[0]  # type: ignore[union-attr]
    assert (record.route, record.outcome) == ("page_reader", "converted")
    words = " ".join(e.text or "" for e in on.elements)
    assert "Reader words only." in words
    assert words.count("Cart number 2") == 1  # the sentences its answer lacks are back


@pytest.mark.parametrize(
    ("fake", "cap_usd", "asked", "reason"),
    [
        ({}, 5.0, 1, None),
        (
            {"text_responders": {"page_reader": lambda request: "no page at all"}},
            5.0,
            2,
            "reader_answer_unusable",
        ),
        ({"fail_models": {READS: "api_error"}}, 5.0, 1, "reader_service_failed"),
        ({}, 0.01, 0, "reader_limit_reached"),  # less than one call holds
    ],
)
def test_a_page_the_reader_does_not_build_is_its_picture_its_own_words_and_one_decision(
    fake: dict[str, Any], cap_usd: float, asked: int, reason: str | None
):
    """With every typed page the reader's, a page is one request and no other step asks about it.
    When the reader cannot give a page, whatever the cause, the page is served as its picture with
    the words the PDF stores, and needs one decision. A blank page is not sent."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    for line in range(12):
        page.insert_text((72, 80 + 22 * line), f"Cart number {line} runs along the track.")
    doc.new_page(width=612, height=792)
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=cap_usd, max_calls=100)
    answers = {"text_responders": {"page_reader": lambda request: TABLE_ANSWER}}
    client = FakeVisionClient(budget=budget, **{**answers, **fake})
    on = settings(feature_page_reader=True, page_reader_typed_pages=True, page_reader_scans=False)
    out = run.convert_pdf(doc.tobytes(), settings=on, client=client, options=None).result

    assert [(r.page, r.reason) for r in out.page_routes or []] == [(0, "typed_text")]
    assert [r.step for r in client.requests] == ["page_reader"] * asked
    words = " ".join(e.text or "" for e in out.elements)
    kept = [f for f in out.fixes if f.reason in page_type.UNREAD_BY_READER]
    if reason is None:
        assert "Reader words only." in words and not kept
        return
    assert all(f"Cart number {line} runs" in words for line in range(12))
    assert [f.reason for f in kept] == [reason] and len(triage.decisions(out)) == 1
    assert f'id="{kept[0].element_id}"' in out.html


def typed_page() -> page_type.PageTypeResult:
    return page_type.PageTypeResult(
        kind="text",
        trust="all",
        route="",
        reasons=[],
        text=page_type.TextStats(),
        ink=page_type.InkStats(),
        image_coverage=0.0,
    )


def an_element(kind: Kind, text: str | None = None, reasons: list[str] | None = None) -> Element:
    return Element(
        id="p1-e0",
        kind=kind,
        page=0,
        bbox=(0.0, 0.0, 10.0, 10.0),
        order=0,
        text=text,
        reasons=reasons or [],
    )


PLAIN = an_element(Kind.PARAGRAPH, "plain")
FIGURE = an_element(Kind.FIGURE)
TABLE = an_element(Kind.TABLE, "a b")
GAP = an_element(Kind.PARAGRAPH, f"a {output_chars.GAP} b")  # a glyph the text layer cannot name
EQUATION = an_element(Kind.EQUATION, "x + y")
REGION = an_element(Kind.FIGURE, reasons=[page_type.HANDWRITING_REGION])


@pytest.mark.parametrize(
    ("elements", "kept", "reasons", "scans_off_takes"),
    [
        ([PLAIN], None, ["typed_text"], True),
        ([], None, [], False),  # nothing on it: a blank page, or a page number alone
        ([FIGURE], None, ["typed_figure"], True),
        ([TABLE], None, ["typed_table"], True),
        ([GAP], None, ["text_layer_gaps"], True),
        ([GAP, TABLE, FIGURE], None, ["typed_figure", "typed_table", "text_layer_gaps"], True),
        ([EQUATION, TABLE, FIGURE, GAP], None, ["typed_maths_expression"], True),  # maths wins
        ([REGION], None, ["mixed_handwriting"], False),
        ([REGION, PLAIN], None, ["mixed_handwriting", "typed_text"], True),
        ([REGION, TABLE], None, ["mixed_handwriting", "typed_table"], True),
        ([], page_type.SCANNED_PAGE, ["scanned_page"], False),
        # a scan is the person's own choice, whatever layout made of its text layer
        ([TABLE], page_type.SCANNED_PAGE, ["scanned_page"], False),
    ],
)
def test_every_typed_page_with_something_on_it_is_the_readers_with_scans_off(
    elements: list[Element], kept: str | None, reasons: list[str], scans_off_takes: bool
):
    page = typed_page()
    if kept is not None:
        page = page_type.PageTypeResult(
            kind="scan_no_text",
            trust="none",
            route="",
            reasons=[],
            text=page_type.TextStats(),
            ink=page_type.InkStats(),
            image_coverage=1.0,
        )
    kept_pages = {} if kept is None else {0: kept}
    routes = reader_route.reader_routes({0: page}, kept_pages, elements, typed_pages=True)
    found: list[str] = [reasons_of for r in routes for reasons_of in (r.reason, *r.also)]
    assert found == reasons
    for route in routes:
        assert reader_route.Takes(image_pages=False, scans=False).takes(route) is scans_off_takes
        assert reader_route.Takes(image_pages=True, scans=True).takes(route)
    # without the setting for every typed page, no reason of theirs is given
    plain = reader_route.reader_routes({0: page}, kept_pages, elements)
    assert [code for r in plain for code in (r.reason, *r.also)] == [
        code for code in reasons if reader_route.ROUTES[code] != reader_route.R3
    ]
    assert all(isinstance(r, PageRoute) for r in routes)


def paragraphs_across_pages_pdf() -> bytes:
    """Three typed pages. A paragraph runs from page 1 onto page 2 (the maths page), in the middle
    of a word, and another runs from page 2 onto page 3; every line carries a word of its own."""
    doc = pymupdf.open()

    def lines(page: pymupdf.Page, top: float, words: list[str], end: str) -> None:
        for i, word in enumerate(words):
            tail = end if i == len(words) - 1 else " carts roll along"
            page.insert_text((72, top + 14 * i), f"{word} line of the page{tail}", fontsize=11)

    one = doc.new_page(width=612, height=792)
    lines(one, 100, [f"Zebra{i}" for i in range(8)], " and the wag-")
    two = doc.new_page(width=612, height=792)
    lines(two, 100, ["ons", "Lemur1", "Lemur2"], " on the ramp.")
    lines(two, 170, [f"Mango{i}" for i in range(3)], " in the end.")
    two.insert_text((72, 260), "v = d / t", fontsize=14)
    lines(two, 300, [f"Quince{i}" for i in range(6)], " and then the")
    three = doc.new_page(width=612, height=792)
    lines(three, 100, [f"wombat{i}" if i == 0 else f"Walrus{i}" for i in range(6)], " at last.")
    return doc.tobytes()


def a_page_of_several_paragraphs(goes_on: bool) -> str:
    """An answer of the size and shape the reader gives a maths page, with a table on top. Its first
    and last words are parts of paragraphs that run over the page's breaks; `goes_on` is whether
    it says so."""
    words = [
        "the",
        "cart",
        "crosses",
        "the",
        "ramp",
        "at",
        "a",
        "steady",
        "speed",
        "while",
        "the",
        "timer",
        "runs",
    ]
    paras = "".join(
        f"<p>Reader{n} " + " ".join(words[(n + i) % len(words)] for i in range(40)) + ".</p>"
        for n in range(6)
    )
    return (
        "<page_html><table><tr><th>Cart</th><th>Mass</th></tr><tr><td>A</td><td>2</td></tr></table>"
        + "<p>ons of the reader carry \\(m\\) up the ramp.</p>"
        + paras
        + "<p>\\[v = \\frac{d}{t}\\]</p>"
        + '<p data-src="L8-L13">Reader end of the page and then the</p></page_html>'
        + "<page_report>"
        + json.dumps({"continues_from_previous": goes_on, "continues_to_next": goes_on})
        + "</page_report>"
    )


def test_a_paragraph_over_a_break_beside_a_reader_page_is_joined_when_both_pages_say_so():
    def convert_three(goes_on: bool, **kw: Any) -> tuple[DocumentResult, str]:
        budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
        fake = FakeVisionClient(
            budget=budget,
            text_responders={"page_reader": lambda request: a_page_of_several_paragraphs(goes_on)},
        )
        out = run.convert_pdf(
            paragraphs_across_pages_pdf(), settings=settings(**kw), client=fake, options=None
        )
        return out.result, out.result.html

    def spans(result: DocumentResult) -> list[tuple[int, int]]:
        return [(e.page, e.last_page) for e in result.elements if e.last_page is not None]

    def said(result: DocumentResult, word: str) -> int:
        return " ".join(e.text or "" for e in result.elements).count(word)

    off, _ = convert_three(True)
    assert [(r.page, r.route) for r in off.page_routes] == [(1, "r2")]
    joined, html = convert_three(True, feature_page_reader=True)
    apart, _ = convert_three(False, feature_page_reader=True)
    assert joined.page_routes == off.page_routes
    # Layout's own joins with the reader off; the same two with it on; none when it says no.
    assert spans(off) == spans(joined) == [(0, 1), (1, 2)]
    assert spans(apart) == []
    # Every line of pages 1 and 3 is said once either way; page 2 is
    # the reader's, with the lines it left out.
    for result in (joined, apart):
        assert all(said(result, f"Zebra{i}") == 1 for i in range(8))
        assert said(result, "wombat0") == 1
        assert all(said(result, f"Walrus{i}") == 1 for i in range(1, 6))
        assert all(said(result, f"Mango{i}") == 1 for i in range(3))
        assert all(said(result, f"Quince{i}") == 1 for i in range(6))
        assert said(result, "Reader0") == 1 and said(result, "ons of the reader") == 1
    first = next(e for e in joined.elements if "Zebra0" in (e.text or ""))
    last = next(e for e in joined.elements if "Reader end" in (e.text or ""))
    assert "and the wagons of the reader carry" in (first.text or "")
    assert "and then the wombat0 line" in (last.text or "")
    assert said(apart, "and the wag-") == 1  # as printed
    # The formula of the later part goes with it and keeps its page; every page marker stands.
    (formula,) = [e for e in joined.elements if e.parent_id == first.id]
    assert formula.page == 1 and inline_marker(formula.id) in (first.text or "")
    assert [html.count(f'id="pagebreak-{n}"') for n in (1, 2, 3)] == [1, 1, 1]
    # Page 2 left out takes its own words and formula from both paragraphs and no others, however
    # the join was made; put back, both paragraphs are whole again.
    for result, own in ((off, ("Mango", "Quince")), (joined, ("Reader0", "Reader end"))):
        texts = sorted(e.text or "" for e in result.elements)
        page_edits.omit_page(result, 1, pages=3)
        assert not any(said(result, word) for word in own)
        assert all(said(result, f"Zebra{i}") == 1 for i in range(8))
        assert said(result, "wombat0") == 1
        assert all(said(result, f"Walrus{i}") == 1 for i in range(1, 6))
        assert {e.page for e in result.elements} == {0, 2} and spans(result) == []
        page_edits.restore_page(result, 1)
        assert sorted(e.text or "" for e in result.elements) == texts
        assert spans(result) == [(0, 1), (1, 2)]


@pytest.mark.parametrize(
    ("tail", "under", "head", "joined"),
    [
        ("toward the", "", "far end of the rail.", True),
        # A footnote written as a paragraph: which of the two goes on is not known.
        (
            "toward the",
            "<p>1 See the manual for the mass of each cart</p>",
            "far end of the rail.",
            False,
        ),
        # A word the reader doubts is shown beside its own page.
        (
            "toward the",
            "",
            'far end of the <mark class="unsure" data-alt="nail">rail</mark>.',
            False,
        ),
        # A part somebody has to decide about can be kept as its picture, which is of one page.
        ("[illegible] toward the", "", "far end of the rail.", False),
    ],
)
def test_a_paragraph_over_a_break_between_scans_is_joined_only_when_nothing_is_unclear(
    tail: str, under: str, head: str, joined: bool
):
    def page(html: str, **says: bool) -> str:
        return f"<page_html>{html}</page_html><page_report>{json.dumps(says)}</page_report>"

    answers = iter(
        [
            page(f"<p>The cart rolls {tail}</p>{under}", continues_to_next=True),
            page(f"<p>{head}</p><p>It stops.</p>", continues_from_previous=True),
        ]
    )
    doc = pymupdf.open(stream=scan_pdf())
    doc.insert_pdf(pymupdf.open(stream=scan_pdf()))
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    result = run.convert_pdf(
        doc.tobytes(),
        settings=settings(feature_page_reader=True),
        client=FakeVisionClient(
            budget=budget, text_responders={"page_reader": lambda request: next(answers)}
        ),
        options=ConversionOptions(image_pages=True),
        concurrency=1,
    ).result
    cart = next(e for e in result.elements if "The cart rolls" in (e.text or ""))
    assert ("far end of the rail" in (cart.text or "")) is joined
    # Only a paragraph that needed a decision has a picture of its own to be kept as: any other
    # keeps its words.
    fix = result.fix_for(cart.id)
    if fix is not None and fix.review != "required":
        with pytest.raises(review.ReviewInvalid):
            review.apply_review(result, cart.id, "reject", {})
        fix.status = Status.REJECTED  # a decision stored while the choice was offered
        assert "The cart rolls" in unescape(review.rerender_html(result, {}))
        assert not checked.of_result(result).converted.pictures


@pytest.mark.parametrize(
    ("printed", "head", "joined"),
    [
        (
            "",
            "<ul><li data-src='L1'>far end of the rail.</li><li data-src='L2'>It stops.</li></ul>",
            True,
        ),
        ("", "<p data-src='L1'>far end of the rail.</p>", True),
        (
            "- ",
            "<ul><li data-src='L1'>far end of the rail.</li><li data-src='L2'>It stops.</li></ul>",
            False,
        ),
        (
            "",
            "<ol><li data-src='L1' data-label='2.'>far end of the rail.</li></ol>",
            False,
        ),
    ],
)
def test_a_list_item_over_a_break_is_joined_unless_the_page_prints_a_marker_for_the_rest(
    printed: str, head: str, joined: bool
):
    """The reader writes the rest of an item as an item or as a paragraph; which it is, is what
    the page prints."""
    doc = pymupdf.open()
    for lines in (
        ["- The timer runs on the bench.", "- The cart rolls toward the"],
        [f"{printed}far end of the rail.", "- It stops."],
    ):
        page = doc.new_page(width=612, height=792)
        for i, line in enumerate(lines):
            indent = 0 if line.startswith("- ") else 9
            margin = 72 + 25 * doc.page_count  # (of its own on every page)
            page.insert_text((margin + indent, 100 + 16 * i), line, fontsize=11)

    def answer(html: str, **says: bool) -> str:
        return f"<page_html>{html}</page_html><page_report>{json.dumps(says)}</page_report>"

    first = (
        "<ul><li data-src='L1'>The timer runs on the bench.</li>"
        "<li data-src='L2'>The cart rolls toward the</li></ul>"
    )
    answers = iter(
        [answer(first, continues_to_next=True), answer(head, continues_from_previous=True)]
    )
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    result = run.convert_pdf(
        doc.tobytes(),
        settings=settings(feature_page_reader=True, page_reader_typed_pages=True),
        client=FakeVisionClient(
            budget=budget, text_responders={"page_reader": lambda request: next(answers)}
        ),
        options=None,
        concurrency=1,
    ).result
    cart = next(e for e in result.elements if "The cart rolls" in (e.text or ""))
    assert ("far end of the rail" in (cart.text or "")) is joined
    assert cart.kind is Kind.LIST_ITEM


@pytest.mark.parametrize(
    ("caption", "rows", "headers"),
    [
        ("", [["S3", "4.1", "9.0"], ["S4", "5.2", "9.9"]], 6),
        ("", [["Sample", "Mass (g)", "Volume (mL)"], ["S3", "4.1", "9.0"]], 6),  # printed again
        ("", [["S3", "4.1"], ["S4", "5.2"]], 3),  # other columns
        ("Table 2: Densities", [["S3", "4.1", "9.0"], ["S4", "5.2", "9.9"]], 3),  # another table
    ],
)
def test_a_table_over_a_page_break_keeps_its_column_headers_and_another_table_does_not_get_them(
    caption: str, rows: list[list[str]], headers: int
):
    head = ["Sample", "Mass (g)", "Volume (mL)"]
    pages = [
        ("Table 1: Measured samples", [head, ["S1", "2.1", "7.0"], ["S2", "3.4", "8.1"]]),
        (caption, rows),
    ]
    doc = pymupdf.open()
    answers = []
    for number, (title, lines) in enumerate(pages):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 80), title, fontsize=11)
        for r, line in enumerate(lines):
            for c, word in enumerate(line):
                page.insert_text((72 + 120 * c, 100 + 20 * r), word, fontsize=11)
        html = f"<caption>{title}</caption>" if title else ""
        for line in lines:
            tag = "th" if line == head else "td"
            html += "<tr>" + "".join(f"<{tag}>{word}</{tag}>" for word in line) + "</tr>"
        says = {"continues_to_next": number == 0, "continues_from_previous": number == 1}
        answers.append(
            f"<page_html><table>{html}</table></page_html>"
            f"<page_report>{json.dumps(says)}</page_report>"
        )
    asked = iter(answers)
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    html = run.convert_pdf(
        doc.tobytes(),
        settings=settings(feature_page_reader=True, page_reader_typed_pages=True),
        client=FakeVisionClient(
            budget=budget, text_responders={"page_reader": lambda request: next(asked)}
        ),
        options=None,
        concurrency=1,
    ).result.html
    assert html.count("<table") == 2
    assert html.count('<th scope="col">') == headers
    assert ("Table 1: Measured samples, continued" in html) is (headers == 6)


def test_a_maths_page_of_another_size_is_built_in_its_own_frame():
    doc = pymupdf.open()  # a slide: 960 x 540, not US letter
    page = doc.new_page(width=960, height=540)
    for i in range(4):
        page.insert_text((60, 100 + 22 * i), f"Slide cart {i} runs along the track.", fontsize=14)
    page.insert_text((60, 260), "v = d / t", fontsize=18)
    page.draw_rect(pymupdf.Rect(500, 20, 940, 520), color=(0, 0, 0), fill=(0.2, 0.4, 0.8))

    def answer(request: VisionRequest) -> str:
        # the figure fills the right half of the picture the reader was shown (its pixels)
        width, height = Image.open(io.BytesIO(request.images[0])).size
        right = figure_html("alpha", f"box:{width // 2},0,{width},{height}")
        return (
            f"<page_html><p>Reader words only.</p>{right}</page_html>"
            "<page_report>{}</page_report>"
        )

    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={"page_reader": answer, "page_reader_figure": lambda r: ""},
    )
    out = run.convert_pdf(
        doc.tobytes(), settings=settings(feature_page_reader=True), client=fake, options=None
    )
    assert [(r.page, r.route) for r in out.result.page_routes] == [(0, "r2")]
    (figure,) = (
        e for e in out.result.elements if e.kind is Kind.FIGURE and "image page" in e.reasons
    )
    x0, y0, x1, y1 = figure.bbox
    # (trimmed to the ink drawn in it: inside the right half of the slide, not in a letter frame)
    assert x0 >= 480.0 and x1 <= 960.0 and y0 >= 0.0 and y1 <= 540.0
    assert (x1 - x0, y1 - y0) == pytest.approx((440.0, 500.0), abs=40.0)


class KeptAnswers(dict[str, Any]):
    """The answers an earlier run of the same document kept (`pipeline.run.StepCache`)."""

    answer = dict.get
    keep = dict.__setitem__

    def lookup(self, element: Any, key: str) -> None:
        return None

    def store(self, element: Any, key: str, fix: Any) -> None: ...


def second_look(answer: str, kept: Any = None) -> Any:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={"page_reader": lambda r: CLEAN, "second_look": lambda r: answer},
    )
    on = settings(feature_page_reader=True, feature_second_look=True)
    return run.convert_pdf(scan_pdf(), settings=on, client=fake, step_cache=kept), fake


def test_an_error_the_second_look_names_asks_for_a_decision_and_leaves_the_page_as_it_was():
    """The finished page goes back with its picture. What is said to be wrong stands on the block
    whose words it quotes, as a required decision with the picture that "Keep as image" needs; the
    student's page does not change. One entry of an odd shape does not cost the others. With an
    answer that cannot be used the page stands, an optional note says it was not checked, and the
    next run asks again. More errors than the cards hold are said to be there."""
    named = {
        "view": "both",
        "line": 1,
        "version_says": "Second part",
        "page_shows": "Second chapter",
        "why": "Another part is named.",
        "sure": "likely",
    }
    odd = {"line": None, "version_says": None, "why": None, "sure": "Certain"}
    out, fake = second_look(f"<answer>{json.dumps({'errors': [odd, named]})}</answer>")
    (asked,) = (r for r in fake.requests if r.step == "second_look")
    assert len(asked.images) == 1 and "Second part" in (asked.context_text or "")
    stored = DocumentResult.model_validate_json(out.result.model_dump_json())
    (wrong,) = (e for e in stored.elements if e.findings)
    assert "part" in (wrong.text or "") and wrong.findings[0].page_shows == "Second chapter"
    (decision,) = (d for d in triage.decisions(stored) if "second_look" in d.reasons)
    assert decision.element == wrong.id and wrong.id in out.crops
    for errors, more in (([odd, named], True), ([named] * 13, True), ([named] * 12, False)):
        told, _ = second_look(f"<answer>{json.dumps({'errors': errors})}</answer>")
        assert ("second_look_more" in [n.code for n in told.result.notices]) is more

    kept = KeptAnswers()
    unread, _ = second_look("no answer here", kept)
    _, again = second_look("no answer here", kept)
    assert [r.step for r in again.requests] == ["second_look"]
    assert unread.result.html == out.result.html and "chapter" not in out.result.html
    assert not any(e.findings for e in unread.result.elements)
    assert "second_look_missing" in [n.code for n in unread.result.notices]


@pytest.mark.parametrize("looked", [False, True])
def test_pages_neither_check_could_look_at_are_one_required_question(looked, monkeypatch):
    """The comparison with the page's own text breaks on two pages in a row. With no second look
    either they are one decision; with one, or with only the second look missing, a note."""
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page().insert_text((72, 100), "Water the plants every day.", fontsize=14)
    whole = layout.check_page

    def compare(pdf: bytes, page: int) -> Any:
        if page < 2:
            raise RuntimeError
        return whole(pdf, page)

    monkeypatch.setattr(layout, "check_page", compare)
    answer = '<answer>{"errors": []}</answer>' if looked else "no answer here"
    fake = FakeVisionClient(
        budget=JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100),
        text_responders={
            "page_reader": lambda r: "<page_html><p>Water the plants every day.</p></page_html>",
            "second_look": lambda r: answer,
        },
    )
    on = settings(feature_page_reader=True, page_reader_typed_pages=True, feature_second_look=True)
    result = run.convert_pdf(doc.tobytes(), settings=on, client=fake).result
    asked = [(d.page, d.members) for d in triage.decisions(result)]
    assert asked == ([] if looked else [(0, 2)])
    noted = [n.page for n in result.notices if n.code == "second_look_missing"]
    assert noted == ([0, 1] if looked else [0, 1, 2])


def test_the_second_look_gets_the_very_picture_the_page_was_read_from(monkeypatch):
    """Each page is compared with its own picture, the one the reader was sent, and no page but
    the last is drawn again for it."""
    names = ["Alpha", "Bravo", "Carol"]
    doc = pymupdf.open()
    for name in names:
        doc.new_page().insert_text((72, 100), f"{name} is the subject of this page.", fontsize=14)
    drawn: list[int] = []
    draw = access.render_page_at
    monkeypatch.setattr(
        access, "render_page_at", lambda pdf, page, **k: drawn.append(page) or draw(pdf, page, **k)
    )

    def name_in(request: VisionRequest) -> str:
        return next(name for name in names if name in (request.context_text or ""))

    fake = FakeVisionClient(
        budget=JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100),
        text_responders={
            "page_reader": lambda r: f"<page_html><p>{name_in(r)} is the subject.</p></page_html>",
            "second_look": lambda r: '<answer>{"errors": []}</answer>',
        },
    )
    on = settings(feature_page_reader=True, page_reader_typed_pages=True, feature_second_look=True)
    run.convert_pdf(doc.tobytes(), settings=on, client=fake)
    sent = {
        step: {name_in(r): r.images for r in fake.requests if r.step == step}
        for step in ("page_reader", "second_look")
    }
    assert sorted(sent["second_look"]) == names and sent["second_look"] == sent["page_reader"]
    assert sorted(drawn) == [0, 1, 2, 2]


def test_a_scanned_page_is_routed_to_the_reader_and_a_typed_page_beside_it_is_not():
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
    )
    out = run.convert_pdf(scan_pdf(typed_first=True), settings=settings(), client=fake)
    assert [(r.page, r.route, r.reason) for r in out.result.page_routes] == [
        (1, "r1", "scanned_page")
    ]
    stored = DocumentResult.model_validate_json(out.result.model_dump_json())
    assert stored.page_routes == out.result.page_routes


# ------------------------------------------------------------- what each producer's page keeps
#
# Four things make a page's elements: layout (a typed PDF), the image-page reader, the page
# reader, and a person's edit. Each is built through `run.convert_pdf` (or the review edit that
# follows it), and its student page is read four ways: the HTML, the Word file, the EPUB and
# Listen. A capability is a kind of element or a field; each producer either makes it, and every
# surface must carry it, or the cell is in `CANNOT` with the reason it has no source there.

SURFACES = ("html", "word", "epub", "listen")
KINDS = (
    "paragraph", "heading", "list_item", "equation", "table_cell", "figure", "figure_details",
    "algorithm", "program", "footnote_glossary",
)  # fmt: skip
FIELDS = ("notes", "doubts", "medium", "styles", "struck", "blanks", "page_label")


def said(*words: str) -> dict[str, tuple[str, ...]]:
    """Words every surface must say; "raw:" needles are looked for in its markup instead."""
    return {surface: words for surface in SURFACES}


MATRIX_ANSWER = (
    "<page_html>"
    "<h1>Kettle chapter</h1>"
    "<p>Plain <strong>bold</strong> <em>slanted</em> <code>mono</code> <mark>lit</mark> "
    '<del>struck</del> <span class="blank">___</span> <span class="checkbox">x</span> end. '
    '<span class="tn" data-kind="look">margin note</span></p>'
    '<p>Pour <mark class="unsure" data-alt="three">five</mark> cups.</p>'
    '<p data-medium="handwritten">Pencil words.</p>'
    '<ol><li data-label="(a)">First item</li><li>Second item</li>'
    '<li data-medium="handwritten">Pencil item</li></ol>'
    "<p>\\[ a = b + c \\]</p>"
    '<table class="data"><thead><tr><th>cup</th><th>count</th></tr></thead><tbody><tr>'
    '<td>tea \\(q\\)</td><td>cellword <span class="tn" data-kind="look">cell look</span></td></tr>'
    "</tbody></table>"
    '<figure data-role="plot" data-enough="no" data-needs="read the slope">'
    '<figcaption>Fig 1 Steam <span class="blank">___</span> capword</figcaption>'
    '<p class="summary">A rising line.</p>'
    '<div class="long">It rises from zero.<ul><li>stem<ul><li>leaf</li></ul></li></ul></div>'
    '<ul class="facts"><li data-kind="label" data-basis="printed">axis t</li>'
    '<li data-kind="value" data-basis="estimated">about 3 at the end</li></ul></figure>'
    '<pre data-kind="algorithm">for x in xs do\n  y = x\nend for</pre>'
    '<pre data-kind="program">x = 1\nprint(x)</pre>'
    "<aside>Footnote words.</aside>"
    "<dl><dt><code>Term</code> \\(m \\times n\\) "
    '<span class="tn" data-kind="look">term look</span></dt>'
    "<dd>Meaning words.</dd></dl>"
    "</page_html>"
    '<page_report>{"page_label": "LABEL"}</page_report>'
)
STYLES = {
    "html": ("raw:<strong>bold</strong>", "raw:<em>slanted</em>", "raw:<code>mono</code>"),
    "epub": ("raw:<strong>bold</strong>", "raw:<em>slanted</em>", "raw:<code>mono</code>"),
    "word": (
        "re:<w:b />.{0,80}>bold<",
        "re:<w:i />.{0,80}>slanted<",
        "re:VerbatimChar.{0,80}>mono<",
    ),
}  # fmt: skip


def figure_fields(result: DocumentResult) -> str | None:
    """The figure's role, need and "not enough" are on its decision, which asks a person."""
    fix = next((f for f in result.fixes if f.figure is not None and f.figure.role), None)
    ok = fix is not None and fix.figure is not None and fix.review == "required"
    ok = ok and (fix.figure.role, fix.figure.needs, fix.figure.enough) == (  # type: ignore[union-attr]
        "plot",
        "read the slope",
        False,
    )
    return None if ok else "the figure's role, need and enough on its decision"


def raised_doubt(result: DocumentResult) -> str | None:
    """A doubt of the reader's is a decision (a check that asks) on the block that holds it."""
    held = {e.id for e in result.elements if e.doubts}
    asked = {
        f.element_id for f in result.fixes if any(c.name == "page_reader.doubt" for c in f.checks)
    }
    return None if held and held <= asked else "a decision for each doubt"


READER = {
    "heading": [said("Kettle chapter")],
    "paragraph": [said("Plain")],
    "list_item": [said("First item", "Second item")],
    "equation": [
        {
            "html": ("raw:<math",),
            "epub": ("raw:<math",),
            "word": ("raw:<m:oMath",),
            "listen": ("Equation: a equals b plus c",),
        }
    ],
    "table_cell": [said("cellword"), {"listen": ("tea q",)}],
    "figure": [
        {
            "html": ('raw:alt="A rising line."',),
            "epub": ('raw:alt="A rising line."',),
            "word": ('raw:descr="A rising line."',),
            "listen": ("A rising line.",),
        },
    ],
    "figure_details": [
        said("It rises from zero.", "stem", "leaf", "axis t", "about 3 at the end"),
        {"html": ("raw:<li>stem<ul><li>leaf</li></ul></li>",)},  # a tree is read as a tree
        figure_fields,
    ],
    "algorithm": [said("for x in xs do")],
    "program": [said("print(x)")],
    "footnote_glossary": [
        said("Footnote words.", "Meaning words."),
        {"html": ("term look end note Meaning words.",), "listen": ("m times n",)},
    ],
    "notes": [said("Transcriber's note: margin note end note", "cell look end note")],
    "doubts": [said("five"), raised_doubt],
    "medium": [
        said("Handwritten:", "Pencil words.", "Printed:"),
        {"listen": ("Handwritten: Pencil item",)},
    ],
    "styles": [STYLES],
    "struck": [said("deleted: struck end deleted")],
    "blanks": [said("blank", "Checkbox, not checked:", "Fig 1 Steam blank capword")],
    "page_label": [
        said("Page 4"),
        {"html": ("Show the original page 4",)},  # the number on the page, not its place in the PDF
    ],
}


def bars_pdf(pages: int) -> bytes:
    """Pages that are a picture of n + 1 dark bars each, so a request names its page."""
    out = pymupdf.open()
    for n in range(pages):
        picture = png_of([(40, 60 + 80 * i, 560, 100 + 80 * i) for i in range(n + 1)])
        out.new_page(width=612, height=792).insert_image(
            pymupdf.Rect(0, 0, 612, 792), stream=picture
        )
    return out.tobytes()


def page_index(request: VisionRequest) -> int:
    """The 0-based page a request is for: the number of bars in its picture, less one."""
    image = Image.open(io.BytesIO(request.images[0])).convert("L")
    column = [image.getpixel((image.width // 2, y)) < 128 for y in range(image.height)]  # type: ignore[operator]
    return sum(1 for was, now in zip([False, *column], column, strict=False) if now and not was) - 1


def matrix_page_reader() -> Any:
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget,
        text_responders={
            "page_reader": lambda request: MATRIX_ANSWER.replace(
                "LABEL", str(3 + page_index(request))
            )
        },
    )
    return run.convert_pdf(bars_pdf(3), settings=settings(feature_page_reader=True), client=fake)


def matrix_image_page() -> Any:
    blocks = [
        block("heading", level=1, runs=[text("Kettle chapter")]),
        block("paragraph", runs=[text("Plain words with "), math("a = b")]),
        block("list_item", marker="(a)", runs=[text("First item")]),
        block("list_item", marker="(b)", runs=[text("Second item")]),
        block("equation", latex="a = b + c"),
        block("table", rows=[{"cells": [cell("cup", "col"), cell("count", "col")]},
                             {"cells": [cell("tea"), cell("cellword")]}]),
        block("figure", description="A rising line.", caption="Fig 1 Steam"),
    ]  # fmt: skip
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(
        budget=budget, responders={"image_page": lambda request: {"blocks": blocks}}
    )
    return run.convert_pdf(scan_pdf(3), settings=settings(), client=fake)


def matrix_layout() -> Any:
    def fill(page: pymupdf.Page) -> None:
        put = page.insert_text
        put((72, 90), "Kettle chapter", fontsize=20, fontname="hebo")
        for n, line in enumerate(
            ("Plain sentence long enough to make a paragraph.", "It goes on for a second line.")
        ):
            put((72, 130 + 14 * n), line, fontsize=11, fontname="helv")
        put((72, 170), "1. First item", fontsize=11, fontname="helv")
        put((72, 184), "2. Second item", fontsize=11, fontname="helv")
        put((72, 220), "Algorithm 1 Count cups", fontsize=11, fontname="helv")
        steps = ["input: a tray", "count = 0", "for x in xs do", " if x is full then",
                 "  count = count + 1", " end if", "end for", "return count"]  # fmt: skip
        for n, step in enumerate(steps):
            indent = len(step) - len(step.lstrip())
            put((72 + 11 * indent, 234 + 14 * n), step.strip(), fontsize=11, fontname="helv")
        for n, line in enumerate(("x = 1", "for i in range(3):", "    print(x)")):
            put((72, 380 + 13 * n), line, fontsize=10, fontname="cour")
        lead = "Water boils at one hundred degrees"
        put((72, 520), lead, fontsize=11, fontname="helv")
        put(
            (72 + pymupdf.get_text_length(lead, fontname="helv", fontsize=11) + 0.5, 515),
            "1",
            fontsize=7,
        )
        put(
            (72 + pymupdf.get_text_length(lead, fontname="helv", fontsize=11) + 5, 520),
            " at sea level.",
            fontsize=11,
        )
        page.draw_line((72, 720), (200, 720))
        put((72, 735), "1 Footnote words.", fontsize=8)
        rows = [["cup", "count", "mark"], ["tea", "cellword", "ok"], ["jug", "two", "no"]]
        grid_table(page, rows, x0=72.0, y0=560.0)

    doc = pymupdf.open()
    fill(doc.new_page(width=612, height=792))
    doc.new_page(width=612, height=792).insert_text((72, 100), "Closing page words.", fontsize=11)
    doc.set_page_labels([{"startpage": 0, "prefix": "", "style": "D", "firstpagenum": 4}])
    budget = JobBudget(guard=InMemorySpendGuard(cap_usd=5.0), max_usd=5.0, max_calls=100)
    fake = FakeVisionClient(budget=budget)
    return run.convert_pdf(doc.tobytes(), settings=settings(), client=fake)


EDITED = (Kind.HEADING, Kind.PARAGRAPH, Kind.LIST_ITEM)


def matrix_review() -> Any:
    """The page reader's page, after a person has changed the words of each block that holds
    words (the notes, doubts, styles, struck words and blanks are on those blocks)."""
    out = matrix_page_reader()
    result = out.result
    for element in list(result.elements):
        if element.page == 1 and element.kind in EDITED and element.display != "inline":
            fix = result.fix_for(element.id)
            words = page_edits.friendly_text(result, element, fix)
            page_edits.edit_text(result, element.id, f"Edited {words}")
    result.html = review.rerender_html(result, out.crops)
    return out


# What a producer says where its page's words are not the page reader's.
WORDS = {
    "layout": {
        "footnote_glossary": [said("Footnote words.")],
        "table_cell": [said("cellword")],
        "page_label": [said("Page 4")],  # (it keeps no picture of the page)
    },
    "image_page": {"table_cell": [said("cellword")]},
}
CANNOT = {
    "layout": {
        "equation": "layout finds the box; the reading is the equation step's, a model call",
        "figure": "layout finds the picture; its description is the figure step's, a model call",
        "figure_details": "role, needs, facts and long description come only from the page reader",
        "notes": "a PDF's text layer holds no note of the transcriber's",
        "doubts": "doubts are the reader's marks on words it could not read",
        "medium": "a typed PDF has no handwriting; the medium is the reader's word",
        "styles": "bold, colour and raised runs are layout's own fields, not letter-style runs",
        "struck": "a text layer has no strike mark",
        "blanks": "a text layer has no blank or checkbox mark",
    },
    "image_page": {
        "figure_details": "its figure block has a description and a caption, nothing more",
        "algorithm": "its block kinds are heading, paragraph, list item, equation, figure, table",
        "program": "its block kinds are heading, paragraph, list item, equation, figure, table",
        "footnote_glossary": "its block kinds do not include them",
        "notes": "no note field in its block",
        "doubts": "its confidence word makes a decision of its own, not a reader's doubt",
        "medium": "no medium field in its block",
        "styles": "its runs are text or math only",
        "struck": "its runs are text or math only",
        "blanks": "its runs are text or math only",
        "page_label": "no report beside the blocks, and a scan has no text layer to read it from",
    },
    "page_reader": {},
    "review": {},
}
PRODUCERS = {
    "layout": matrix_layout,
    "image_page": matrix_image_page,
    "page_reader": matrix_page_reader,
    "review": matrix_review,
}


def surfaces(html: str) -> dict[str, tuple[str, str]]:
    """Each surface's (markup, plain words)."""
    word = zipfile.ZipFile(io.BytesIO(export_docx(html).data))
    docx = " ".join(  # (a footnote is a Word footnote, kept in its own part)
        word.read(name).decode()
        for name in ("word/document.xml", "word/footnotes.xml")
        if name in word.namelist()
    )
    epub = export_epub(html).content
    spoken = " ".join(item.say for item in listen.build_transcript(html))

    def plain(markup: str, join: str) -> str:
        words = re.sub(r"<[^>]+>", join, re.sub(r"</w:p>", " ", markup))
        return " ".join(unescape(words).replace("\u2019", "'").split())

    return {
        "html": (html, plain(html, " ")),
        "word": (docx, plain(docx, "")),
        "epub": (epub, plain(epub, " ")),
        "listen": (spoken, " ".join(spoken.replace("\u2019", "'").split())),
    }


def missing(result: DocumentResult, probes: list[Any]) -> list[str]:
    seen = surfaces(result.html)
    out = []
    for probe in probes:
        if callable(probe):
            if problem := probe(result):
                out.append(problem)
            continue
        for surface, needles in probe.items():
            markup, words = seen[surface]
            for needle in needles:
                if needle.startswith("raw:"):
                    found = needle[4:] in markup
                elif needle.startswith("re:"):
                    found = re.search(needle[3:], markup, re.DOTALL) is not None
                else:
                    found = needle in words
                if not found:
                    out.append(f"{surface}: {needle}")
    return out


@pytest.mark.parametrize("producer", list(PRODUCERS))
def test_every_producer_keeps_what_it_makes_through_html_word_epub_and_listen(producer: str):
    cannot = CANNOT[producer]
    assert set(cannot) <= {*KINDS, *FIELDS} and set(READER) == {*KINDS, *FIELDS}
    expected = {name: probes for name, probes in READER.items() if name not in cannot}
    expected |= WORDS.get(producer, {})
    result = PRODUCERS[producer]().result
    lost = {name: found for name, probes in expected.items() if (found := missing(result, probes))}
    assert not lost, lost


@pytest.mark.parametrize(
    ("fake", "asked", "ended"),
    [
        ({"fail_models": {READS: "refused"}}, [READS, OTHER], None),
        ({"fail_models": {READS: "refused", OTHER: "refused"}}, [READS, OTHER], "refused"),
        (  # the other model has answered: nobody is left to ask
            {"fail_models": {READS: "refused"}, "text_outcomes": {"page_reader": "cut_off"}},
            [READS, OTHER],
            "invalid_output",
        ),
    ],
)
def test_a_page_its_model_refuses_is_asked_once_of_another_and_recorded_under_it(
    fake: dict[str, Any], asked: list[str], ended: str | None
):
    client = FakeVisionClient(
        text_responders={
            "page_reader": lambda request: FIGURES_ANSWER,
            "page_reader_figure": lambda request: CLOSE_UP,
        },
        **fake,
    )
    outcome = page_reader_pass.read_pages(
        client,
        settings(anthropic_step_models={"page_reader": READS}),
        scan_pdf(),
        [0],
        {},
        box_default=(0, 0, 612, 792),
    )[0]
    reader = [r for r in client.requests if r.step == "page_reader"]
    assert [r.model for r in reader] == [c.model for c in outcome.calls] == asked
    assert reader[0] == dataclasses.replace(reader[1], model=READS)  # the reader's own request
    assert (outcome.outcome, outcome.model) == (ended or "converted", OTHER)
    assert (outcome.built is not None) is (ended is None)
    if outcome.built is not None:
        assert {r.model for r in client.requests if r.step == "page_reader_figure"} == {OTHER}


@pytest.mark.parametrize(
    ("view", "sure", "asks"),
    [
        ("listen", "likely", False),
        ("listen", "certain", True),
        ("listen", "Very certain.", True),
        ("text", "likely", True),
    ],
)
def test_an_unsure_finding_about_the_spoken_words_alone_is_a_note(view, sure, asks):
    """The picture settles what a page has, not how it is best said. A person who corrects the
    words has answered the note."""
    named = {
        "view": view,
        "line": 1,
        "version_says": "Second part",
        "page_shows": "Second chapter",
        "why": "It is heard as another part.",
        "sure": sure,
    }
    out, _ = second_look(f"<answer>{json.dumps({'errors': [named]})}</answer>")
    (noted,) = (e for e in out.result.elements if e.findings)
    fix = next(f for f in out.result.fixes if f.element_id == noted.id)
    assert triage.tier_for(fix) == ("required" if asks else "optional")
    # A sign or the header of a value can be wrong in the spoken words alone: that is no wording.
    (finding,) = noted.findings
    for kind in (Kind.EQUATION, Kind.TABLE):
        assert triage.finding_asks(finding, noted.model_copy(update={"kind": kind}))
    formula = noted.model_copy(update={"text": f"So {inline_marker('p1-e9')} holds."})
    assert triage.finding_asks(finding, formula)
    page_edits.edit_text(out.result, noted.id, (noted.text or "").replace("part", "chapter"))
    assert (fix.status, fix.reviewed) == (Status.EDITED, True)
