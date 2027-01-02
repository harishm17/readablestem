"""LaTeXML's XHTML as the document model (`readablestem.source.ltx_reader`), on XHTML written by
hand: no LaTeXML and no sandbox needed. The same code on LaTeXML's real output is in
tests/test_source_convert.py."""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.core.types import Element, Kind, Status
from readablestem.source import ltx_reader as reader
from source_support import png_bytes

XHTML = "http://www.w3.org/1999/xhtml"
MML = "http://www.w3.org/1998/Math/MathML"


def page(body: str, lang: str = "en") -> bytes:
    return (
        f'<?xml version="1.0" encoding="utf-8"?><html xmlns="{XHTML}" lang="{lang}">'
        f"<head><title>t</title></head><body>{body}</body></html>"
    ).encode()


def math(alt: str, inner: str, display: str = "inline") -> str:
    return (
        f'<math xmlns="{MML}" class="ltx_Math" alttext="{alt}" display="{display}">{inner}</math>'
    )


X_SQ = math("x^{2}", "<msup><mi>x</mi><mn>2</mn></msup>")


def read(body: str, tmp_path: Path, **kwargs) -> reader.Reading:
    return reader.read(page(body), tmp_path, **kwargs)


def kinds(result: reader.Reading) -> list[str]:
    return [e.kind.value for e in result.elements]


def test_headings_paragraphs_and_the_document_title(tmp_path):
    result = read(
        '<h1 class="ltx_title ltx_title_document">The Title</h1>'
        '<div class="ltx_section"><h2 class="ltx_title ltx_title_section">'
        '<span class="ltx_tag ltx_tag_section">1 </span>Intro</h2>'
        '<div class="ltx_para"><p class="ltx_p">Plain  text\nhere.</p></div></div>',
        tmp_path,
    )
    assert result.title == "The Title"
    assert kinds(result) == ["heading", "heading", "paragraph"]
    assert [e.text for e in result.elements] == ["The Title", "Intro", "Plain text here."]
    levels = [result.fixes[e.id].heading.level for e in result.elements[:2]]
    assert levels == [1, 2]
    assert all(result.fixes[e.id].status is Status.ACCEPTED for e in result.elements[:2])
    assert result.lang == "en"
    assert reader.read(page('<p class="ltx_p">x</p>', lang="fr"), tmp_path).lang == "fr"


def test_an_inline_formula_is_an_exact_equation_with_a_marker(tmp_path):
    result = read(f'<p class="ltx_p">Then {X_SQ} holds.</p>', tmp_path)
    paragraph, equation = result.elements
    assert paragraph.text == f"Then \u27e6{equation.id}\u27e7 holds."
    assert (equation.kind, equation.display, equation.parent_id) == (
        Kind.EQUATION,
        "inline",
        paragraph.id,
    )
    fix = result.fixes[equation.id]
    assert fix.status is Status.ACCEPTED and fix.review == "none" and fix.confidence == 1.0
    assert fix.equation is not None
    assert fix.equation.latex == "x^{2}" and "<msup>" in fix.equation.mathml
    assert "class=" not in fix.equation.mathml  # through the sanitiser: only allowed attributes
    assert fix.equation.speech  # read aloud like any equation
    assert fix.calls == []  # nothing was asked of a model


# an equation's own number, and the one number of `aligned` alone in an `equation`
@pytest.mark.parametrize("tag", ["ltx_tag_equation", "ltx_tag_equationgroup"])
def test_a_display_equation_keeps_its_number(tmp_path, tag):
    number = f"(3{math('*', '<mo>*</mo>')})"  # `\tag{3$*$}`: the formula in it is the number's
    body = (
        '<table class="ltx_equation ltx_eqn_table"><tbody><tr class="ltx_equation">'
        f"<td>{math('v=at', '<mi>v</mi><mo>=</mo><mi>a</mi><mi>t</mi>', 'inline')}</td>"
        f'<td><span class="ltx_tag {tag}">{number}</span></td></tr></tbody></table>'
    )
    result = read(body, tmp_path)
    [equation] = result.elements
    assert equation.display == "block" and equation.equation_label == "(3*)"
    fix = result.fixes[equation.id]
    assert fix.equation is not None and 'display="block"' in fix.equation.mathml
    assert fix.equation.latex == "v=at"


