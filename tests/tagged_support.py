"""Shared builders for the tests of the structure bound: a tagged PDF whose tree is long and
whose page (or form, or pattern cell) alternates between two figures."""

from __future__ import annotations

import random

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


def table_file(
    tables,
    *,
    tree: str = "stated",
    paragraph: str = "Results of the trial",
    listed: int = 0,
    figure_in_cell: tuple[int, int, int] | None = None,
    ragged: int | None = None,
    shaded_row: tuple[int, int] | None = None,
    crowd: tuple[int, int] | None = None,
    drawn: str = "",
    inset: float = 4,
):
    """A one-page tagged file of `Table` elements with ruled cells, for the stated-table path.
    Each table is `(left, top, widths, row_height, rows)` in page units from the top-left, where
    `rows` is a list of cell-text lists; a text of several lines (separated by `|`) is several
    marked paragraphs in one cell, and a cell given as `(text, rows, columns)` covers that many,
    which the tree states as its `RowSpan` and `ColSpan`. The cells are stroked rectangles
    (artifacts). With `tree="none"` the file has no structure tree, only the marked content.
    `listed` lists the first table's first row that many more times (a hostile tree);
    `figure_in_cell` is
    `(table, row, column)` of a cell that also holds a drawing the tree states as a Figure; with
    `ragged` the tree of that table gives its last row one cell fewer than the page paints (the
    last two cells' text in one element). `shaded_row` is `(table, row)` of a row whose shading,
    a filled rectangle with no text, is a `Span` the tree lists in the row beside its cells.
    A table's tuple may end with `False` for a table whose cells are not ruled. `drawn` is more
    content stream, in the page's own units from its bottom-left, drawn as an artifact.
    `crowd` is `(figures, rules)`: that many Figures, each one small drawing, in the second cell of
    the first table's second row, and that many short rules (artifacts) inside the table's box.
    `inset` is how far in from its cell's rule the text of a cell starts."""
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_text((72, 60), "x")
    font = next(iter(page.get_fonts()))[4]
    stream = [f"/P <</MCID 0>> BDC BT /{font} 11 Tf 72 780 Td ({paragraph}) Tj ET EMC\n"]
    elements = [("P", None)]  # (type, children) by MCID; table cells are filled in below
    cells_of: list[list[list[list[int]]]] = []  # table -> row -> cell -> the MCIDs it holds
    figure_mcid = None
    scatter = random.Random(7)
    span_of: dict[int, str] = {}  # the first MCID of a cell that covers more -> its attributes
    shading: dict[tuple[int, int], int] = {}  # (table, row) -> the MCID of its shading
    for t, (left, top, widths, height, rows, *ruled) in enumerate(tables):
        cells_of.append([])
        taken = set()  # the places cells of the rows above reach down into
        for r, row in enumerate(rows):
            cells_of[t].append([])
            y = top + r * height
            if shaded_row == (t, r):
                shading[t, r] = len(elements)
                elements.append(("Span", None))
                stream.append(
                    f"/Span <</MCID {shading[t, r]}>> BDC 0.9 g {left:.1f} {842 - y - height:.1f} "
                    f"{sum(widths)} {height} re f 0 g EMC\n"
                )
            for c, cell in enumerate(row):
                text, down, across = (cell, 1, 1) if isinstance(cell, str) else cell
                col = next(k for k in range(len(widths)) if (r, k) not in taken)
                taken.update((r + i, col + k) for i in range(down) for k in range(across))
                x, w = left + sum(widths[:col]), sum(widths[col : col + across])
                if (down, across) != (1, 1):
                    span_of[len(elements)] = f"/RowSpan {down} /ColSpan {across}"
                if not ruled or ruled[0]:
                    stream.append(
                        f"/Artifact BMC 0.6 w {x:.1f} {842 - y - down * height:.1f} {w} "
                        f"{down * height} re S EMC\n"
                    )
                lines = text.split("|") if text else [""]
                kids = []
                for k, line in enumerate(lines):
                    mcid = len(elements)
                    elements.append(("P", None))
                    kids.append(mcid)
                    base = 842 - y - height + 6 + (len(lines) - 1 - k) * 13
                    stream.append(
                        f"/P <</MCID {mcid}>> BDC BT /{font} 10 Tf {x + inset:.1f} {base:.1f} Td "
                        f"({line}) Tj ET EMC\n"
                    )
                if figure_in_cell == (t, r, c):
                    figure_mcid = len(elements)
                    elements.append(("Figure", None))
                    stream.append(
                        f"/Figure <</MCID {figure_mcid}>> BDC 0 g {x + w - 22:.1f} "
                        f"{842 - y - height + 4:.1f} 16 16 re f EMC\n"
                    )
                if crowd and (t, r, c) == (0, 1, 1):
                    for _ in range(crowd[0]):
                        kids.append(len(elements))
                        elements.append(("Figure", None))
                        stream.append(
                            f"/Figure <</MCID {kids[-1]}>> BDC {x + scatter.uniform(0, w - 2):.1f} "
                            f"{842 - y - scatter.uniform(2, height):.1f} 0.5 0.5 re f EMC\n"
                        )
                cells_of[t][r].append(kids + ([figure_mcid] if figure_in_cell == (t, r, c) else []))
    if crowd:
        left, top, widths, height, rows, *_ = tables[0]
        stream.append("/Artifact BMC 0 g\n")
        for _ in range(crowd[1]):
            x, y = (
                scatter.uniform(left, left + sum(widths) - 9),
                top + scatter.uniform(0, 3 * height),
            )
            stream.append(f"{x:.1f} {842 - y:.1f} {scatter.uniform(3, 9):.1f} 0.3 re f\n")
        stream.append("EMC\n")
    if drawn:
        stream.append(f"/Artifact BMC {drawn} EMC\n")
    doc.update_stream(page.get_contents()[0], "".join(stream).encode())
    if ragged is not None:
        last = cells_of[ragged][-1]
        last[-2:] = [last[-2] + last[-1]]
    if tree == "stated":
        number = [doc.get_new_xref() for _ in elements]
        root, top, parents = (doc.get_new_xref() for _ in range(3))
        at = f"/Pg {page.xref} 0 R"
        owner = {}  # MCID -> its cell
        table_refs = []
        for t, rows in enumerate(cells_of):
            table = doc.get_new_xref()
            row_refs = []
            for r, row in enumerate(rows):
                tr = doc.get_new_xref()
                cell_refs = []
                for kids in row:
                    cell = doc.get_new_xref()
                    owner.update({m: cell for m in kids})
                    first = len(row_refs) == 0 and len(rows) > 2
                    kind = "TH" if first else "TD"
                    refs = " ".join(f"{number[m]} 0 R" for m in kids)
                    spans = f"/A << /O /Table {span_of[kids[0]]} >>" if kids[0] in span_of else ""
                    doc.update_object(cell, f"<< /S /{kind} /P {tr} 0 R {spans} /K [{refs}] >>")
                    cell_refs.append(f"{cell} 0 R")
                if (t, r) in shading:
                    owner[shading[t, r]] = tr
                    cell_refs.append(f"{number[shading[t, r]]} 0 R")
                doc.update_object(tr, f"<< /S /TR /P {table} 0 R /K [{' '.join(cell_refs)}] >>")
                row_refs.append(f"{tr} 0 R")
            again = row_refs[:1] * listed if t == 0 else []
            body = " ".join(row_refs + again)
            doc.update_object(table, f"<< /S /Table /P {top} 0 R /K [{body}] >>")
            table_refs.append(f"{table} 0 R")
        for mcid, (kind, _) in enumerate(elements):
            alt = " /Alt (a square)" if kind == "Figure" else ""
            parent = owner.get(mcid, top)
            doc.update_object(number[mcid], f"<< /S /{kind} /P {parent} 0 R {at} /K {mcid}{alt} >>")
        listing = " ".join([f"{number[0]} 0 R", *table_refs])
        doc.update_object(top, f"<< /S /Document /P {root} 0 R /K [{listing}] >>")
        marks = " ".join(f"{x} 0 R" for x in number)
        doc.update_object(parents, f"<< /Nums [0 [{marks}]] >>")
        doc.update_object(
            root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>"
        )
        doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()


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


