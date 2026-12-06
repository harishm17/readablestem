"""Tagged PDFs (T2-18): headings and figure alt text from a Word-style export, used as
proposals. The fixture is HTML exported by LibreOffice Writer as a tagged PDF
(tests/fixtures/tagged/make_tagged_pdf.py): a title and a Method heading tagged H1 and H2, a
body-size line "Practical tips" tagged H3, and three pictures (a real alt text, Word's
auto-generated one, none)."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import figure_step, tagged
from readablestem.pipeline.layout import analyze, heading_levels, stated, tagged_level
from readablestem.pipeline.run import convert_pdf
from readablestem.web import pdf_probe
from test_layout_analyze import font_page
from test_steps_support import figure_element, make_settings, use_fallback_router

FIXTURE = Path(__file__).parent / "fixtures" / "tagged" / "tagged_notes.pdf"
ALT = "Bar chart: the period rises with the length of the string"


@pytest.fixture(scope="module")
def pdf() -> bytes:
    return FIXTURE.read_bytes()


@pytest.fixture(scope="module")
def layout(pdf):
    return analyze(pdf)


def test_the_tags_of_the_fixture_are_read(pdf):
    found = tagged.read(pdf, [0])
    assert [(h.level, h.text) for h in found.headings] == [
        (1, "Pendulum Lab Notes"),
        (2, "Method"),
        (3, "Practical tips"),
    ]
    assert [f.alt for f in found.figures] == [
        ALT,
        "A picture containing text Description automatically generated",
    ]
    assert all(f.bbox is not None for f in found.figures)


def test_a_part_cut_from_a_tagged_file_keeps_its_tags(pdf):
    # `Document.select` keeps the structure tree but drops the catalog's /MarkInfo, which
    # `tagged.read` needs: a part cut for a large upload read as untagged.
    part = pdf_probe.extract(pdf, [0])
    assert [h.text for h in tagged.read(part, [0]).headings] == [
        "Pendulum Lab Notes",
        "Method",
        "Practical tips",
    ]


def test_an_untagged_pdf_has_no_tags():
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "Plain")
    assert not tagged.read(doc.tobytes(), [0])
    assert not tagged.read(b"not a pdf", [0])


def test_a_body_size_line_the_tags_call_a_heading_becomes_one(pdf, layout):
    before = {e.text: e for e in layout.elements if e.text}
    assert before["Practical tips"].kind is Kind.PARAGRAPH  # layout alone misses it
    elements = tagged.apply(layout.elements, tagged.read(pdf, [0]))
    by_text = {e.text: e for e in elements if e.text}
    assert by_text["Practical tips"].kind is Kind.HEADING
    assert [tagged_level(e) for e in elements if e.kind is Kind.HEADING] == [1, 2, 3]
    assert heading_levels([e for e in elements if e.kind is Kind.HEADING]) == {
        by_text["Pendulum Lab Notes"].id: 1,
        by_text["Method"].id: 2,
        by_text["Practical tips"].id: 3,
    }


def test_a_tag_over_other_text_changes_nothing(pdf, layout):
    found = tagged.read(pdf, [0])
    wrong = tagged.TaggedPdf(
        [tagged.TaggedHeading(0, 2, "A heading nobody printed", (0, 0, 10, 10))], found.figures
    )
    elements = tagged.apply(layout.elements, wrong)
    assert [e.kind for e in elements if e.text] == [e.kind for e in layout.elements if e.text]
    # the heading tag matched nothing, so no reasons changed (the bookmarks are already on them)
    assert [e.reasons for e in elements] == [e.reasons for e in layout.elements]


def test_only_alt_text_that_says_something_is_kept(pdf, layout):
    elements = tagged.apply(layout.elements, tagged.read(pdf, [0]))
    figures = [e for e in elements if e.kind is Kind.FIGURE]
    # The first picture's alt text; Word's own sentence and the missing one are dropped.
    assert [f.source_alt for f in figures] == [ALT, None, None]


@pytest.mark.parametrize(
    ("alt", "kept"),
    [
        (ALT, True),
        ("Picture 3", False),
        ("image.png", False),
        ("A picture containing text Description automatically generated", False),
        ("  ", False),
        ("https://example.com/chart", False),
    ],
)
def test_usable_alt(alt, kept):
    assert (tagged.usable_alt(alt) is not None) is kept


def test_a_conversion_uses_the_tags(pdf):
    output = convert_pdf(
        pdf, settings=make_settings(), client=FakeVisionClient(), notice="offline test"
    )
    html = output.result.html
    assert "<h3 " in html and ">Practical tips</h3>" in html
    figures = [e for e in output.result.elements if e.kind is Kind.FIGURE]
    assert [f.source_alt for f in figures] == [ALT, None, None]


def test_a_tagged_heading_set_with_a_ligature_code_still_matches_the_layout_text():
    # A TeX font gives "ff" as one control code. Layout reads it as the letters; the tag's own
    # text must too, or its key ("Our eects") matches no element and the heading is missed.
    doc = pymupdf.open(
        stream=font_page("CMR10", ["Small print here", "", "", "Our e\\013ects"], "11 /uni000B")
    )
    stream = doc.xref_stream(doc[0].get_contents()[0]).decode("latin-1")
    stream = stream.replace("(Our", "/H1 << /MCID 0 >> BDC (Our").replace(
        "ects) Tj", "ects) Tj EMC"
    )
    doc.update_stream(doc[0].get_contents()[0], stream.encode("latin-1"))
    element, root, parents = (doc.get_new_xref() for _ in range(3))
    doc.update_object(
        element, f"<< /Type /StructElem /S /H1 /P {root} 0 R /Pg {doc[0].xref} 0 R /K 0 >>"
    )
    doc.update_object(parents, f"<< /Nums [0 [{element} 0 R]] >>")
    doc.update_object(
        root, f"<< /Type /StructTreeRoot /K [{element} 0 R] /ParentTree {parents} 0 R >>"
    )
    doc.xref_set_key(doc[0].xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    data = doc.tobytes()
    elements = tagged.apply(analyze(data).elements, tagged.read(data, [0]))
    assert {e.text: e.kind for e in elements}["Our effects"] is Kind.HEADING


def _figure_pdf(*, tree: bool = True, listed: bool = True) -> bytes:
    """A tagged page: a paragraph, a Figure holding three thin rules and the character x, a
    paragraph. `tree=False` leaves the content marked but the structure tree out; `listed=False`
    leaves the Figure out of its parent's kids, so the file's tree and the page disagree."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "Before")
    font = next(iter(page.get_fonts()))[4]
    stream = (
        f"/P << /MCID 0 >> BDC BT /{font} 11 Tf 72 700 Td (Before the figure) Tj ET EMC\n"
        "/Figure << /MCID 1 >> BDC 0 g 100 600 20 0.6 re f 100 590 20 0.6 re f "
        f"100 580 20 0.6 re f BT /{font} 11 Tf 130 600 Td (x) Tj ET EMC\n"
        f"/P << /MCID 2 >> BDC BT /{font} 11 Tf 72 540 Td (After the figure) Tj ET EMC\n"
    )
    doc.update_stream(page.get_contents()[0], stream.encode())
    if tree:
        root, top, first, figure, last, parents = (doc.get_new_xref() for _ in range(6))
        at = f"/Pg {page.xref} 0 R"
        doc.update_object(first, f"<< /Type /StructElem /S /P /P {top} 0 R {at} /K 0 >>")
        doc.update_object(
            figure,
            f"<< /Type /StructElem /S /Figure /P {top} 0 R {at} /K 1 /Alt (A neutral formula) "
            "/A << /O /Layout /BBox [100 190 130 215] /Placement /Block >> >>",
        )
        doc.update_object(last, f"<< /Type /StructElem /S /P /P {top} 0 R {at} /K 2 >>")
        kids = [first, figure, last] if listed else [first, last]
        doc.update_object(
            top,
            f"<< /Type /StructElem /S /Document /P {root} 0 R "
            f"/K [{' '.join(f'{k} 0 R' for k in kids)}] >>",
        )
        doc.update_object(parents, f"<< /Nums [0 [{first} 0 R {figure} 0 R {last} 0 R]] >>")
        doc.update_object(
            root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>"
        )
        doc.xref_set_key(page.xref, "StructParents", "0")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()