# `y`: a second equation in the row (`x &= 1 & y &= 2`); `x>0`: a condition after an empty column
# (`x &= 1 && x>0`)
@pytest.mark.parametrize("side", ["right", "left"])
def test_an_aligned_row_joins_its_cells_into_one_equation_and_keeps_two_apart(tmp_path, side):
    body = (
        '<table class="ltx_equationgroup"><tbody><tr class="ltx_equation">'
        f"<td class='ltx_align_right'>{math('x', '<mi>x</mi>')}</td>"
        f"<td class='ltx_align_left'>{math('=1', '<mo>=</mo><mn>1</mn>')}</td>"
        f"<td class='ltx_align_{side}'>{math('y', '<mi>y</mi>')}</td>"
        "</tr></tbody></table>"
    )
    result = read(body, tmp_path)
    [equation] = result.elements
    fix = result.fixes[equation.id]
    assert equation.kind is Kind.EQUATION and fix.equation is not None
    assert fix.equation.latex == r"x =1 \quad y"
    assert "<mn>1</mn><mspace" in fix.equation.mathml


def test_a_formula_with_an_error_is_a_required_decision_with_our_own_proposal(tmp_path):
    bad = math(
        r"\ce{H2O}",
        '<merror class="ltx_ERROR undefined"><mtext>\\ce</mtext></merror>',
    )
    result = read(f'<p class="ltx_p">Water {bad}.</p>', tmp_path)
    equation = result.elements[1]
    fix = result.fixes[equation.id]
    assert fix.status is Status.NEEDS_REVIEW and fix.review == "required"
    assert fix.equation is not None and "H" in fix.equation.latex  # \ce written out by us
    assert [c.code for c in fix.failed_checks] == ["unknown_command"]
    assert any(n.code == "source_error" for n in result.notices)


def test_unsafe_mathml_is_not_accepted_as_it_is(tmp_path):
    evil = math("x", "<mi>x</mi><script>alert(1)</script>")
    result = read(f'<p class="ltx_p">{evil}</p>', tmp_path)
    fix = result.fixes[result.elements[1].id]
    assert fix.status is not Status.ACCEPTED
    assert fix.equation is None or "script" not in fix.equation.mathml


def test_lists_keep_their_markers_order_and_nesting(tmp_path):
    body = (
        '<ul class="ltx_itemize">'
        '<li class="ltx_item"><span class="ltx_tag ltx_tag_item">•</span>'
        '<div class="ltx_para"><p class="ltx_p">First</p></div></li>'
        '<li class="ltx_item"><span class="ltx_tag ltx_tag_item">•</span>'
        '<div class="ltx_para"><p class="ltx_p">Second</p>'
        '<ol class="ltx_enumerate"><li class="ltx_item"><span class="ltx_tag">1.</span>'
        '<div class="ltx_para"><p class="ltx_p">Inner</p></div></li></ol></div></li></ul>'
    )
    items = read(body, tmp_path).elements
    assert [e.text for e in items] == ["First", "Second", "Inner"]
    assert [e.list_level for e in items] == [1, 1, 2]
    assert [e.list_ordered for e in items] == [False, False, True]
    assert items[2].list_marker == "1."


def test_a_table_becomes_a_grid_with_spans_and_headers(tmp_path):
    body = (
        '<table class="ltx_tabular"><thead><tr><th class="ltx_th ltx_th_column">A</th>'
        '<th class="ltx_th ltx_th_column">B</th></tr></thead><tbody>'
        '<tr><td rowspan="2">x</td><td>1</td></tr><tr><td>2</td></tr>'
        '<tr><td colspan="2">wide</td></tr></tbody></table>'
    )
    result = read(body, tmp_path)
    [table] = result.elements
    grid = result.fixes[table.id].table.grid  # type: ignore[union-attr]
    assert (grid.rows, grid.cols, grid.header_rows) == (4, 2, 1)
    spans = {(c.row, c.col): (c.row_span, c.col_span) for c in grid.cells}
    assert spans[(1, 0)] == (2, 1) and spans[(3, 0)] == (1, 2)
    assert [c.text for c in grid.cells if c.header == "col"] == ["A", "B"]
    assert result.fixes[table.id].status is Status.ACCEPTED


def test_a_figure_gets_the_projects_picture_and_its_caption(tmp_path):
    (tmp_path / "plot.png").write_bytes(png_bytes())
    body = (
        '<div class="ltx_figure" id="F1"><img src="" id="F1.g1" class="ltx_missing_image"/>'
        '<div class="ltx_caption"><span class="ltx_tag">Figure 1: </span>A plot.</div></div>'
    )
    result = read(body, tmp_path, graphics={"F1.g1": "plot.png"})
    [figure] = result.elements
    assert figure.kind is Kind.FIGURE and figure.caption == "A plot."
    assert result.images[figure.id].startswith(b"\x89PNG")
    assert figure.id not in result.fixes  # the figure step (a model) decides this one


