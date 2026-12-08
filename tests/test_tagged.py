"""Tagged PDFs (T2-18): headings and figure alt text from a Word-style export, used as
proposals. The fixture is HTML exported by LibreOffice Writer as a tagged PDF
(tests/fixtures/tagged/make_tagged_pdf.py): a title and a Method heading tagged H1 and H2, a
body-size line "Practical tips" tagged H3, and three pictures (a real alt text, Word's
auto-generated one, none)."""

from __future__ import annotations

import hashlib
import random
import re
import time
from pathlib import Path

import pymupdf
import pytest

from readablestem.core import structure_move
from readablestem.core.types import Kind, Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import figure_step, page_links, source_facts, tagged, text_pass
from readablestem.pipeline.layout import analyze, heading_levels, stated, tagged_level
from readablestem.pipeline.run import convert_pdf
from readablestem.web import pdf_probe
from tagged_support import (
    alternating,
    no_pages_until_loaded,
    pattern_cell_pdf,
    pattern_table_pdf,
    runnable_page,
    table_file,
    walled_file,
)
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
        [tagged.TaggedHeading(0, 2, "A heading nobody printed")], found.figures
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
    assert tagged.read(pdf, [0]).alt_cut == 0

    # An alt text is cut where the reader decodes it (10,000 characters; the longest in 60 real
    # tagged files and 5 textbook parts is 1,275) and the figure says it was cut: 20 pages that
    # name one Figure whose alt is 5 MB (an 8 KB file) read as 100 million characters.
    doc = pymupdf.open()
    root, d, f, parents = (doc.get_new_xref() for _ in range(4))
    nums = []
    for number in range(20):
        page = doc.new_page()
        page.insert_text((72, 72), "x")
        doc.update_stream(page.get_contents()[0], b"/Figure <</MCID 0>> BDC 72 600 50 50 re f EMC")
        doc.xref_set_key(page.xref, "StructParents", str(number))
        nums.append(f"{number} [{f} 0 R]")
    alt = "a" * 5_000_000
    doc.update_object(f, f"<< /S /Figure /P {d} 0 R /Pg {doc[0].xref} 0 R /K 0 /Alt ({alt}) >>")
    doc.update_object(d, f"<< /S /Document /P {root} 0 R /K [{f} 0 R] >>")
    doc.update_object(parents, f"<< /Nums [{' '.join(nums)}] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    huge = doc.tobytes(deflate=True, use_objstms=1, garbage=1)
    assert len(huge) < 100_000
    start = time.monotonic()
    found = tagged.read(huge, range(20))
    assert time.monotonic() - start < 5
    assert [len(x.alt) for x in found.figures] == [stated.MAX_ALT_CHARS] * 20  # 5 MB each, uncut
    assert (found.alt_cut, found.alt_count) == (20, 20)
    assert tagged.usable_alt(found.figures[0].alt) is None  # as long, cut or not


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


def _figure_pdf(*, tree: bool = True, listed: bool = True, marked: bool = True) -> bytes:
    """A tagged page: a paragraph, a Figure holding three thin rules and the character x, a
    paragraph. `tree=False` leaves the content marked but the structure tree out; `marked=False`
    leaves the marks out too (a file that states nothing); `listed=False` leaves the Figure out
    of its parent's kids, so the file's tree and the page disagree."""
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
    if not marked:
        stream = re.sub(r"/\w+ << /MCID \d >> BDC |EMC", "", stream)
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
    page = runnable_page(data)
    statement = stated.read_page(page)
    assert (statement.level, statement.why) == (stated.TREE, "")
    figure = next(g for g in statement.groups if g.standard == "Figure")
    assert len(figure.paths) == 3 and _text(statement, figure) == "x"
    assert figure.figure is not None
    assert (figure.figure.alt, figure.figure.placement) == ("A neutral formula", "Block")
    # the paragraphs around it hold the other characters and none of the figure's drawings
    others = [g for g in statement.groups if g is not figure]
    assert not {*figure.chars} & {i for g in others for i in g.chars}
    assert not {*figure.paths} & {i for g in others for i in g.paths}
    assert [(f.page, f.alt) for f in tagged.read(data, [0]).figures] == [(0, "A neutral formula")]

    # the same content without its tree: the marks still say where the figure is
    marks = stated.read_page(runnable_page(_figure_pdf(tree=False)))
    assert (marks.level, marks.why) == (stated.MARKED, stated.NO_TREE)
    mark = next(g for g in marks.groups if g.standard == "Figure")
    assert len(mark.paths) == 3 and _text(marks, mark) == "x"

    # and without the marks: one run of the drawings in the file's order
    bare = stated.read_page(runnable_page(_figure_pdf(tree=False, marked=False)))
    assert (bare.level, bare.why) == (stated.ORDER, stated.NO_TREE)
    assert [len(g.paths) for g in bare.groups] == [3]

    # a tree that leaves out an element the page paints fails conservation, and says why
    torn = stated.read_page(runnable_page(_figure_pdf(listed=False)))
    assert (torn.level, torn.why) == (stated.MARKED, stated.MCID)


def _text(statement, group) -> str:
    return "".join(statement.chars[i][1] for i in group.chars)


def _in_no_group(statement) -> int:
    """The characters of the plain reading that no group, artifact, unmarked or masked holds."""
    held = [c for g in (*statement.groups, statement.artifact, statement.unmarked, statement.masked)
            for c in g.chars]  # fmt: skip
    return len(statement.chars) - len(set(held))


def _marked_page(
    content,
    kids: list[tuple[str, int, str]],
    *,
    depth: int = 0,
    resolves: bool = True,
    unlisted: tuple[int, ...] = (),
    above: str = "Div",
) -> pymupdf.Page:
    """One page whose content stream is `content(font)`; `kids` are the (type, MCID, alt text)
    elements of one Document element, in order, which sits `depth` levels below the tree's root.
    With `resolves=False` the number tree gives the page nothing; the `unlisted` kids (by MCID)
    are in the number tree but not in their parent's `/K`; the `depth` elements above are of type
    `above`. Nothing else is in the file."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "x")
    font = next(iter(page.get_fonts()))[4]
    doc.update_stream(page.get_contents()[0], content(font).encode())
    root, top, parents = (doc.get_new_xref() for _ in range(3))
    levels = [doc.get_new_xref() for _ in range(depth)]
    for i, div in enumerate(levels):
        up = root if i == 0 else levels[i - 1]
        down = levels[i + 1] if i + 1 < depth else top
        doc.update_object(div, f"<< /Type /StructElem /S /{above} /P {up} 0 R /K [{down} 0 R] >>")
    made, listed = [], []
    for kind, mcid, alt in kids:
        element = doc.get_new_xref()
        alt_entry = f" /Alt ({alt})" if alt else ""
        doc.update_object(
            element,
            f"<< /Type /StructElem /S /{kind} /P {top} 0 R /Pg {page.xref} 0 R /K {mcid}"
            f"{alt_entry} >>",
        )
        made.append(f"{element} 0 R")
        if mcid not in unlisted:
            listed.append(f"{element} 0 R")
    doc.update_object(
        top,
        f"<< /Type /StructElem /S /Document /P {levels[-1] if levels else root} 0 R "
        f"/K [{' '.join(listed)}] >>",
    )
    entry = f"0 [{' '.join(made)}]" if resolves else ""
    doc.update_object(parents, f"<< /Nums [{entry}] >>")
    first = levels[0] if levels else top
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {first} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return runnable_page(doc.tobytes())


def test_what_is_painted_after_an_element_is_not_the_elements_unless_it_is_marked_as_its_own():
    # A figure without alt text, then an artifact (a footer rule and a page number), between
    # two paragraphs: the figure and the first paragraph keep only what their own content paints.
    def content(f):
        return (
            f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (AAAA) Tj ET EMC\n"
            "/Figure << /MCID 1 >> BDC 0 g 100 600 20 0.6 re f EMC\n"
            f"/Artifact BMC BT /{f} 11 Tf 300 50 Td (77) Tj ET 50 50 400 0.5 re f EMC\n"
            f"/P << /MCID 2 >> BDC BT /{f} 11 Tf 72 500 Td (BBBB) Tj ET EMC\n"
        )

    statement = stated.read_page(
        _marked_page(content, [("P", 0, ""), ("Figure", 1, ""), ("P", 2, "")])
    )
    assert (statement.level, statement.why) == (stated.TREE, "")
    figure = next(g for g in statement.groups if g.standard == "Figure")
    assert len(figure.paths) == 1 and figure.chars == ()
    assert [_text(statement, g) for g in statement.groups if g.standard == "P"] == ["AAAA", "BBBB"]


def test_an_artifact_that_is_given_an_mcid_is_still_an_artifact():
    # Some producers number their artifacts and give them an element of type Artifact that the
    # tree does not list under its parent.
    def content(f):
        return (
            f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (AAAA) Tj ET EMC\n"
            f"/Artifact << /MCID 1 >> BDC BT /{f} 11 Tf 300 50 Td (77) Tj ET EMC\n"
            f"/P << /MCID 2 >> BDC BT /{f} 11 Tf 72 500 Td (BBBB) Tj ET EMC\n"
        )

    statement = stated.read_page(
        _marked_page(content, [("P", 0, ""), ("Artifact", 1, ""), ("P", 2, "")], unlisted=(1,))
    )
    assert (statement.level, statement.why) == (stated.TREE, "")
    assert [_text(statement, g) for g in statement.groups if g.standard == "P"] == ["AAAA", "BBBB"]
    assert len(statement.artifact.chars) == 2


def test_an_element_below_a_type_the_file_does_not_define_is_still_in_the_tree():
    # A type that is neither standard nor in the RoleMap is one MuPDF does not report, so the
    # chains it gives for the elements below it are one level short of the tree's.
    def content(f):
        return (
            f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (AAAA) Tj ET EMC\n"
            f"/Figure << /MCID 1 >> BDC 0 g 100 600 20 0.6 re f EMC\n"
        )

    page = _marked_page(
        content, [("P", 0, ""), ("Figure", 1, "A neutral figure")], depth=1, above="Lbody"
    )
    statement = stated.read_page(page)
    assert (statement.level, statement.why) == (stated.TREE, "")
    assert [f.alt for f in stated.figures(page)] == ["A neutral figure"]
    assert [_text(statement, g) for g in statement.groups if g.standard == "P"] == ["AAAA"]


def test_text_after_text_that_also_clips_is_in_its_own_element():
    # Render mode 4 paints and clips. The characters after it were counted one call late
    # and went to the element before theirs.
    def content(f):
        return (
            f"/P << /MCID 0 >> BDC q BT 4 Tr /{f} 11 Tf 72 700 Td (AAAA) Tj ET Q EMC\n"
            f"/H1 << /MCID 1 >> BDC BT /{f} 11 Tf 72 500 Td (BBBB) Tj ET EMC\n"
            f"/H2 << /MCID 2 >> BDC BT /{f} 11 Tf 72 400 Td (DDDD) Tj ET EMC\n"
        )

    statement = stated.read_page(
        _marked_page(content, [("P", 0, ""), ("H1", 1, ""), ("H2", 2, "")])
    )
    assert (statement.level, statement.why) == (stated.TREE, "")
    texts = {g.standard: _text(statement, g) for g in statement.groups if g.chars}
    assert (texts["H1"], texts["H2"]) == ("BBBB", "DDDD")
    assert set(texts["P"]) == {"A"}  # the text layer reads the clipping text again: still the P's


def test_a_page_that_cannot_be_read_at_the_tree_level_says_why_and_never_raises():
    def content(f):
        return (
            f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (AAAA) Tj ET EMC\n"
            "/Figure << /MCID 1 >> BDC 0 g 100 600 20 0.6 re f EMC\n"
        )

    kids = [("P", 0, ""), ("Figure", 1, "A neutral figure")]
    # the page states its tree key and the number tree gives it nothing: not a file without a tree
    lost = stated.read_page(_marked_page(content, kids, resolves=False))
    assert (lost.level, lost.why) == (stated.MARKED, stated.UNRESOLVED)
    # an element deeper than the reader follows is more work than a page may take
    deep_page = _marked_page(content, kids, depth=100)
    deep = stated.read_page(deep_page)
    assert (deep.level, deep.why) == (stated.MARKED, stated.UNRESOLVED)
    assert stated.figures(deep_page) == []
    # a page of a document that is closed is an error the reader names, not one it raises
    page = _marked_page(content, kids)
    page.parent.close()
    assert stated.read_page(page).why == stated.ERROR
    assert stated.figures(page) == []


def _book(pages: int = 6, *, tagged_from: int = 0, weight: int = 0) -> bytes:
    """A tagged book: each page a heading "Chapter n", a Figure with alt text "Figure n" and a
    paragraph holding a link to the next page (an object reference in the tree), all in one
    structure tree whose number tree sits in the root. Pages before `tagged_from` are
    plain text, outside the tree. Each page carries `weight` bytes that no one draws."""
    rng = random.Random(7)
    doc = pymupdf.open()
    fonts = []
    for _ in range(pages):
        page = doc.new_page()
        page.insert_text((72, 100), "x")
        fonts.append(next(iter(page.get_fonts()))[4])
        if weight:
            pad = doc.get_new_xref()
            doc.update_object(pad, "<< /Type /XObject /Subtype /Form /BBox [0 0 1 1] >>")
            doc.update_stream(pad, rng.randbytes(weight))
            doc.xref_set_key(page.xref, "Pad", f"{pad} 0 R")
    for n in range(tagged_from, pages):
        doc[n].insert_link(
            {
                "kind": pymupdf.LINK_GOTO,
                "from": pymupdf.Rect(72, 495, 120, 510),
                "page": min(n + 1, pages - 1),
                "to": pymupdf.Point(72, 72),
            }
        )
    root, top = doc.get_new_xref(), doc.get_new_xref()
    nums = []
    kids = []
    for n in range(pages):
        page, font = doc[n], fonts[n]
        if n < tagged_from:
            doc.update_stream(
                page.get_contents()[0], f"BT /{font} 11 Tf 72 700 Td (Chapter {n}) Tj ET".encode()
            )
            continue
        content = (
            f"/H1 << /MCID 0 >> BDC BT /{font} 18 Tf 72 700 Td (Chapter {n}) Tj ET EMC\n"
            "/Figure << /MCID 1 >> BDC 0 g 100 600 20 0.6 re f EMC\n"
            f"/P << /MCID 2 >> BDC BT /{font} 11 Tf 72 500 Td (Body {n}) Tj ET EMC\n"
        )
        doc.update_stream(page.get_contents()[0], content.encode())
        annotation = doc.page_annot_xrefs(n)[0][0]
        made = []
        for kind, alt, kid in (
            ("H1", "", "0"),
            ("Figure", f"/Alt (Figure {n})", "1"),
            ("P", "", f"[2 << /Type /OBJR /Pg {page.xref} 0 R /Obj {annotation} 0 R >>]"),
        ):
            element = doc.get_new_xref()
            doc.update_object(
                element,
                f"<< /Type /StructElem /S /{kind} /P {top} 0 R /Pg {page.xref} 0 R /K {kid} "
                f"{alt} >>",
            )
            made.append(element)
        kids += made
        doc.xref_set_key(page.xref, "StructParents", str(2 * n))
        doc.xref_set_key(annotation, "StructParent", str(2 * n + 1))
        # the page's entry is an object of its own; the annotation's is its element
        array = doc.get_new_xref()
        doc.update_object(array, f"[{' '.join(f'{e} 0 R' for e in made)}]")
        nums.append(f"{2 * n} {array} 0 R {2 * n + 1} {made[2]} 0 R")
    refs = " ".join(f"{e} 0 R" for e in kids)
    doc.update_object(top, f"<< /Type /StructElem /S /Document /P {root} 0 R /K [{refs}] >>")
    # the number tree is written into the root itself, as some producers do
    doc.update_object(
        root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree << /Nums [{' '.join(nums)}] >> >>"
    )
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    doc.xref_set_key(doc.pdf_catalog(), "Lang", "(en)")
    doc.set_toc([[1, f"Chapter {n}", n + 1] for n in range(tagged_from, pages)])
    return doc.tobytes()


def _lazily_repaired(data: bytes, *, marker: bool = False) -> bytes:
    """`data` as a file whose cross-reference table says its catalog has no structure tree (and,
    with `marker`, that an earlier version of the move wrote it), while the catalog it was written
    with follows the table under the same number, and page 0's contents entry is broken so that
    MuPDF repairs the file when the page first runs: a repair keeps the last copy of each object."""
    doc = pymupdf.open(stream=data)
    catalog = doc.pdf_catalog()
    original = doc.xref_object(catalog, compressed=True)
    contents = doc[0].get_contents()[0]
    doc.xref_set_key(catalog, "StructTreeRoot", "null")
    if marker:
        doc.xref_set_key(catalog, "RSStructMoved", "true")
    written = doc.tobytes(garbage=0, deflate=True, use_objstms=0)
    start = written.rindex(b"\nxref\n") + 6
    head = re.match(rb"(\d+) (\d+)\r?\n", written[start:])
    assert head is not None
    row = start + head.end() + (contents - int(head.group(1))) * 20
    offset = written.index(b"\n%d 0 obj" % catalog) + 1
    broken = written[:row] + b"%010d 00000 n \n" % offset + written[row + 20 :]
    assert len(broken) == len(written)
    return broken + b"\n%d 0 obj\n%s\nendobj\n" % (catalog, original.encode())


def test_a_part_cut_from_later_pages_is_a_small_tagged_pdf_with_their_tags():
    book = _book(8, weight=60_000)
    part = pdf_probe.extract(book, [4, 5])
    found = tagged.read(part, [0, 1])
    assert [(h.page, h.text) for h in found.headings] == [(0, "Chapter 4"), (1, "Chapter 5")]
    assert [(f.page, f.alt) for f in found.figures] == [(0, "Figure 4"), (1, "Figure 5")]
    parts = pymupdf.open(stream=part)
    assert [stated.read_page(parts[i]).level for i in (0, 1)] == [stated.TREE, stated.TREE]
    # the tree names only the part's pages, so the other pages are not kept alive by it
    assert len(part) < 2.5 * 60_000
    # its outline is the book's entries that land on it, and a link to a page it does not hold
    # is gone, so it cannot keep that page
    assert parts.get_toc() == [[1, "Chapter 4", 1], [1, "Chapter 5", 2]]
    assert [link["page"] for link in parts[0].get_links()] == [1]
    assert parts[1].get_links() == []
    # and the tree holds no reference to the link that went with it
    held = [
        target
        for xref in range(1, parts.xref_length())
        if "OBJR" in (text := parts.xref_object(xref))
        for target in re.findall(r"/Obj\s+(null|\d+ 0 R)", text)
    ]
    assert held
    assert "null" not in held
    facts = source_facts.measure(part, pages=[0, 1], elements=[], fixes=[])
    assert (facts.tagged, facts.has_lang) == (True, True)
    # a page of thousands of links to pages the part drops is cut in one pass, not in the time an
    # upload's cut may take (one delete for each link took 5 s for 2,000)
    many = pymupdf.open()
    for number in range(3):
        many.new_page().insert_text((72, 72), f"page {number}")
    links = []
    for i in range(3000):
        link = many.get_new_xref()
        many.update_object(
            link,
            f"<< /Type /Annot /Subtype /Link /Rect [72 {80 + i % 500} 80 {82 + i % 500}] "
            f"/Border [0 0 0] /Dest [{many[2].xref} 0 R /XYZ 0 0 0] >>",
        )
        links.append(f"{link} 0 R")
    many.xref_set_key(many[0].xref, "Annots", f"[{' '.join(links)}]")
    start = time.monotonic()
    cut = pymupdf.open(stream=pdf_probe.extract(many.tobytes(), [0, 1]))
    assert time.monotonic() - start < 3
    assert cut[0].get_links() == []
    # and a page of thousands of web links, all kept, costs milliseconds in the cut and in every
    # reader of the product (PyMuPDF's own walk of them took 5 s for 3,000 and 35 s for 8,000,
    # and saving the part with its equal objects merged 3 s)
    web = pymupdf.open()
    for number in range(2):
        web.new_page().insert_text((72, 72), f"page {number}")
    links = []
    for i in range(8000):
        link = web.get_new_xref()
        web.update_object(
            link,
            f"<< /Type /Annot /Subtype /Link /Rect [72 {80 + i % 500} 80 {82 + i % 500}] "
            f"/Border [0 0 0] /A << /S /URI /URI (https://example.org/{i}) >> >>",
        )
        links.append(f"{link} 0 R")
    web.xref_set_key(web[0].xref, "Annots", f"[{' '.join(links)}]")
    source = web.tobytes()
    start = time.monotonic()
    part = pdf_probe.extract(source, [0, 1])
    assert time.monotonic() - start < 2
    start = time.monotonic()
    assert source_facts.measure(part, pages=[0, 1], elements=[], fixes=[]).links == 8000
    assert len(text_pass.read_pdf(part, [0, 1]).links[0]) == 8000
    assert time.monotonic() - start < 2
    # an /Annots that is an object of its own is the array of every page that names it: the cut
    # rewrites it once, so each kept page keeps the links to kept pages and none holds a null for
    # one it took out, and thousands of entries are not read again for each page
    share = pymupdf.open()
    for number in range(21):
        share.new_page().insert_text((72, 72), f"page {number}")
    away = share.get_new_xref()
    share.update_object(
        away,
        f"<< /Type /Annot /Subtype /Link /Rect [72 80 90 90] /Border [0 0 0] "
        f"/Dest [{share[20].xref} 0 R /Fit] >>",
    )
    near = share.get_new_xref()
    share.update_object(
        near,
        f"<< /Type /Annot /Subtype /Link /Rect [72 100 90 110] /Border [0 0 0] "
        f"/Dest [{share[1].xref} 0 R /Fit] >>",
    )
    array = share.get_new_xref()
    share.update_object(array, f"[{' '.join(f'{away} 0 R {near} 0 R' for _ in range(10_000))}]")
    for number in range(20):
        share.xref_set_key(share[number].xref, "Annots", f"{array} 0 R")
    start = time.monotonic()
    shared = pymupdf.open(stream=pdf_probe.extract(share.tobytes(), list(range(20))))
    assert time.monotonic() - start < 2
    for page in shared:
        kind, value = shared.xref_get_key(page.xref, "Annots")
        assert kind == "xref"
        assert "null" not in shared.xref_object(int(value.split()[0]))
    assert [len(page_links.links_of(page)) for page in (shared[0], shared[19])] == [10_000] * 2
    # The upload probe counts that array once for each page that names it, before it loads a
    # page: 20 pages of 20,000 entries is 400,000 (a real course file has at most 165 on a page
    # and 22,844 in all), as does a page that lists 5,001. A small shared array is accepted.
    with pytest.raises(pdf_probe.ProbeRejected) as refused:
        pdf_probe.probe(share.tobytes(), max_pages=50)
    assert refused.value.code == "too_many_links"
    one = pymupdf.open()
    one.new_page().insert_text((72, 72), "x")
    one.xref_set_key(one[0].xref, "Annots", f"[{' '.join(f'{near} 0 R' for _ in range(5_001))}]")
    with pytest.raises(pdf_probe.ProbeRejected) as refused:
        pdf_probe.probe(one.tobytes(), max_pages=50)
    assert refused.value.code == "too_many_links"
    small = pymupdf.open()
    for number in range(21):
        small.new_page().insert_text((72, 72), f"page {number}")
    list_of = small.get_new_xref()
    small.update_object(list_of, f"[{' '.join(f'{near} 0 R' for _ in range(100))}]")
    for number in range(21):
        small.xref_set_key(small[number].xref, "Annots", f"{list_of} 0 R")
    assert pdf_probe.probe(small.tobytes(), max_pages=50) == 21


def test_a_part_whose_pages_the_tree_does_not_cover_does_not_say_it_is_tagged():
    # Pages 0 to 3 are outside the tree: a part of them has no tags to keep, and /MarkInfo
    # says "tagged" only when the part's own tree resolves.
    book = _book(8, tagged_from=4)
    plain = pdf_probe.extract(book, [1, 2])
    assert not tagged.read(plain, [0, 1])
    facts = source_facts.measure(plain, pages=[0, 1], elements=[], fixes=[])
    assert facts.tagged is False
    assert facts.has_lang is True  # the language is the document's, tags or none
    both = pdf_probe.extract(book, [3, 4])  # one plain page, one in the tree
    assert [f.alt for f in tagged.read(both, [0, 1]).figures] == ["Figure 4"]


def test_two_elements_painting_at_the_same_point_keep_their_own_characters(monkeypatch):
    # Two overprinted lines of different elements: each character goes to the element whose
    # glyph it is. Where two glyphs are the same character at the same point the page cannot
    # say whose each is, and it does not say.
    def over(first, second):
        def content(f):
            return (
                f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td ({first}) Tj ET EMC\n"
                f"/H1 << /MCID 1 >> BDC BT /{f} 11 Tf 72.2 700 Td ({second}) Tj ET EMC\n"
            )

        return stated.read_page(_marked_page(content, [("P", 0, ""), ("H1", 1, "")]))

    distinct = over("AB", "XY")
    assert (distinct.level, distinct.why) == (stated.TREE, "")
    assert {g.standard: _text(distinct, g) for g in distinct.groups if g.chars} == {
        "P": "AB",
        "H1": "XY",
    }
    same = over("AB", "AB")
    assert (same.level, same.why) == (stated.ORDER, stated.CHARS)

    # A page that cannot be stated for that still gives the headings whose own characters are
    # theirs; the one whose characters are another element's too is left out, and counted.
    def fallen(f):
        return (
            f"/H1 << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (Title) Tj ET EMC\n"
            f"/P << /MCID 1 >> BDC BT /{f} 11 Tf 72 600 Td (AB) Tj ET EMC\n"
            f"/H2 << /MCID 2 >> BDC BT /{f} 11 Tf 72.2 600 Td (AB) Tj ET EMC\n"
        )

    kids = [("H1", 0, ""), ("P", 1, ""), ("H2", 2, "")]
    assert stated.read_page(_marked_page(fallen, kids)).level == stated.ORDER
    found = stated.tags(_marked_page(fallen, kids))
    assert (found.headings, found.left_out) == (((1, "Title"),), 1)

    # A heading whose characters spell nothing has nothing to say: it is counted apart from the
    # ones left out. A page that could not be read (too much work, or an error) whose own
    # sequences name headings counts them as left out; that page is unread.
    def blank(f):
        return (
            f"/H1 << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td ( ) Tj ET EMC\n"
            f"/P << /MCID 1 >> BDC BT /{f} 11 Tf 72 600 Td (AB) Tj ET EMC\n"
        )

    empty = stated.tags(_marked_page(blank, [("H1", 0, ""), ("P", 1, "")]))
    assert (empty.headings, empty.left_out, empty.empty) == ((), 0, 1)

    def give_up(failure):
        def run(*_a):
            raise failure

        return run

    for failure in (stated._Failed(stated.LIMIT), RuntimeError("boom")):
        with monkeypatch.context() as patched:
            patched.setattr(stated, "_resolve", give_up(failure))
            page = _marked_page(fallen, kids)
            gave = stated.tags(page)
            assert (gave.headings, gave.left_out, stated.unread(page)) == ((), 2, True)
            counted = tagged.read(page.parent.tobytes(), [0])
            assert (counted.headings_left_out, counted.headings_empty, counted.unread) == (
                2,
                0,
                [0],
            )
    # A space two elements set at one place goes to the element of the character before it,
    # so each keeps its own word boundaries.
    spaced = over("A B", "X Y")
    assert (spaced.level, spaced.why) == (stated.TREE, "")
    assert {g.standard: _text(spaced, g) for g in spaced.groups if g.chars} == {
        "P": "A B",
        "H1": "X Y",
    }

    def outside(f):
        return (
            f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (AB) Tj ET EMC\n"
            f"/Artifact BMC BT /{f} 11 Tf 72 600 Td (CD) Tj ET EMC\n"
            f"BT /{f} 11 Tf 72.2 600 Td (CD) Tj ET\n"
        )

    # What is outside every element (an artifact over unmarked text) is not told apart: it does
    # not stop the page being read, the text is the unmarked's (content wins over an artifact),
    # and the element keeps its own.
    unmarked = stated.read_page(_marked_page(outside, [("P", 0, "")]))
    assert (unmarked.level, unmarked.why) == (stated.TREE, "")
    assert [_text(unmarked, g) for g in unmarked.groups if g.standard == "P"] == ["AB"]
    assert (_text(unmarked, unmarked.unmarked), _text(unmarked, unmarked.artifact)) == ("CDCD", "")

    # Text the page shows only as a clip (it paints nothing) belongs to the marked content it
    # was shown in, not to the element whose text came before it: an artifact's clip text after
    # an element's words stays out of the element's. Where the page shows such text in more than
    # one place the page cannot say which is which, and does not say.
    def clipped(*shows):
        def content(f):
            return f"/P << /MCID 0 >> BDC BT /{f} 11 Tf 72 700 Td (Hi) Tj ET EMC\n" + "".join(
                shows
            ).replace("FONT", f)

        return stated.read_page(_marked_page(content, [("P", 0, ""), ("H1", 1, "")]))

    watermark = "/Artifact BMC BT 7 Tr /FONT 11 Tf 72 650 Td (WM) Tj ET EMC\n"
    after = clipped(watermark)
    assert (after.level, after.why) == (stated.TREE, "")
    assert [_text(after, g) for g in after.groups if g.standard == "P"] == ["Hi"]
    assert (_text(after, after.artifact), _text(after, after.unmarked)) == ("WM", "")
    heading = "/H1 << /MCID 1 >> BDC BT 7 Tr /FONT 11 Tf 72 600 Td (Cl) Tj ET EMC\n"
    both = clipped(watermark, heading)
    assert (both.level, both.why) == (stated.ORDER, stated.CHARS)
    # The same on the element's own line, in its font, where MuPDF puts both in one span: the
    # clip text does not take the owner of the character before it (the space MuPDF puts
    # between the two is the element's).
    beside = "/Artifact BMC BT 7 Tr /FONT 11 Tf 84.2 700 Td (WM) Tj ET EMC\n"
    line = clipped(beside)
    assert (line.level, line.why) == (stated.TREE, "")
    assert [_text(line, g).strip() for g in line.groups if g.standard == "P"] == ["Hi"]
    assert (_text(line, line.artifact), _text(line, line.unmarked)) == ("WM", "")
    # no character of any page read is left in no group
    assert [_in_no_group(s) for s in (distinct, spaced, unmarked, after, line)] == [0] * 5


def test_a_tree_that_lists_one_element_again_and_again_is_read_in_bounded_time(monkeypatch):
    # One element that is not of a standard type, listed 45 times at each of four levels: a
    # search for the Figure below it that visits every listing again takes half a minute.
    n = 45
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "x")
    doc.update_stream(page.get_contents()[0], b"/Figure <</MCID 0>> BDC 72 600 50 50 re f EMC")
    root, d, a, f, parents, b, c, e, g = (doc.get_new_xref() for _ in range(9))
    at = f"/Pg {page.xref} 0 R"

    def listing(x):
        return " ".join([f"{x} 0 R"] * n)

    doc.update_object(g, f"<< /S /Zz /P {e} 0 R /K [] >>")
    doc.update_object(e, f"<< /S /Zz /P {c} 0 R /K [{listing(g)}] >>")
    doc.update_object(c, f"<< /S /Zz /P {b} 0 R /K [{listing(e)}] >>")
    doc.update_object(b, f"<< /S /Zz /P {d} 0 R /K [{listing(c)}] >>")
    doc.update_object(f, f"<< /S /Figure /P {a} 0 R {at} /K 0 /Alt (pic) >>")
    doc.update_object(a, f"<< /S /Zz /P {d} 0 R {at} /K [{f} 0 R] >>")
    doc.update_object(d, f"<< /S /Document /P {root} 0 R /K [{listing(b)} {a} 0 R] >>")
    doc.update_object(parents, f"<< /Nums [0 [{f} 0 R]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    data = doc.tobytes()
    start = time.monotonic()
    found = tagged.read(data, [0])
    stated.read_page(runnable_page(data))
    assert time.monotonic() - start < 5
    assert [x.alt for x in found.figures] in ([], ["pic"])  # a page too much work says nothing
    # The same cost from the other side: one element that is not of a standard type holds all
    # the Figures, and the Document lists it and then another such element 2,900 times. Each
    # Figure is found by looking below the skipped children of the Document, which costs the
    # whole listing for each Figure unless what is below them is indexed once.
    pages, per, listed = 4, 500, 2900
    doc = pymupdf.open()
    for number in range(pages):
        doc.new_page().insert_text((72, 100), "x")
        marks = "".join(f"/Figure <</MCID {i}>> BDC 72 600 5 5 re f EMC\n" for i in range(per))
        doc.update_stream(doc[number].get_contents()[0], marks.encode())
    root, d, holder, other, parents = (doc.get_new_xref() for _ in range(5))
    figures, nums = [], []
    for number in range(pages):
        made = [doc.get_new_xref() for _ in range(per)]
        for i, f in enumerate(made):
            at = f"/Pg {doc[number].xref} 0 R"
            doc.update_object(f, f"<< /S /Figure /P {holder} 0 R {at} /K {i} /Alt (pic) >>")
        figures += made
        nums.append(f"{number} [{' '.join(f'{f} 0 R' for f in made)}]")
        doc.xref_set_key(doc[number].xref, "StructParents", str(number))
    doc.update_object(
        holder, f"<< /S /Zz /P {d} 0 R /K [{' '.join(f'{f} 0 R' for f in figures)}] >>"
    )
    doc.update_object(other, f"<< /S /Zq /P {d} 0 R /K [] >>")
    doc.update_object(
        d,
        f"<< /S /Document /P {root} 0 R /K [{holder} 0 R {' '.join([f'{other} 0 R'] * listed)}] >>",
    )
    doc.update_object(parents, f"<< /Nums [{' '.join(nums)}] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    start = time.monotonic()
    found = tagged.read(doc.tobytes(), range(pages))
    assert time.monotonic() - start < 10
    assert len(found.figures) == pages * per
    assert found.alt_count == pages * per

    # The same cost in an element's own list: one skipped element holds a Figure and 100,000
    # integers, and 40 skipped elements each list it. Looking below each of them for the Figure
    # walks its whole list again unless it is read, and charged, once.
    def tagged_file(doc, root, parents, d):
        doc.update_object(parents, f"<< /Nums [0 [{fig} 0 R]] >>")
        doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
        doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
        return doc.tobytes(deflate=True, use_objstms=1, garbage=1)

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "x")
    doc.update_stream(page.get_contents()[0], b"/Figure <</MCID 0>> BDC 72 600 50 50 re f EMC")
    root, d, x, fig, parents = (doc.get_new_xref() for _ in range(5))
    holders = [doc.get_new_xref() for _ in range(40)]
    for h in holders:
        doc.update_object(h, f"<< /S /Zz /P {d} 0 R /K [{x} 0 R] >>")
    ints = " ".join(str(i + 1) for i in range(100_000))
    doc.update_object(x, f"<< /S /Zq /P {holders[0]} 0 R /K [{fig} 0 R {ints}] >>")
    doc.update_object(fig, f"<< /S /Figure /P {x} 0 R /Pg {page.xref} 0 R /K 0 /Alt (pic) >>")
    doc.update_object(
        d, f"<< /S /Document /P {root} 0 R /K [{' '.join(f'{h} 0 R' for h in holders)}] >>"
    )
    doc.xref_set_key(page.xref, "StructParents", "0")
    start = time.monotonic()
    found = tagged.read(tagged_file(doc, root, parents, d), [0])
    assert time.monotonic() - start < 5
    assert [x.alt for x in found.figures] == ["pic"]  # not read as none, and not left unmarked
    assert found.alt_count == 1

    # Twelve pages that each paint 200,000 fills inside a paragraph name no heading, so the
    # painting device is never run for them: they spend what the content run spends, and the
    # document's work lasts for every page (running the device on each used it up at page 8).
    doc = pymupdf.open()
    body = doc.get_new_xref()
    doc.update_object(body, "<< >>")
    doc.update_stream(body, b"/P <</MCID 0>> BDC\n" + b"0 0 1 1 re f\n" * 200_000 + b"EMC\n")
    root, d, parents = (doc.get_new_xref() for _ in range(3))
    paragraphs = []
    for number in range(12):
        page = doc.new_page()
        doc.xref_set_key(page.xref, "Contents", f"{body} 0 R")
        doc.xref_set_key(page.xref, "StructParents", str(number))
        paragraphs.append(doc.get_new_xref())
        doc.update_object(paragraphs[-1], f"<< /S /P /P {d} 0 R /Pg {page.xref} 0 R /K 0 >>")
    kids = " ".join(f"{p} 0 R" for p in paragraphs)
    doc.update_object(d, f"<< /S /Document /P {root} 0 R /K [{kids}] >>")
    nums = " ".join(f"{number} [{p} 0 R]" for number, p in enumerate(paragraphs))
    doc.update_object(parents, f"<< /Nums [{nums}] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    start = time.monotonic()
    found = tagged.read(doc.tobytes(deflate=True, garbage=1), range(12))
    assert time.monotonic() - start < 30
    assert (found.unread, found.headings, found.headings_left_out) == ([], [], 0)

    # A heading, or a figure, drawn only by a form inside a tiling pattern's cell is named by the
    # form's own tree keys: the page's own sequences name none, but its cell is run all the same.
    found = tagged.read(pattern_cell_pdf("H1"), [0])
    assert found.headings == [tagged.TaggedHeading(0, 1, "Heading words")]
    found = tagged.read(pattern_cell_pdf("Figure"), [0])
    assert found.alt_count == 1
    assert len(stated.figures(runnable_page(pattern_cell_pdf("Figure")))) == 1
    # a Table drawn only so is built from its stated grid too, whether the pattern is in the
    # page's own resources or in those of a form the page paints
    for through in ("page", "form"):
        (grid,) = _tables(pattern_table_pdf(through))
        assert "stated table grid" in grid.reasons[-1]
        assert _grid(grid)[1] == ["alpha", "12", "3"]

    # MuPDF's own walk of the tree costs it 15 s for a page that alternates between two Figures
    # 10,000 times behind 100,000 listings of one small element, and as much inside a tiling cell
    # painted by a fill and a stroke, or inside a form with its own `/StructParent`. The
    # upload moves the tree off the catalog, so MuPDF never runs a page of a file that has one
    # (nothing is counted, nothing is stripped), and the reader reads the tree from where it
    # was moved to: every file is moved, rendered, its text layer read and its tree read in time.
    paints = "q /Pattern cs /P0 scn 0 0 100 100 re f Q q /Pattern CS /P0 SCN 5 w 0 0 100 100 re S Q"
    both = "/Pattern cs /P0 scn /Pattern CS /P0 SCN 0 0 100 100 re B"
    hostile = [
        walled_file(alternating(10_000)),
        walled_file(f"/Figure <</MCID 0>> BDC {paints} EMC", cell=alternating(1_500)),
        walled_file(f"/Figure <</MCID 0>> BDC {both} EMC", cell=alternating(50), listed=10),
        walled_file("/Fm0 Do " * 10, form=alternating(2_000), form_key="/StructParent"),
    ]
    start = time.monotonic()
    for data in hostile:
        moved = structure_move.move(data)
        plain = pymupdf.open(stream=moved)
        assert plain.xref_get_key(plain.pdf_catalog(), "StructTreeRoot")[0] == "null"
        assert plain.xref_get_key(plain.pdf_catalog(), structure_move.PRIVATE_KEY)[0] == "xref"
        plain[0].get_pixmap(dpi=72)
        plain[0].get_text("dict", flags=pymupdf.TEXT_COLLECT_STRUCTURE)
        assert structure_move.move(data) == moved  # the same file gives the same bytes
        assert structure_move.for_pages(moved) is moved  # and a moved file is not moved again
        tagged.read(moved, [0])
        assert source_facts.structure_notices(moved) == []
    assert time.monotonic() - start < 20
    # A file MuPDF repairs only when a page first runs (its table is whole and says the catalog has
    # no tree, one object's row is broken, the catalog with its tree follows the table) is moved
    # through the path that reopens the repaired file, writes it, edits it and writes again, and
    # says it was repaired.
    moved = structure_move.move(_lazily_repaired(_book(3)))
    plain = pymupdf.open(stream=moved)
    assert plain.xref_get_key(plain.pdf_catalog(), "StructTreeRoot")[0] == "null"
    assert structure_move.repaired(plain) and tagged.read(moved, [0]).headings
    # A file that says it was moved is not believed. This one carries the key an earlier version
    # of the move wrote, its cross-reference table says the catalog has no tree, and the catalog
    # it was written with, tree and all, follows the table: MuPDF repairs the file when the first
    # page runs and reads the tree again. Every bytes that `move` did not make are moved.
    lazy = _lazily_repaired(_book(3), marker=True)
    unmoved = pymupdf.open(stream=lazy)
    unmoved[0].get_pixmap(dpi=36)
    assert structure_move.has_tree(unmoved)  # the shape does what it is built for
    moved = structure_move.for_pages(lazy)
    plain = pymupdf.open(stream=moved)
    plain[0].get_pixmap(dpi=36)
    plain[0].get_text("dict", flags=pymupdf.TEXT_COLLECT_STRUCTURE)
    assert not structure_move.has_tree(plain)
    assert plain.xref_get_key(plain.pdf_catalog(), structure_move.PRIVATE_KEY)[0] == "xref"
    assert tagged.read(moved, [0]).headings
    assert structure_move.for_pages(structure_move.for_pages(lazy)) is moved  # and moved once
    again = structure_move.for_pages(
        bytes(bytearray(moved))
    )  # moved bytes of another object: moved again
    assert again is not moved and not structure_move.has_tree(pymupdf.open(stream=again))
    assert tagged.read(again, [0]).headings  # and the tree it holds is kept

    # A file whose pages and tree MuPDF finds only once every object is loaded (a fresh open sees
    # no page and no tree, the object check repairs it into a one-page file with a tree) is
    # moved from that view: its bytes are never handed back as they came, so no page of it runs
    # with the tree. A file with no page after the full load gives no bytes at all.
    shaped = no_pages_until_loaded()
    fresh = pymupdf.open(stream=shaped)
    assert (fresh.page_count, structure_move.has_tree(fresh)) == (0, False)  # the shape is built
    moved = structure_move.for_pages(shaped)
    assert moved != shaped
    plain = pymupdf.open(stream=moved)
    plain[0].get_pixmap(dpi=36)
    plain[0].get_text("dict", flags=pymupdf.TEXT_COLLECT_STRUCTURE)
    assert (plain.page_count, structure_move.has_tree(plain)) == (1, False)
    assert plain.xref_get_key(plain.pdf_catalog(), structure_move.PRIVATE_KEY)[0] == "xref"
    empty = no_pages_until_loaded(copies=False)
    with pytest.raises(structure_move.NoPages):
        structure_move.for_pages(empty)
    assert all(made is not empty for _, made in structure_move._KEPT)  # and none is kept

    # A file MuPDF cannot write with object streams (a real book lists 97 objects it cannot load)
    # is moved without them, not turned away.
    written = pymupdf.Document.tobytes

    def no_packing(doc, *args, **kwargs):
        if kwargs.get(
            "use_objstms"
        ):  # a failed packed write leaves the document it edited as it is
            doc.xref_set_key(doc.pdf_catalog(), "Pages", "null")
            raise RuntimeError("cannot find object in xref")
        return written(doc, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Document, "tobytes", no_packing)
    unpacked = structure_move.move(_book(3))  # written again from the original bytes
    plain = pymupdf.open(stream=unpacked)
    assert not structure_move.has_tree(plain) and plain.page_count == 3
    assert tagged.read(unpacked, [0]).headings
    # A write that loses a page is not taken for the file moved.
    book = _book(3)
    monkeypatch.setattr(
        pymupdf.Document,
        "tobytes",
        lambda doc, *args, **kwargs: doc.delete_page(2) or written(doc, *args, **kwargs),
    )
    with pytest.raises(structure_move.NotMoved):
        structure_move.move(book)
    monkeypatch.undo()

    # The ParentTree is read once for the document, each entry charged: 400,001 entries of a
    # number tree with none of the page's keys, and 20,000 forms each with a key it has not.
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "x")
    forms = 20_000
    made = [doc.get_new_xref() for _ in range(forms)]
    for i, form in enumerate(made):
        doc.update_object(
            form,
            f"<< /Type /XObject /Subtype /Form /BBox [0 0 600 800] /Resources << >> "
            f"/StructParent {900_000 + i} >>",
        )
        doc.update_stream(form, b"/Figure <</MCID 0>> BDC 0 0 5 5 re f EMC")
    page = doc[0]
    names = " ".join(f"/F{i} {form} 0 R" for i, form in enumerate(made))
    doc.xref_set_key(page.xref, "Resources", f"<< /XObject << {names} >> >>")
    doc.update_stream(page.get_contents()[0], " ".join(f"/F{i} Do" for i in range(forms)).encode())
    root, d, parents = (doc.get_new_xref() for _ in range(3))
    doc.update_object(d, f"<< /S /Document /P {root} 0 R /K [] >>")
    nums = " ".join(f"{i} []" for i in range(400_001))
    doc.update_object(parents, f"<< /Nums [{nums}] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "999999")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    packed = doc.tobytes(deflate=True, use_objstms=1, garbage=1)
    moved = structure_move.move(packed)
    # object streams stay object streams: the move keeps every object number (1.19 times the
    # packed file here), where the unpacked write it replaced made 1.57 times
    assert len(moved) <= len(packed) * 1.3
    assert structure_move.move(packed) == moved  # the same file gives the same bytes
    # ... because the file's /ID is made from the bytes the move began with, not new at each write
    ident = hashlib.sha256(packed).hexdigest()[:32].upper()
    value = pymupdf.open(stream=moved).xref_get_key(-1, "ID")[1]
    assert re.findall(r"<([0-9A-F]+)>", value)[1:] == [ident]
    start = time.monotonic()
    found = tagged.read(moved, [0])
    stated.read_page(runnable_page(moved))
    assert time.monotonic() - start < 20  # 3.2 s under the slot; an entry read per form is hours
    assert found.figures == []

    # A chain that never reaches the root, named by 60,000 sequences: each link walked is charged
    # and the failed walk is made once, however many sequences name it.
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    root, parents = doc.get_new_xref(), doc.get_new_xref()
    chain = [doc.get_new_xref() for _ in range(stated.MAX_DEPTH)]
    for i, element in enumerate(chain):
        above = chain[i + 1] if i + 1 < len(chain) else root  # the root does not list the top
        kids = f"[{chain[i - 1]} 0 R]" if i else "[0]"
        doc.update_object(element, f"<< /S /P /P {above} 0 R /K {kids} >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K [] /ParentTree {parents} 0 R >>")
    doc.update_object(parents, f"<< /Nums [0 [{chain[0]} 0 R]] >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    stream = doc.get_new_xref()
    doc.update_object(stream, "<< >>")
    doc.update_stream(stream, b"/P <</MCID 0>> BDC 0 0 1 1 re f EMC\n" * 60_000)
    doc.xref_set_key(page.xref, "Contents", f"{stream} 0 R")
    moved = structure_move.move(doc.tobytes(deflate=True))
    start = time.monotonic()
    found = stated.read_page(runnable_page(moved))
    # The outcome is the point: with the failed walk made once the page is read to its end (1.8 s
    # under the slot) and says its sequences name no element; made again for each sequence it
    # runs into the work limit instead (3.2 s). The time only has to say the work is bounded.
    assert time.monotonic() - start < 10
    assert (found.level, found.why) == (stated.MARKED, stated.UNRESOLVED)


def test_an_element_whose_kids_are_all_on_cut_pages_does_not_claim_a_kept_pages_content():
    # An element's own /Pg is the page its sequence numbers are on, and a kid with none inherits
    # its parent's. Cut to page 0, the Div's /Pg (page 1) is gone, and a kid of it on page 1
    # must not turn into one of page 0, where the same number belongs to another element.
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), "x")
    doc.new_page().insert_text((72, 90), "x")
    on_a, on_b = doc[0], doc[1]
    mark = "/P <</MCID {}>> BDC 72 {} 5 5 re f EMC "
    both = mark.format(0, 700) + mark.format(1, 600) + mark.format(2, 500)
    doc.update_stream(on_a.get_contents()[0], both.encode())
    doc.update_stream(on_b.get_contents()[0], mark.format(0, 700).encode())
    root, sect, div, q, r, p, parents = (doc.get_new_xref() for _ in range(7))
    a, b = on_a.xref, on_b.xref
    doc.update_object(q, f"<< /S /P /P {sect} 0 R /Pg {a} 0 R /K 0 >>")
    doc.update_object(r, f"<< /S /P /P {div} 0 R /Pg {a} 0 R /K 1 >>")
    doc.update_object(p, f"<< /S /P /P {div} 0 R /K [<< /Type /MCR /Pg {a} 0 R /MCID 2 >> 0] >>")
    doc.update_object(div, f"<< /S /Div /P {sect} 0 R /Pg {b} 0 R /K [{r} 0 R {p} 0 R] >>")
    doc.update_object(sect, f"<< /S /Sect /P {root} 0 R /Pg {a} 0 R /K [{q} 0 R {div} 0 R] >>")
    doc.update_object(parents, f"<< /Nums [0 [{q} 0 R {r} 0 R {p} 0 R] 1 [{p} 0 R]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {sect} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(a, "StructParents", "0")
    doc.xref_set_key(b, "StructParents", "1")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    part = pymupdf.open(stream=pdf_probe.extract(doc.tobytes(), [0]))
    statement = stated.read_page(part[0])
    assert (statement.level, statement.why) == (stated.TREE, "")
    # the paragraph of the cut Div keeps the sequence it names and not the bare number, which
    # in the part would be sequence 0 of the kept page
    kids = [
        re.search(r"/K \[(.*?)\]\s*>>\s*$", part.xref_object(xref), re.S).group(1)
        for xref in range(1, part.xref_length())
        if "/MCR" in part.xref_object(xref)
    ]
    assert len(kids) == 1
    assert not re.search(r"(?<![\w/])0(?![\w])", re.sub(r"<<.*?>>", "", kids[0], flags=re.S))


# ----------------------------------------------------------------- the tables the file states

_FIRST = (72, 100, [80, 80, 80], 18, [["a", "b", "c"], ["1", "", "3"], ["4", "5", "6"]])
_SECOND = (72, 164, [120, 120], 18, [["x", "y"], ["7", "8"], ["9", "10"], ["11", "12"]])


def _tables(data):
    return [e for e in analyze(data).elements if e.kind is Kind.TABLE]


def _grid(element):
    cells = element.table.cells
    return [[c.text for c in cells if c.row == r] for r in range(element.table.rows)]


def test_two_tables_the_file_states_stay_two_tables_each_to_its_own_rules():
    # The structure tree is off the reader the table detector uses, so the tables are the file's
    # to state: where the cells are, and where the grid ends.
    # (the file lists a row's shading beside its cells, as a `Span` that owns no character)
    first, second = _tables(table_file([_FIRST, _SECOND], shaded_row=(0, 1)))
    assert _grid(first) == [["a", "b", "c"], ["1", "", "3"], ["4", "5", "6"]]
    assert _grid(second) == [["x", "y"], ["7", "8"], ["9", "10"], ["11", "12"]]
    assert first.table.header_rows == 1
    # a first row the file states as the header that holds a value ("20") reads as data, as it
    # does in any table (a calendar's first entry is not what the columns are called)
    dates = [["March", "20", "Monday"], ["April", "3", "Friday"], ["May", "9", "Sunday"]]
    (calendar,) = _tables(table_file([(72, 100, [80, 80, 80], 18, dates)]))
    assert _grid(calendar) == dates and calendar.table.header_rows == 0
    # a grid whose cell borders are drawn one cell at a time, with a gap between the rows, has
    # its empty middle column on those borders
    widths = [60, 150, 60]
    borders = "0.6 w " + " ".join(
        f"{72 + sum(widths[:c])} {727 - 18 * r} {w} 15 re S"
        for r in range(3)
        for c, w in enumerate(widths)
    )
    rows = [["a", "", "c"], ["1", "", "3"], ["4", "", "6"]]
    (gapped,) = _tables(table_file([(72, 100, widths, 18, rows, False)], drawn=borders))
    (middle,) = [c for c in gapped.table.cells if (c.row, c.col) == (0, 1)]
    assert (middle.bbox[0], middle.bbox[2]) == (pytest.approx(132.0), pytest.approx(282.0))
    # each ends at its own outer rule, though the text of the second stops well short of it
    assert (first.bbox[2], second.bbox[2]) == (pytest.approx(312.0), pytest.approx(312.0))
    assert first.bbox[3] < second.bbox[1]
    # the page has no other text of the cells: it is in the tables, and the sentence is left
    elements = analyze(table_file([_FIRST, _SECOND])).elements
    assert [e.text for e in elements if e.kind is Kind.PARAGRAPH] == ["Results of the trial"]


def test_a_drawing_in_a_cell_of_a_stated_table_stays_a_drawing():
    rows = [["h1", "h2"], ["one", "two"], ["three", "four"]]
    data = table_file([(72, 100, [120, 120], 30, rows)], figure_in_cell=(0, 2, 1))
    (table,) = _tables(data)
    assert _grid(table) == rows
    figures = [e for e in analyze(data).elements if e.kind is Kind.FIGURE]
    assert len(figures) == 1 and figures[0].bbox[1] >= table.bbox[1]


def test_a_stated_tables_frame_is_all_its_own_and_stays_on_the_page():
    # A table the page cannot show (its cells stand at the corners of the page) is no obstacle to
    # the table among them: this one is built to the whole of its ruled frame, which leaves no
    # drawing behind over it.
    corners = (20, 30, [540, 20], 365, [["w00", "w01"], ["w10", "w11"]], False)
    inner = (72, 500, [80, 80, 80], 18, [["a", "b", "c"], ["1", "", "3"], ["4", "5", "6"]])
    data = table_file([corners, inner], ragged=0)
    (table,) = _tables(data)
    assert table.bbox[2] == pytest.approx(312.0)
    assert not [e for e in analyze(data).elements if e.kind is Kind.FIGURE]
    # a drawing that lies close under the table (a bar chart 2 points below) is not its frame
    bars = "0.8 w 72 236 240 50 re S 0 g " + " ".join(
        f"{82 + 40 * k} 236 24 {10 + 8 * k} re f" for k in range(5)
    )
    chart = analyze(table_file([inner], drawn=bars)).elements
    (figure,) = [e for e in chart if e.kind is Kind.FIGURE]
    assert figure.bbox[1] >= 554 and figure.bbox[3] == pytest.approx(606)
    # a frame that runs on past the edge of the page is not followed past it
    edge = (515, 100, [40, 40], 18, [["x", "y"], ["7", "8"]])
    (table,) = _tables(table_file([edge], drawn="0.6 w 595 82 40 18 re S"))
    assert table.bbox[2] <= 595


def test_a_tree_the_page_does_not_bear_out_makes_no_table_and_leaves_its_neighbour():
    # The tree gives the first table's last row one cell fewer than the page paints: not a table
    # the page can show, so its text stays text, in order, and the second table is as before.
    elements = analyze(table_file([_FIRST, _SECOND], ragged=0)).elements
    (second,) = [e for e in elements if e.kind is Kind.TABLE]
    assert _grid(second) == [["x", "y"], ["7", "8"], ["9", "10"], ["11", "12"]]
    text = [e.text for e in elements if e.kind is Kind.PARAGRAPH]
    assert text[0] == "Results of the trial"
    assert text[1:] == ["a", "b", "c", "1", "3", "4", "5", "6"]
    # a file that says nothing of its structure is read as it was: no stated table
    assert not _tables(table_file([_FIRST, _SECOND], tree="none"))


def test_a_table_listed_again_and_again_in_the_tree_is_read_in_bounded_time():
    start = time.monotonic()
    tables = _tables(table_file([_FIRST, _SECOND], listed=20_000))
    assert time.monotonic() - start < 15
    assert [t.table.rows for t in tables] == [3, 4]
    # A cell of thousands of Figures and rules all over the table: each rule has to be told from
    # the Figures near it, which is not a question for every Figure.
    start = time.monotonic()
    tables = _tables(table_file([_FIRST, _SECOND], crowd=(3000, 3000)))
    assert time.monotonic() - start < 15
    assert [t.table.rows for t in tables] == [3, 4]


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
