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