@pytest.mark.parametrize(
    ("kind", "cell", "order", "said"),
    [
        ("table", "", ["table", "figure"], "(picture below)"),
        ("figure", "(a)", ["figure", "table"], "(picture above) (a)"),
        # a grid of nothing but the figure's pictures
        ("figure", '<img src="plot.png"/>', ["figure", "figure"], None),
    ],
)
def test_a_picture_in_a_cell_of_a_float_is_a_figure_where_the_cell_says(
    tmp_path, kind, cell, order, said
):
    (tmp_path / "plot.png").write_bytes(png_bytes())
    table = f'<table class="ltx_tabular"><tr><td><img src="plot.png"/>{cell}</td></tr></table>'
    lost = '<figure class="ltx_figure"><figcaption>A lost drawing</figcaption></figure>'
    result = read(
        f'<figure class="ltx_{kind}">{table}<figcaption>Plots</figcaption></figure>{lost}', tmp_path
    )
    assert kinds(result) == [*order, "figure"] and len(result.images) == order.count("figure")
    assert result.elements[-1].id not in result.images  # its caption is not the last plot's
    tables = [e.table for e in result.elements if e.table]
    assert [c.text for t in tables for c in t.cells] == ([said] if said else [])


def test_a_picture_path_never_leaves_the_project(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "outside.png").write_bytes(png_bytes())
    (project / "plot.svg").write_text("<svg/>")
    body = '<div class="ltx_figure"><img src="../outside.png" id="g"/></div>'
    result = reader.read(page(body), project)
    assert result.images == {}  # no picture, whatever the path said


def test_a_picture_file_that_cannot_be_trusted_is_dropped(tmp_path):
    """A symlink to a file outside the project, a file that is not a picture, and a tiny file
    that holds a canvas of 900 megapixels: each figure is kept, none gets a picture."""
    from PIL import Image

    project = tmp_path / "project"
    project.mkdir()
    (tmp_path / "secret.png").write_bytes(png_bytes())
    (project / "link.png").symlink_to(tmp_path / "secret.png")
    (project / "fake.png").write_bytes(b"not a png")
    Image.new("1", (30000, 30000)).save(project / "big.png")
    assert (project / "big.png").stat().st_size < 10_000_000
    body = "".join(
        f'<div class="ltx_figure"><img src="{name}"/></div>'
        for name in ("link.png", "fake.png", "big.png")
    )
    result = reader.read(page(body), project)
    assert kinds(result) == ["figure"] * 3
    assert result.images == {}


def test_links_keep_safe_schemes_only_and_scripts_become_runs(tmp_path):
    body = (
        '<p class="ltx_p">See <a href="https://example.org/x">the page</a>, '
        '<a href="javascript:alert(1)">bad</a>, <a href="#S1">ref</a> and x<sup>2</sup>, '
        '<span class="ltx_text" style="color:#FF0000;">red words</span> and '
        '<span class="ltx_text" style="color:#333333;">dark grey</span>.</p>'
    )
    reading = read(body, tmp_path)
    [paragraph] = reading.elements
    assert [link.href for link in paragraph.links] == ["https://example.org/x"]
    link = paragraph.links[0]
    assert (paragraph.text or "")[link.start : link.end] == "the page"
    run = paragraph.script_runs[0]
    assert run.kind == "sup" and (paragraph.text or "")[run.start : run.end] == "2"
    # the colour a source sets on words is counted as on the PDF path; body-dark text is not
    assert [(n.code, n.count) for n in reading.notices if n.code == "colour_used"] == [
        ("colour_used", 1)
    ]