def test_the_figure_the_file_states_is_a_group_of_its_own_drawings_and_characters():
    data = _figure_pdf()
    page = pymupdf.open(stream=data)[0]
    statement = stated.read_page(page)
    assert (statement.level, statement.why) == (stated.TREE, "")
    figure = next(g for g in statement.groups if g.standard == "Figure")
    assert figure.paths == (0, 1, 2)  # indices into the page's get_cdrawings()
    assert [statement.chars[i][1] for i in figure.chars] == ["x"]
    assert figure.figure is not None
    assert (figure.figure.alt, figure.figure.placement) == ("A neutral formula", "Block")
    # the paragraphs around it hold the other characters, not the figure's
    assert not {*figure.chars} & {i for g in statement.groups if g is not figure for i in g.chars}
    assert [(f.page, f.alt) for f in tagged.read(data, [0]).figures] == [(0, "A neutral formula")]

    # the same content without its tree: the order level, one run of the three drawings
    bare = stated.read_page(pymupdf.open(stream=_figure_pdf(tree=False))[0])
    assert (bare.level, bare.why) == (stated.ORDER, stated.NO_TREE)
    assert [g.paths for g in bare.groups] == [(0, 1, 2)]

    # a tree that leaves out an element the page paints fails conservation, and says why
    torn = stated.read_page(pymupdf.open(stream=_figure_pdf(listed=False))[0])
    assert (torn.level, torn.why) == (stated.ORDER, stated.TREE_MISMATCH)
    assert [g.paths for g in torn.groups] == [(0, 1, 2)]


# ----------------------------------------------------------------- the figure step


@pytest.fixture
def router(monkeypatch):
    use_fallback_router(monkeypatch)


def test_when_the_model_gives_nothing_the_tag_is_the_proposal(router):
    element = figure_element().model_copy(update={"source_alt": ALT})
    client = FakeVisionClient(responders={"figure": lambda req: None})
    fix = figure_step.describe(element, b"\x89PNG crop", client=client, settings=make_settings())
    assert (fix.status, fix.review) == (Status.NEEDS_REVIEW, "required")
    assert fix.figure is not None and fix.figure.alt == ALT
    assert [c.code for c in fix.failed_checks] == ["source_alt_unchecked"]