def pattern_cell_pdf(kind: str) -> bytes:
    """A tagged page whose one `kind` element (`H1`, or `Figure`) is drawn only by a form inside a
    tiling pattern's cell: the page's own XObject table is empty, the form keeps its own
    `/StructParents`, and the page's own sequences name a paragraph."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 100), "x")
    entry = next(iter(page.get_fonts()))
    font_ref, font = entry[0], entry[4]
    drawn = (
        f"/H1 <</MCID 0>> BDC BT /{font} 18 Tf 72 700 Td (Heading words) Tj ET EMC"
        if kind == "H1"
        else "/Figure <</MCID 0>> BDC 0 g 72 650 100 80 re f EMC"
    )
    form, pattern, root, top, parents, element, body = (doc.get_new_xref() for _ in range(7))
    doc.update_object(
        form,
        "<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] /StructParents 1 "
        f"/Resources << /Font << /{font} {font_ref} 0 R >> >> >>",
    )
    doc.update_stream(form, drawn.encode())
    doc.update_object(
        pattern,
        "<< /Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 612 792] "
        f"/XStep 612 /YStep 792 /Resources << /XObject << /Fm0 {form} 0 R >> >> >>",
    )
    doc.update_stream(pattern, b"/Fm0 Do")
    kind_, value = doc.xref_get_key(page.xref, "Resources")
    where = int(value.split()[0]) if kind_ == "xref" else page.xref
    doc.xref_set_key(
        where, "Pattern" if kind_ == "xref" else "Resources/Pattern", f"<< /P0 {pattern} 0 R >>"
    )
    content = (
        f"/P <</MCID 0>> BDC BT /{font} 11 Tf 72 600 Td (A paragraph of plain words.) Tj ET EMC\n"
        "/Pattern cs /P0 scn 0 0 612 792 re f\n"
    )
    doc.update_stream(page.get_contents()[0], content.encode())
    extra = " /Alt (a box)" if kind == "Figure" else ""
    doc.update_object(element, f"<< /S /{kind} /P {top} 0 R /Pg {page.xref} 0 R /K 0{extra} >>")
    doc.update_object(body, f"<< /S /P /P {top} 0 R /Pg {page.xref} 0 R /K 0 >>")
    doc.update_object(top, f"<< /S /Document /P {root} 0 R /K [{element} 0 R {body} 0 R] >>")
    doc.update_object(parents, f"<< /Nums [0 [{body} 0 R] 1 [{element} 0 R]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()


def pattern_table_pdf(through: str) -> bytes:
    """A tagged page whose only stated `Table` (4 rows by 3 columns, ruled cells) is drawn by a
    form that keeps its own `/StructParents`, and that form only inside a tiling pattern's cell.
    The pattern is in the page's own resources (`through="page"`) or in those of a form the page
    paints (`through="form"`)."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((1, 1), " ", fontsize=1)
    entry = next(iter(page.get_fonts()))
    font_ref, font = entry[0], entry[4]
    rows = [
        ["Name", "Mass", "Size"],
        ["alpha", "12", "3"],
        ["beta", "40", "7"],
        ["gamma", "9", "1"],
    ]
    root, top, parents, table, para, form, pattern, wrapper = (doc.get_new_xref() for _ in range(8))
    stream, row_cells, trs, mcid = [], [], [], 0
    for r, row in enumerate(rows):
        tr = doc.get_new_xref()
        cells = []
        for c, word in enumerate(row):
            cell, p = doc.get_new_xref(), doc.get_new_xref()
            doc.update_object(p, f"<< /S /P /P {cell} 0 R /Pg {page.xref} 0 R /K {mcid} >>")
            kind = "TH" if r == 0 else "TD"
            doc.update_object(cell, f"<< /S /{kind} /P {tr} 0 R /K [{p} 0 R] >>")
            stream.append(
                f"/P <</MCID {mcid}>> BDC BT /{font} 10 Tf {104 + 90 * c} {578 - 20 * r} Td "
                f"({word}) Tj ET EMC\n0.5 w {100 + 90 * c} {572 - 20 * r} 90 20 re S\n"
            )
            cells.append((cell, p))
            mcid += 1
        trs.append(tr)
        row_cells.append(cells)
        doc.update_object(
            tr, f"<< /S /TR /P {table} 0 R /K [{' '.join(f'{k} 0 R' for k, _ in cells)}] >>"
        )
    kids = " ".join(f"{t} 0 R" for t in trs)
    doc.update_object(table, f"<< /S /Table /P {top} 0 R /K [{kids}] >>")
    doc.update_object(
        form,
        (
            "<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] /StructParents 1 "
            f"/Resources << /Font << /{font} {font_ref} 0 R >> >> >>"
        ),
    )
    doc.update_stream(form, "".join(stream).encode())
    doc.update_object(
        pattern,
        "<< /Type /Pattern /PatternType 1 /PaintType 1 /TilingType 1 /BBox [0 0 612 792] "
        f"/XStep 612 /YStep 792 /Resources << /XObject << /Fm0 {form} 0 R >> >> >>",
    )
    doc.update_stream(pattern, b"/Fm0 Do")
    kind_, value = doc.xref_get_key(page.xref, "Resources")
    where = int(value.split()[0]) if kind_ == "xref" else page.xref
    prefix = "" if kind_ == "xref" else "Resources/"
    painted = "/Pattern cs /P0 scn 0 0 612 792 re f\n"
    if through == "page":
        doc.xref_set_key(where, prefix + "Pattern", f"<< /P0 {pattern} 0 R >>")
        body = painted
    else:
        doc.update_object(
            wrapper,
            "<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] "
            f"/Resources << /Pattern << /P0 {pattern} 0 R >> >> >>",
        )
        doc.update_stream(wrapper, painted.encode())
        doc.xref_set_key(where, prefix + "XObject", f"<< /Fm1 {wrapper} 0 R >>")
        body = "/Fm1 Do\n"
    content = (
        f"/P <</MCID 0>> BDC BT /{font} 11 Tf 100 700 Td (Some words above the table.) Tj ET EMC\n"
        + body
    )
    doc.update_stream(page.get_contents()[0], content.encode())
    doc.update_object(para, f"<< /S /P /P {top} 0 R /Pg {page.xref} 0 R /K 0 >>")
    doc.update_object(top, f"<< /S /Document /P {root} 0 R /K [{para} 0 R {table} 0 R] >>")
    cell_ps = " ".join(f"{p} 0 R" for cells in row_cells for _, p in cells)
    doc.update_object(parents, f"<< /Nums [0 [{para} 0 R] 1 [{cell_ps}]] >>")
    doc.update_object(root, f"<< /Type /StructTreeRoot /K {top} 0 R /ParentTree {parents} 0 R >>")
    doc.xref_set_key(page.xref, "StructParents", "0")
    doc.xref_set_key(doc.pdf_catalog(), "StructTreeRoot", f"{root} 0 R")
    doc.xref_set_key(doc.pdf_catalog(), "MarkInfo", "<< /Marked true >>")
    return doc.tobytes()