def test_a_reference_the_source_makes_is_a_link_to_the_element_it_names(tmp_path):
    def ref(target: str, words: str) -> str:
        return f'<a href="#{target}" class="ltx_ref"><span class="ltx_text">{words}</span></a>'

    body = (
        f'<ul class="ltx_toclist"><li class="ltx_tocentry">{ref("S2", "2 Next")}</li></ul>'
        '<div id="S1" class="ltx_section"><h2 class="ltx_title ltx_title_section">'
        '<span class="ltx_tag ltx_tag_section">1 </span>First</h2>'
        f'<div class="ltx_para"><p class="ltx_p">See Section {ref("S2", "2")}, equation '
        f"({ref('S1.E2', '2')}), {ref('bib.bib1', '1')} and {ref('nowhere', '?')}."
        '<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">1</sup>'
        f'<span class="ltx_note_content">Also {ref("S2", "Next")}.</span></span></p></div>'
        '<div id="Thm1" class="ltx_theorem"><h6 class="ltx_title ltx_runin">'
        '<span class="ltx_tag">Theorem 1</span>.</h6><div class="ltx_para">'
        f'<p class="ltx_p">It holds, as {ref("Thm1", "Theorem 1")} says.</p></div></div>'
        '<table id="S1.EGx1" class="ltx_equationgroup"><tbody id="S1.E1"><tr class="ltx_equation">'
        f"<td>{math('a', '<mi>a</mi>')}</td></tr></tbody>"
        '<tbody id="S1.E2"><tr class="ltx_equation">'
        f"<td>{math('b', '<mi>b</mi>')}</td></tr></tbody></table></div>"
        '<div id="S2" class="ltx_section"><h2 class="ltx_title ltx_title_section">Next</h2></div>'
        '<div id="S3" class="ltx_section"><h2 class="ltx_title ltx_title_section">'
        f"Back to {ref('S1', 'First')}</h2></div>"
        '<ul class="ltx_biblist"><li id="bib.bib1" class="ltx_bibitem">'
        '<span class="ltx_tag ltx_tag_bibitem">[1]</span>'
        '<span class="ltx_bibblock">A. One, 1990.</span></li></ul>'
        '<table class="ltx_tabular"><tbody><tr><td>See <a href="https://example.org/c">site</a></td>'
        f"<td>and Section {ref('S2', '2')}, {ref('nowhere', '?')}</td></tr></tbody></table>"
        '<ol class="ltx_enumerate"><li id="I1.i1" class="ltx_item"><div class="ltx_para">'
        '<p class="ltx_p">Outer</p><ol class="ltx_enumerate"><li id="I2.i1" class="ltx_item">'
        '<div class="ltx_para"><p class="ltx_p">Inner</p></div></li></ol></div></li></ol>'
        f'<p class="ltx_p">Steps {ref("I1.i1", "1")} and {ref("I2.i1", "a")}</p>'
    )
    result = read(body, tmp_path)
    by_id = {e.id: e for e in result.elements}

    def found(element: Element) -> list[tuple[str, str, str]]:
        return [
            ((element.text or "")[k.start : k.end], k.kind, by_id[k.target_id].text or "")
            for k in element.links
        ]

    toc, _, paragraph, theorem, _, row_b, _, back, entry, table, _, _, steps = result.elements
    assert found(toc) == [("2 Next", "internal", "Next")]
    # the number is the link's words; a link to nothing makes none, nor does a theorem citing
    # itself; the second row of a group is the equation the second number names
    assert found(paragraph) == [
        ("2", "internal", "Next"),
        ("2", "internal", ""),
        ("1", "internal", "A. One, 1990."),
        ("Next", "internal", "Next"),  # in the footnote written after the sentence
    ]
    assert found(back) == [("First", "internal", "First")]  # a heading's link
    assert found(steps) == [("1", "internal", "Outer"), ("a", "internal", "Inner")]
    assert paragraph.links[1].target_id == row_b.id
    assert entry.kind is Kind.LIST_ITEM and not theorem.links
    assert theorem.text == "Theorem 1. It holds, as Theorem 1 says."  # the title leads its text
    # a table's cells keep their links too, in the element and in its fix
    for grid in (table.table, result.fixes[table.id].table.grid):
        assert [
            (c.text[k.start : k.end], k.kind, k.href or by_id[k.target_id or ""].text)
            for c in grid.cells
            for k in c.links
        ] == [("site", "uri", "https://example.org/c"), ("2", "internal", "Next")]


def _noted(words: str) -> str:
    return (
        '<span class="ltx_note ltx_role_footnote"><sup class="ltx_note_mark">1</sup>'
        f'<span class="ltx_note_outer"><span class="ltx_note_content">{words}</span></span></span>'
    )


def _drawn(*boxes: str) -> str:
    inner = "".join(
        f'<foreignObject><div xmlns="{XHTML}"><p class="ltx_p">{box}</p></div></foreignObject>'
        for box in boxes
    )
    return f'<svg xmlns="http://www.w3.org/2000/svg"><g>{inner}</g></svg>'


