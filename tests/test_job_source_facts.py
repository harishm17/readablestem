"""pipeline.source_facts: what the input PDF gives a screen-reader user, as numbers.

PDFs are made here with PyMuPDF: an untagged one with pictures, links, bookmarks, a
title and a bold maths letter, and a tagged one whose structure tree gives some figures
alt text (one through a role map). Facts degrade one by one: a file that cannot be
opened still gets the counts that come from the elements.
"""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.core.types import (
    Element,
    EquationFix,
    Fix,
    Kind,
    Status,
)
from readablestem.pipeline import tagged
from readablestem.pipeline.layout import stated
from readablestem.pipeline.source_facts import flattened_parts, measure, structure_parts
from tagged_support import runnable_page
from test_layout_analyze import font_page

MATH = "http://www.w3.org/1998/Math/MathML"


def png(width: int = 60, height: int = 40) -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pixmap.set_rect(pixmap.irect, (90, 120, 200))
    return pixmap.tobytes("png")


def tagged_pdf(*, alts: list[str | None], role_map: bool = False, later: list[str] = ()) -> bytes:
    """A page of two pictures, each painted inside a marked-content sequence, and a structure
    tree with one figure element per entry of `alts` (None: no /Alt). With `role_map`, the
    second element uses a custom type mapped to Figure. `later` adds a second page whose
    pictures carry those alt texts."""
    doc = pymupdf.open()
    elements: list[tuple[int, int, str | None, bool]] = []  # page, mcid, alt, custom type
    for number, texts in enumerate([alts, list(later)]):
        if number and not texts:
            break
        page = doc.new_page()
        page.insert_text((72, 72), "Tagged")
        for i in range(len(texts)):
            top = 100 + 120 * i
            page.insert_image(pymupdf.Rect(72, top, 272, top + 100), stream=png())
        font = next(iter(page.get_fonts()))[4]
        names = [image[7] for image in page.get_images()]
        stream = f"/P << /MCID 0 >> BDC BT /{font} 11 Tf 72 720 Td (Tagged) Tj ET EMC\n"
        for i, (name, alt) in enumerate(zip(names, texts, strict=True)):
            top = 500 - 120 * i
            draw = f"q 200 0 0 100 72 {top} cm /{name} Do Q"
            stream += f"/Figure << /MCID {i + 1} >> BDC {draw} EMC\n"
            elements.append((number, i + 1, alt, role_map and number == 0 and i == 1))
        first, *rest = page.get_contents()
        doc.update_stream(first, stream.encode())
        for extra in rest:
            doc.update_stream(extra, b"")
    root, top, parents = (doc.get_new_xref() for _ in range(3))
    made: dict[int, list[int]] = {}
    for number, mcid, alt, custom in elements:
        xref = doc.get_new_xref()
        alt_entry = f" /Alt ({alt})" if alt is not None else ""
        doc.update_object(
            xref,
            f"<< /Type /StructElem /S {'/Diagram' if custom else '/Figure'}{alt_entry} "
            f"/P {top} 0 R /Pg {doc[number].xref} 0 R /K {mcid} >>",
        )
        made.setdefault(number, []).append(xref)
    kids = " ".join(f"{x} 0 R" for xs in made.values() for x in xs)
    doc.update_object(top, f"<< /Type /StructElem /S /Document /P {root} 0 R /K [{kids}] >>")
    nums = " ".join(
        f"{n} [null {' '.join(f'{x} 0 R' for x in xs)}]" for n, xs in sorted(made.items())
    )
    doc.update_object(parents, f"<< /Nums [{nums}] >>")
    roles = " /RoleMap << /Diagram /Figure >>" if role_map else ""
    doc.update_object(
        root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R{roles} >>"
    )
    for number in made:
        doc.xref_set_key(doc[number].xref, "StructParents", str(number))
    catalog = doc.pdf_catalog()
    doc.xref_set_key(catalog, "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(catalog, "MarkInfo", "<< /Marked true >>")
    doc.xref_set_key(catalog, "Lang", "(en-GB)")
    data = doc.tobytes()
    doc.close()
    return data


def equation(eid: str, bbox=(70, 105, 140, 125), **kw) -> Element:
    return Element(id=eid, kind=Kind.EQUATION, page=0, bbox=bbox, order=1, display="block", **kw)


def eq_fix(eid: str, mathml: str, status: Status = Status.ACCEPTED) -> Fix:
    return Fix(element_id=eid, kind=Kind.EQUATION, status=status, confidence=0.9,
               equation=EquationFix(latex="x", mathml=mathml, speech="x"))  # fmt: skip


def math(body: str) -> str:
    return f'<math xmlns="{MATH}" display="block">{body}</math>'


# --------------------------------------------------------------------------- structure


@pytest.mark.parametrize(
    ("body", "parts"),
    [
        ("<mi>x</mi><mo>=</mo><mn>5</mn>", []),
        ("<mfrac><mi>a</mi><mi>b</mi></mfrac>", ["fraction"]),
        ("<msup><mi>λ</mi><mn>2</mn></msup>", ["power"]),
        ("<msup><mi>A</mi><mrow><mo>−</mo><mn>1</mn></mrow></msup>", ["superscript"]),
        ("<msup><mi>f</mi><mo>′</mo></msup>", []),  # a prime reads the same on one line
        ("<msub><mi>v</mi><mn>0</mn></msub>", ["subscript"]),
        ("<msubsup><mi>x</mi><mn>1</mn><mn>2</mn></msubsup>", ["power", "subscript"]),
        ("<msqrt><mi>x</mi></msqrt>", ["root"]),
        ("<munderover><mo>∑</mo><mi>i</mi><mi>n</mi></munderover>", ["limits"]),
        ("<mtable><mtr><mtd><mn>1</mn></mtd></mtr></mtable>", ["rows"]),
        # An aligned derivation: its rows are lines of the text layer, only the fraction
        # inside is lost.
        (
            "<mtable><mtr><mtd><mi>v</mi></mtd><mtd><mo>=</mo></mtd><mtd><mfrac><mi>d</mi>"
            "<mi>t</mi></mfrac></mtd></mtr><mtr><mtd></mtd><mtd><mrow><mo>=</mo></mrow></mtd>"
            "<mtd><mn>2</mn></mtd></mtr></mtable>",
            ["fraction"],
        ),
        (
            "<mtable><mtr><mtd><mi>x</mi></mtd><mtd><mi>x</mi><mo>&gt;</mo><mn>0</mn></mtd>"
            "</mtr></mtable>",
            ["rows"],  # cases: a relation inside a cell, not starting one
        ),
        ("<mover><mi>v</mi><mo>→</mo></mover>", ["accent"]),
        ("<mfrac><msqrt><mi>x</mi></msqrt><mn>2</mn></mfrac>", ["fraction", "root"]),
    ],
)
def test_structure_parts_name_what_one_line_of_text_loses(body, parts):
    assert structure_parts(math(body)) == parts


def test_structure_parts_of_unparseable_or_huge_mathml_are_unknown():
    assert structure_parts("<math><mfrac>") == []
    assert structure_parts("") == []
    assert structure_parts(math("<mfrac><mi>a</mi><mi>b</mi></mfrac>" * 20_000)) == []


def test_a_script_the_text_layer_keeps_is_not_lost():
    element = equation("p1-e1", text="x² + 1")
    fix = eq_fix("p1-e1", math("<msup><mi>x</mi><mn>2</mn></msup><mo>+</mo><mn>1</mn>"))
    assert flattened_parts(element, fix) == []
    fraction = eq_fix("p1-e1", math("<mfrac><msup><mi>x</mi><mn>2</mn></msup><mn>2</mn></mfrac>"))
    assert flattened_parts(element, fraction) == ["fraction"]


# --------------------------------------------------------------------------- the PDF


@pytest.mark.parametrize(("font", "lost"), [("CMBX10", 2), ("Symbol-Bold", 0)])
def test_a_bold_symbol_font_code_is_not_a_bold_plain_letter(font, lost):
    # TeX's bold a and b are plain letters in the text layer; in a bold Symbol font the same
    # codes are an alpha and a beta, which keep their bold.
    equation_box = equation("p1-e1", bbox=(60, 70, 140, 100))
    pdf = font_page(font, ["a b"])
    facts = measure(pdf, pages=[0], elements=[equation_box], fixes=[])
    assert facts.bold_maths_letters == lost


def counted(data: bytes, pages: list[int]):
    """The facts of the pages as a job gives them: with the count `tagged.read` made of them."""
    return measure(
        data,
        pages=pages,
        elements=[],
        fixes=[],
        figures_with_alt=tagged.read(data, pages).alt_count,
    )


def crowded_pdf(chains: int, depth: int) -> bytes:
    """One page: a picture with alt text inside a Figure, and `chains` more Figures each at the
    end of a chain of `depth` Divs, more tree than the reader reads for one page."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(72, 72, 272, 272), stream=png(200, 200))
    name = page.get_images()[0][7]
    marks = "".join(f"/Figure <</MCID {i + 1}>> BDC 10 700 5 5 re f EMC\n" for i in range(chains))
    picture = f"/Figure <</MCID 0>> BDC q 200 0 0 200 72 520 cm /{name} Do Q EMC\n"
    doc.update_stream(page.get_contents()[0], (picture + marks).encode())
    root, top, parents, pic = (doc.get_new_xref() for _ in range(4))
    at = f"/Pg {page.xref} 0 R"
    doc.update_object(pic, f"<< /S /Figure /P {top} 0 R {at} /K 0 /Alt (A red square) >>")
    figures, tops = [pic], [pic]
    for i in range(chains):
        figure = doc.get_new_xref()
        divs = [doc.get_new_xref() for _ in range(depth)]
        for j, div in enumerate(divs):
            above = top if j == 0 else divs[j - 1]
            below = divs[j + 1] if j + 1 < depth else figure
            doc.update_object(div, f"<< /S /Div /P {above} 0 R /K [{below} 0 R] >>")
        doc.update_object(figure, f"<< /S /Figure /P {divs[-1]} 0 R {at} /K {i + 1} /Alt (a) >>")
        figures.append(figure)
        tops.append(divs[0])
    doc.update_object(
        top, f"<< /S /Document /P {root} 0 R /K [{' '.join(f'{t} 0 R' for t in tops)}] >>"
    )
    doc.update_object(parents, f"<< /Nums [0 [{' '.join(f'{f} 0 R' for f in figures)}]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()


def test_alt_text_is_counted_on_the_analysed_pages_through_the_role_map(monkeypatch):
    # Page 1 has a figure with alt text too: a job that analysed page 0 alone does not claim it.
    data = tagged_pdf(alts=["A cart", "A graph"], role_map=True, later=["Another cart"])
    one = counted(data, [0])
    assert (one.tagged, one.images, one.images_with_alt) == (True, 2, 2)
    both = counted(data, [0, 1])
    assert (both.images, both.images_with_alt) == (3, 3)
    bare = counted(tagged_pdf(alts=[None, "A graph"], later=["Another cart"]), [0])
    assert bare.images_with_alt == 1
    # a caller that has not read the tree makes no claim
    assert measure(data, pages=[0], elements=[], fixes=[]).images_with_alt is None
    # nor does one whose reader gave up on the page: it is not "0 of 1 pictures have alt text"
    crowd = crowded_pdf(400, 60)
    assert counted(crowd, [0]).images_with_alt == 1
    monkeypatch.setattr(stated, "MAX_TREE_WORK", 1_000)
    crowded = counted(crowd, [0])
    assert (crowded.tagged, crowded.images, crowded.images_with_alt) == (True, 1, None)


def picture_both_ways() -> bytes:
    """One page: a picture whose element holds it by marks (`/K 0`) and by reference (an `OBJR`
    to the image), with alt text, and a second picture the tree does not mention."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Tagged")
    page.insert_image(pymupdf.Rect(72, 200, 172, 300), stream=png(60, 40))
    page.insert_image(pymupdf.Rect(72, 400, 172, 500), stream=png(50, 50))
    first = page.get_images()[0][0]
    first_name, second_name = (image[7] for image in page.get_images())
    stream = (
        f"/Figure << /MCID 0 >> BDC q 100 0 0 100 72 492 cm /{first_name} Do Q EMC\n"
        f"q 100 0 0 100 72 292 cm /{second_name} Do Q\n"
    )
    contents, *rest = page.get_contents()
    doc.update_stream(contents, stream.encode())
    for extra in rest:
        doc.update_stream(extra, b"")
    root, top, parents, figure = (doc.get_new_xref() for _ in range(4))
    doc.xref_set_key(first, "StructParent", "1")
    doc.update_object(
        figure,
        f"<< /Type /StructElem /S /Figure /P {top} 0 R /Pg {page.xref} 0 R /Alt (A cart) "
        f"/K [0 << /Type /OBJR /Obj {first} 0 R >>] >>",
    )
    doc.update_object(top, f"<< /Type /StructElem /S /Document /P {root} 0 R /K [{figure} 0 R] >>")
    doc.update_object(parents, f"<< /Nums [0 [{figure} 0 R] 1 {figure} 0 R] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()


def test_a_picture_the_tree_holds_by_marks_and_by_reference_is_one_picture():
    data = picture_both_ways()
    assert [f.alt for f in stated.figures(runnable_page(data))] == ["A cart"]
    assert [(f.page, f.alt) for f in tagged.read(data, [0]).figures] == [(0, "A cart")]
    facts = counted(data, [0])
    assert (facts.images, facts.images_with_alt) == (2, 1)  # not "2 of 2 have alt text"
