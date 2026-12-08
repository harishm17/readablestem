"""Shared builders for the tests of the structure bound: a tagged PDF whose tree is long and
whose page (or form, or pattern cell) alternates between two figures."""

from __future__ import annotations

import pymupdf

from readablestem.core import structure_move


def runnable_page(data, number=0):
    """Page `number` of `data` as the pipeline opens it: the structure tree moved off the
    catalog (`core.structure_move`), where the reader finds it."""
    return structure_move.open_for_pages(data)[number]


def walled_file(page_stream, cell=None, listed=100_000, form=None, form_key="/StructParent"):
    """The file of that page: its two Figures behind `listed` listings of one small element.
    With `cell`, the stream of a tiling pattern the page's stream paints with (`/P0`); with
    `form`, the stream of a form the page's stream draws (`/Fm0`), which carries `form_key`: 0."""
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 100), "x")
    doc.update_stream(doc[0].get_contents()[0], page_stream.encode())
    root, d, y, parents, f0, f1, tile, xobj = (doc.get_new_xref() for _ in range(8))
    for i, f in enumerate((f0, f1)):
        doc.update_object(f, f"<< /S /Figure /P {d} 0 R /Pg {doc[0].xref} 0 R /K {i} /Alt (pic) >>")
    doc.update_object(y, f"<< /S /Span /P {d} 0 R /K [] >>")
    kids = " ".join([f"{y} 0 R"] * listed + [f"{f0} 0 R", f"{f1} 0 R"])
    doc.update_object(d, f"<< /S /Document /P {root} 0 R /K [{kids}] >>")
    doc.update_object(parents, f"<< /Nums [0 [{f0} 0 R {f1} 0 R]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {d} 0 R /ParentTree {parents} 0 R >>")
    resources = ""
    if cell is not None:
        doc.update_object(
            tile,
            "<< /Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 10 10] "
            "/XStep 10 /YStep 10 /Resources << >> >>",
        )
        doc.update_stream(tile, cell.encode())
        resources += f"/Pattern << /P0 {tile} 0 R >> "
    if form is not None:
        doc.update_object(
            xobj,
            f"<< /Type /XObject /Subtype /Form /BBox [0 0 600 800] /Resources << >> "
            f"{form_key} 0 >>",
        )
        doc.update_stream(xobj, form.encode())
        resources += f"/XObject << /Fm0 {xobj} 0 R >> "
    if resources:
        doc.xref_set_key(doc[0].xref, "Resources", f"<< {resources}>>")
    doc.xref_set_key(doc[0].xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes(deflate=True, use_objstms=1, garbage=1)


def alternating(n):
    return "".join(f"/Figure <</MCID {i % 2}>> BDC 72 600 5 5 re f EMC\n" for i in range(n))


def no_pages_until_loaded(*, copies: bool = True) -> bytes:
    """A file whose cross-reference stream gives a catalog with no tree and a page tree of no
    pages, while one object stream's row points at a page object: a fresh open finds no page, and
    loading every object (the upload's object check) makes MuPDF repair the file from the copies
    written after the table, a catalog with a structure tree and a one-page tree. Without
    `copies` there is nothing to repair into: a file with no pages."""
    content = b"/P <</MCID 0>> BDC BT /F1 12 Tf 20 100 Td (neutral) Tj ET EMC"
    inner, header = b"<< /Junk 1 >>", b"7 0 "
    packed = b"<< /Type /ObjStm /N 1 /First %d /Length %d >>\nstream\n" % (
        len(header),
        len(header + inner),
    )
    objects = {
        1: b"<< /Type /Catalog /Pages 2 0 R /MarkInfo << /Marked true >> >>",
        2: b"<< /Type /Pages /Kids [] /Count 0 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 200 200] /Contents 4 0 R "
        b"/Resources << /Font << /F1 6 0 R >> >> /StructParents 0 >>",
        4: b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream",
        5: b"<< /Type /StructTreeRoot /K [10 0 R] /ParentTree 11 0 R >>",
        6: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        8: packed + header + inner + b"\nendstream",
        10: b"<< /Type /StructElem /S /P /P 5 0 R /Pg 3 0 R /K 0 >>",
        11: b"<< /Nums [0 [10 0 R]] >>",
    }
    out, where = b"%PDF-1.7\n", {}
    for number, body in objects.items():
        where[number] = len(out)
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    start = len(out)
    rows = {0: (0, 0, 65535), 7: (2, 8, 0), 8: (1, where[3], 0), 9: (0, 0, 0), 12: (1, start, 0)}
    table = b"".join(
        bytes([kind]) + a.to_bytes(4, "big") + b.to_bytes(2, "big")
        for kind, a, b in (rows.get(n) or (1, where.get(n, 0), 0) for n in range(13))
    )
    out += b"12 0 obj\n<< /Type /XRef /Size 13 /W [1 4 2] /Root 1 0 R /Length %d >>\n" % len(table)
    out += b"stream\n" + table + b"\nendstream\nendobj\nstartxref\n%d\n%%%%EOF\n" % start
    if copies:  # the catalog and page tree MuPDF finds when it repairs
        out += b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R /StructTreeRoot 5 0 R >>\nendobj\n"
        out += b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n"
    return out


def empty_heading_pdf() -> bytes:
    """A tagged page: a heading whose element paints only a space, then a paragraph."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "x")
    font = next(iter(page.get_fonts()))[4]
    stream = (
        f"/H1 << /MCID 0 >> BDC BT /{font} 11 Tf 72 700 Td ( ) Tj ET EMC\n"
        f"/P << /MCID 1 >> BDC BT /{font} 11 Tf 72 600 Td (A paragraph of plain words.) Tj ET EMC\n"
    )
    doc.update_stream(page.get_contents()[0], stream.encode())
    root, top, parents, heading, body = (doc.get_new_xref() for _ in range(5))
    for xref, kind, mcid in ((heading, "H1", 0), (body, "P", 1)):
        doc.update_object(
            xref, f"<< /Type /StructElem /S /{kind} /P {top} 0 R /Pg {page.xref} 0 R /K {mcid} >>"
        )
    doc.update_object(
        top, f"<< /Type /StructElem /S /Document /P {root} 0 R /K [{heading} 0 R {body} 0 R] >>"
    )
    doc.update_object(parents, f"<< /Nums [0 [{heading} 0 R {body} 0 R]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()