@pytest.mark.parametrize(
    "holds",
    [
        pytest.param(_noted("One. " + _noted("Two. " + _noted("Three."))), id="note"),
        pytest.param(_drawn(_drawn(_drawn("One."), "Two."), "Three."), id="picture"),
        pytest.param(
            f'<span class="ltx_author_notes">One. {_noted("Two.")} Three.</span>', id="author"
        ),
        # the words of the paragraph, then the drawing's: its boxes and its own lines
        pytest.param(
            f"One. <em>{_drawn('Three.')}</em> Two.".replace("</g>", "</g><text>Four.</text>"),
            id="beside",
        ),
    ],
)
def test_what_a_note_or_a_picture_holds_is_read_once_and_in_order(tmp_path, holds):
    reading = read(f'<p class="ltx_p">Start. {holds}</p>', tmp_path)
    text = " ".join(e.text or "" for e in reading.elements)
    places = [text.find(word) for word in ("One", "Two", "Three")]
    assert -1 < places[0] < places[1] < places[2]
    assert text.count("One") == text.count("Two") == text.count("Three") == 1
    assert text.count("Four") == holds.count("Four") and reading.unread_words == 0
    # a drawing that is a figure: the picture made of it lacks what its boxes hold, so that counts
    # (its own line is in the picture, so it is not written beside it)
    drawing = _drawn("One. Two.").replace("</g>", "</g><text>Four.</text>")
    figure = read(f'<figure class="ltx_figure"><p>Three. {drawing}</p></figure>', tmp_path)
    assert figure.unread_words == 2
    assert [e.text for e in figure.elements] == [None, "Three."]


def test_an_xhtml_that_is_not_plain_is_refused(tmp_path):
    bad = b'<!DOCTYPE html [<!ENTITY x "y">]><html xmlns="http://www.w3.org/1999/xhtml"><body/></html>'
    with pytest.raises(reader.ReadError):
        reader.read(bad, tmp_path)


def test_a_very_deep_document_is_refused_not_a_crash(tmp_path):
    deep = '<div class="a">' * 400 + "x" + "</div>" * 400
    with pytest.raises((reader.ReadError, RecursionError)):
        read(deep, tmp_path)


def test_a_very_large_document_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "MAX_XHTML_BYTES", 100)
    with pytest.raises(reader.ReadError):
        read('<p class="ltx_p">' + "x" * 200 + "</p>", tmp_path)


# ------------------------------------------------------------- Word, read from the file itself
# (`source.docx_package`, `source.pandoc`, `source.docx_reader`): needs pandoc and a sandbox.

from fixtures import office  # noqa: E402  (grouped with the tests that use it)
from readablestem.core import sandbox  # noqa: E402
from readablestem.pipeline.table_html import render_table  # noqa: E402
from readablestem.source import docx_package, docx_reader  # noqa: E402
from readablestem.source import pandoc as pandoc_step  # noqa: E402
from readablestem.web.office_convert import OfficeRejected  # noqa: E402

needs_pandoc = pytest.mark.skipif(
    not (pandoc_step.installed() and sandbox.available()),
    reason="needs pandoc and a working sandbox (bubblewrap or Landlock)",
)
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


def _cells(*rows: str, marked: bool) -> str:
    out = '<w:tbl><w:tblPr><w:tblStyle w:val="TableGrid"/><w:tblLook w:firstRow="1"/></w:tblPr>'
    out += '<w:tblGrid><w:gridCol w:w="2000"/><w:gridCol w:w="2000"/></w:tblGrid>'
    for number, row in enumerate(rows):
        head = "<w:trPr><w:tblHeader/></w:trPr>" if marked and number == 0 else ""
        out += f"<w:tr>{head}"
        for cell in row.split("|"):
            out += (
                "<w:tc><w:tcPr><w:tcW w:w='2000' w:type='dxa'/></w:tcPr>"
                f"<w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>"
            )
        out += "</w:tr>"
    return out + "</w:tbl>"


def word(body: str, rels: str = "", styles: str = "", fonts: str = "") -> bytes:
    parts = office.docx_parts()
    if fonts:
        table = f'{office.HEAD}<w:fonts xmlns:w="{office.W_NS}">{fonts}</w:fonts>'
        parts["word/fontTable.xml"] = table
    document = (
        str(parts["word/document.xml"])
        .replace("<w:document ", f'<w:document xmlns:m="{M_NS}" ', 1)
        .split("<w:body>")[0]
        + f"<w:body>{body}</w:body></w:document>"
    )
    named = "".join(
        f'<w:style w:type="paragraph" w:styleId="{i}"><w:name w:val="{n}"/></w:style>'
        for i, n in (("Title", "Title"), ("ListParagraph", "List Paragraph"), ("Quote", "Quote"))
    )
    styles = str(parts["word/styles.xml"]).replace("</w:styles>", named + styles + "</w:styles>")
    W = office.W_NS
    numbering = (
        f'{office.HEAD}<w:numbering xmlns:w="{W}">'
        '<w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0">'
        '<w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/>'
        "</w:lvl></w:abstractNum>"
        '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    )
    rels = str(parts["word/_rels/document.xml.rels"]).replace(
        "</Relationships>",
        f'<Relationship Id="rId20" Type="{office.OD}/numbering" Target="numbering.xml"/>'
        + rels
        + "</Relationships>",
    )
    types = str(parts["[Content_Types].xml"]).replace(
        "</Types>",
        '<Override PartName="/word/numbering.xml" ContentType="application/vnd.openxmlformats-'
        'officedocument.wordprocessingml.numbering+xml"/></Types>',
    )
    return office.rebuild(
        parts,
        replace={
            "word/document.xml": document,
            "word/styles.xml": styles,
            "word/_rels/document.xml.rels": rels,
            "[Content_Types].xml": types,
        },
        add={"word/numbering.xml": numbering},
    )


def read_word(data: bytes):
    prepared = docx_package.prepare(data)
    result = pandoc_step.read("docx", prepared.working)
    assert result.tree is not None, result.failure
    return docx_reader.read(prepared, result.tree)


@needs_pandoc
def test_a_word_file_gives_its_structure_its_equations_and_leaves_hidden_text_out():
    body = (
        '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr><w:r><w:t>Kinematics notes</w:t></w:r></w:p>'
        '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Motion</w:t></w:r></w:p>'
        "<w:p><w:r><w:t>Speed is distance over time, page </w:t></w:r>"
        '<w:fldSimple w:instr=" PAGE "><w:r><w:t>7</w:t></w:r></w:fldSimple>'
        "<w:r><w:rPr><w:vanish/></w:rPr><w:t>SECRET-HIDDEN-WORDS</w:t></w:r></w:p>"
        "<w:p><m:oMathPara><m:oMath><m:r><m:t>v=</m:t></m:r><m:f><m:num><m:r><m:t>d</m:t></m:r>"
        "</m:num><m:den><m:r><m:t>t</m:t></m:r></m:den></m:f></m:oMath></m:oMathPara></w:p>"
        + "".join(
            '<w:p><w:pPr><w:pStyle w:val="ListParagraph"/>'
            '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/>'
            f"</w:numPr></w:pPr><w:r><w:t>{word}</w:t></w:r></w:p>"
            for word in ("First step", "Second step")
        )
        + _cells("Name|Value", "g|9.8", marked=True)
        + _cells("Name|Value", "c|3.0", marked=False)
        # a cell whose formula the checks refuse (`\phantom` is not a command they allow)
        + _cells("Name|Law", "first|PHANT", marked=True).replace(
            "<w:r><w:t>PHANT</w:t></w:r>",
            "<m:oMath><m:phant><m:e><m:r><m:t>x</m:t></m:r></m:e></m:phant></m:oMath>",
        )
        + '<w:p><w:pPr><w:pStyle w:val="Quote"/></w:pPr>'
        + "<w:r><w:t>Words of another.</w:t></w:r></w:p>"
    )
    reading = read_word(word(body))
    assert kinds(reading) == [
        "heading",
        "heading",
        "paragraph",
        "equation",
        "list_item",
        "list_item",
        "table",
        "table",
        "table",
        "paragraph",
    ]
    assert reading.title == "Kinematics notes" and reading.unread_words == 0
    text = " ".join(e.text or "" for e in reading.elements)
    assert "SECRET-HIDDEN-WORDS" not in text and "page 7" in text
    equation = reading.elements[3]
    fix = reading.fixes[equation.id]
    assert fix.status is Status.ACCEPTED and fix.equation is not None
    assert "frac" in fix.equation.latex and "<mfrac" in (fix.equation.mathml or "")
    items = reading.elements[4:6]  # a list item keeps its words under a styled paragraph
    assert [(i.text, i.list_marker) for i in items] == [("First step", "1."), ("Second step", "2.")]
    first, second, unread, quoted = reading.elements[6:]
    assert quoted.role == "quote" and reading.elements[2].role is None  # Word's Quote style
    # the author's header row is exact; the first-row look pandoc reads as a header is only a
    # proposal, and says so in a check
    assert first.table is not None and first.table.header_rows == 1
    flagged = {e.id: {c.name for c in reading.fixes[e.id].checks} for e in (first, second)}
    assert docx_reader.HEADER_CHECK not in flagged[first.id]
    assert docx_reader.HEADER_CHECK in flagged[second.id]
    assert {n.code for n in reading.notices} >= {"word_hidden_text"}
    # a formula in a cell the checks refuse stays in the cell as TeX, so the table is a
    # required decision for the owner, as a LaTeX source's table is
    held = reading.fixes[unread.id]
    assert (held.status, held.review) == (Status.NEEDS_REVIEW, "required")
    assert any(c.code == docx_reader.FORMULA_UNREAD for c in held.checks if not c.passed)
    assert unread.table is not None and "\\phantom" in unread.table.cells[-1].text


@needs_pandoc
@pytest.mark.parametrize("style", ["Heading1", "Quote", "SourceCode", "DefinitionTerm"])
def test_a_word_cell_keeps_its_words_whatever_their_style_or_the_formula_beside_them(style):
    styles = "".join(
        f'<w:style w:type="paragraph" w:styleId="{n.replace(" ", "")}"><w:name w:val="{n}"/>'
        "</w:style>"
        for n in ("Source Code", "Definition Term")
    )
    words = "25% off $80 {a_b} &amp; #3 if"
    body = _cells("Rule|STYLED", "Price|MIXED", marked=True)
    body = body.replace(
        "<w:p><w:r><w:t>STYLED",
        f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr><w:r><w:t>Omit problem five',
    ).replace("<w:t>MIXED</w:t></w:r>", f"<w:t>{words} </w:t></w:r>{OMML_HALF}")
    reading = read_word(word(body, styles=styles))
    (table,) = reading.elements
    html = render_table(table.table, id_prefix="t")
    assert "Omit problem five" in html and reading.unread_words == 0
    assert f"{words}<math" in html.replace(" <math", "<math")


@needs_pandoc
@pytest.mark.parametrize("too_large", [False, True])
def test_a_word_cells_picture_is_shown_once_and_its_place_is_said(too_large, monkeypatch):
    """A cell of only a picture, and one with a formula too, say where the picture is; it
    follows the table (or its row, when the table is too large for a grid), once."""
    if too_large:
        monkeypatch.setattr(docx_reader, "MAX_TABLE_CELLS", 1)
    source = str(office.docx_parts()["word/document.xml"])
    drawing = source[source.index("<w:drawing>") : source.index("</w:drawing>")] + "</w:drawing>"
    for prefix in ("wp", "a", "pic"):  # the names the package declares on its own document
        address = source.split(f'xmlns:{prefix}="', 1)[1].split('"', 1)[0]
        drawing = drawing.replace("<w:drawing", f'<w:drawing xmlns:{prefix}="{address}"', 1)
    formula = "<m:oMath><m:r><m:t>x</m:t></m:r></m:oMath>"
    table = (
        _cells("Disc|ONLY", "Square|BOTH", marked=False)
        .replace("<w:t>ONLY</w:t>", drawing)
        .replace("<w:r><w:t>BOTH</w:t></w:r>", f"{formula}<w:r>{drawing}</w:r>")
    )
    reading = read_word(word(table + "<w:p><w:r><w:t>After.</w:t></w:r></w:p>"))
    order = [k for k in kinds(reading) if k != "equation"]
    if too_large:
        assert order == ["list_item", "figure", "list_item", "figure", "paragraph"]
        said = [e.text for e in reading.elements if e.kind is Kind.LIST_ITEM]
    else:
        assert order == ["table", "figure", "figure", "paragraph"]
        cells = reading.elements[0].table.cells
        said = [c.latex or c.text for c in cells if c.col == 1]
    assert ["(picture below)" in words for words in said] == [True, True]


@needs_pandoc
def test_a_word_runs_look_is_its_own_or_its_styles_through_what_they_are_based_on():
    def style(kind: str, name: str, base: str, props: str) -> str:
        return (
            f'<w:style w:type="{kind}" w:styleId="{name}"><w:name w:val="{name}"/>'
            f'<w:basedOn w:val="{base}"/><w:rPr>{props}</w:rPr></w:style>'
        )

    def run(words: str, props: str = "") -> str:
        return f'<w:r><w:rPr>{props}</w:rPr><w:t xml:space="preserve">{words} </w:t></w:r>'

    def paragraph(name: str, *runs: str) -> str:
        return f'<w:p><w:pPr><w:pStyle w:val="{name}"/></w:pPr>{"".join(runs)}</w:p>'

    def font(name: str) -> str:
        return f'<w:rFonts w:ascii="{name}"/>'

    styles = (
        style("paragraph", "Answer", "Normal", "<w:vanish/>")
        + style("paragraph", "AnswerLong", "Answer", "<w:b/>")
        + style("character", "Struck", "", "<w:dstrike/>")
        + style("character", "StruckBold", "Struck", "<w:b/>")
        + style("character", "Listing", "", font("Plain Pitch"))
        + style("character", "ListingBold", "Listing", "<w:b/>")
    )
    fonts = "".join(
        f'<w:font w:name="{name}"><w:pitch w:val="{pitch}"/></w:font>'
        for name, pitch in (("Plain Pitch", "fixed"), ("Mono Gothic", "variable"))
    )
    body = (
        paragraph("AnswerLong", run("HIDDEN"), run("shown", '<w:vanish w:val="0"/>'))
        + paragraph("Answer", run("HIDDEN"))
        + paragraph(
            "Normal",
            run("Then"),
            run("old", '<w:rStyle w:val="StruckBold"/>'),
            run("a=1", '<w:rStyle w:val="ListingBold"/>'),
            run("b=2", font("Courier New")),  # not in the font table: known by its name
            run("words", font("Mono Gothic")),
        )
    )
    reading = read_word(word(body, styles=styles, fonts=fonts))
    first, second = reading.elements
    assert (first.text, second.text) == ("shown", "Then old a=1 b=2 words")
    marked = {(r.kind, second.text[r.start : r.end]) for r in second.runs}
    assert marked == {("deleted", "old"), ("code", "a=1 b=2")}


OMML_HALF = (
    "<m:oMath><m:f><m:num><m:r><m:t>a+1</m:t></m:r></m:num>"
    "<m:den><m:r><m:t>b</m:t></m:r></m:den></m:f></m:oMath>"
)


@needs_pandoc
def test_a_formula_keeps_its_structure_wherever_a_word_file_puts_it():
    def styled(style: str, words: str, inside: str = OMML_HALF) -> str:
        return (
            f'<w:p><w:pPr><w:pStyle w:val="{style}"/></w:pPr>'
            f'<w:r><w:t xml:space="preserve">{words} </w:t></w:r>{inside}</w:p>'
        )

    styles = "".join(
        f'<w:style w:type="paragraph" w:styleId="{i}"><w:name w:val="{n}"/></w:style>'
        for i, n in (("DefTerm", "Definition Term"), ("Def", "Definition"), ("Cap", "caption"))
    )
    body = styled("DefTerm", "Speed") + styled("Def", "is") + styled("Def", "and", "")
    body += styled("Heading1", "On") + _cells("a|b", marked=True) + styled("Cap", "Rates")
    reading = read_word(word(body, styles=styles))
    latex = {i: f.equation.latex for i, f in reading.fixes.items() if f.equation is not None}
    assert set(latex.values()) == {r"\frac{a + 1}{b}"}
    entry = next(e for e in reading.elements if e.term_end)
    markers = [f"\u27e6{e.id}\u27e7" for e in reading.elements if e.parent_id == entry.id]
    assert entry.text == f"Speed {markers[0]} is {markers[1]}"
    assert entry.text[: entry.term_end] == f"Speed {markers[0]}"
    heading = next(e for e in reading.elements if e.kind is Kind.HEADING)
    inside = next(e for e in reading.elements if e.parent_id == heading.id)
    assert heading.text == f"On \u27e6{inside.id}\u27e7" and len(latex) == 3
    grid = next(e.table for e in reading.elements if e.table)
    assert grid.caption_latex == r"\text{Rates } \frac{a + 1}{b}"
    assert "a plus 1 over b" in (grid.caption or "")


@pytest.mark.parametrize(
    "member",
    ["word/../../evil.xml", "/etc/evil.xml"],
)
def test_a_member_name_that_leaves_the_package_is_refused_before_pandoc(member):
    parts = office.docx_parts()
    parts[member] = "<x/>"
    with pytest.raises(OfficeRejected) as refused:
        docx_package.check(office._zip(parts))
    assert refused.value.code == "office_unsafe"


def test_too_many_elements_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(reader, "MAX_ELEMENTS", 5)
    with pytest.raises(reader.ReadError):
        read('<p class="ltx_p">a</p>' * 10, tmp_path)
