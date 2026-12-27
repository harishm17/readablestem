"""layout.crop: region rendering, size limits, rotation, the document cache, threads, and
the child-process probe that keeps a crashing PDF from taking the process down."""

from __future__ import annotations

import itertools
import time
from collections import OrderedDict
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import Element, Kind
from readablestem.pipeline import glyph_boxes, tables
from readablestem.pipeline.layout import (
    LayoutError,
    access,
    analyze,
    clear_region,
    crop,
    release,
)


@pytest.fixture(autouse=True)
def empty_cache():
    release()
    yield
    release()


def element(bbox, page: int = 0) -> Element:
    return Element(id="p1-e0", kind=Kind.FIGURE, page=page, bbox=bbox, order=0)


def block_pdf(label: str = "") -> bytes:
    """A black 100 x 50 pt block at (100, 100); `label` makes the bytes unique."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.draw_rect(pymupdf.Rect(100, 100, 200, 150), color=(0, 0, 0), fill=(0, 0, 0))
    page.insert_text((72, 400), f"Some text {label}", fontsize=11)
    return doc.tobytes()


def test_crop_rejects_a_resolution_of_zero():
    with pytest.raises(ValueError):
        crop(block_pdf(), element((100, 100, 200, 150)), dpi=0)


def test_crop_reports_unreadable_and_encrypted_pdfs_like_analyze():
    with pytest.raises(LayoutError) as exc:
        crop(b"not a pdf", element((0, 0, 10, 10)))
    assert exc.value.code == "unreadable"
    doc = pymupdf.open()
    doc.new_page()
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    with pytest.raises(LayoutError) as exc:
        crop(locked, element((0, 0, 10, 10)))
    assert exc.value.code == "encrypted"


# ---------------------------------------------------------------- crash isolation

TABLE_SLIDES = Path(__file__).parents[1] / "data" / "authored" / "tables" / "slides" / "slides.pdf"


@pytest.fixture
def unprobed(monkeypatch):
    """Forget which documents passed the probe, so every test probes afresh."""
    monkeypatch.setattr(access, "_PROBED", OrderedDict())


def test_a_pdf_that_kills_the_renderer_is_unreadable_not_fatal(monkeypatch, unprobed):
    # MuPDF crashes the child (SIGSEGV): the file is unreadable, and the server stands.
    monkeypatch.setattr(
        access, "_PROBE_SCRIPT", "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)"
    )
    data = block_pdf()
    with pytest.raises(LayoutError) as exc:
        analyze(data)
    assert exc.value.code == "unreadable"
    with pytest.raises(LayoutError) as exc:
        crop(data, element((100, 100, 200, 150)))
    assert exc.value.code == "unreadable"
    # A SIGKILL this process did not send is the kernel's memory killer: the PDF asks for too
    # much, as for a page that runs out of the child's own memory.
    monkeypatch.setattr(
        access, "_PROBE_SCRIPT", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    )
    with pytest.raises(LayoutError) as exc:
        analyze(data)
    assert exc.value.code == "too_complex"


def test_a_pdf_that_hangs_the_renderer_is_too_complex_not_a_hang(monkeypatch, unprobed):
    monkeypatch.setattr(access, "_PROBE_SCRIPT", "import time; time.sleep(60)")
    monkeypatch.setattr(access, "PROBE_TIMEOUT_S", 0.5)
    started = time.monotonic()
    with pytest.raises(LayoutError) as exc:
        analyze(block_pdf())
    assert exc.value.code == "too_complex" and time.monotonic() - started < 10


_FAULT = "os.kill(os.getpid(), signal.SIGSEGV)"  # how MuPDF ended the child on the real page


_OPEN = "print('open', flush=True)"  # what the child writes once it has the document open


@pytest.mark.parametrize(
    ("child", "limited", "detector_reads", "not_searched", "read"),
    [
        (f"{_OPEN}\n{_FAULT}", True, "nothing", [0], [0]),
        (f"{_OPEN}\nos.kill(os.getpid(), signal.SIGKILL)", True, "nothing", [0], [0]),
        (f"{_OPEN}\ntime.sleep(60)", True, "nothing", [0], [0]),
        (f"{_OPEN}\ntime.sleep(2)", False, "the page", [], [0]),
        (f"{_OPEN}\nsys.exit(3)", True, "the page", [], [0]),
        (_FAULT, True, "the page", [], [0]),
        (
            f"{_OPEN}\nif sys.argv[1].startswith('0,'): time.sleep(60)",
            True,
            "the page",
            [0],
            [0, 1],
        ),
    ],
    ids=[
        "the page faults",
        "the kernel kills it for memory",
        "no time left",
        "an eval has no time limit",
        "the child itself fails",
        "the child faults before the file is open",
        "a slow page leaves the next its time",
    ],
)
def test_a_page_whose_reading_kills_the_table_detector_is_read_another_way(
    monkeypatch, child, limited, detector_reads, not_searched, read
):
    # arXiv 2501.02633, page 22: MuPDF ended the process inside the text extraction the
    # detector asks for (with the document's structure tree, which no page run has now). A page
    # the detector may not read at all is listed as not searched, which the conversion says. A
    # child that fails by itself has said nothing of the page: it is read as before; one the
    # kernel killed (SIGKILL not sent here) ran out of memory on the page, which the worker must
    # not read again. The clock is the machine's, so an eval waits for the child.
    monkeypatch.setattr(access, "_HUNTED", OrderedDict())
    # A slow page (over HUNT_PAGE_S) is not searched, and a new child goes on from the next.
    monkeypatch.setattr(access, "HUNT_TIMEOUT_S", 1.0)
    monkeypatch.setattr(access, "HUNT_PAGE_S", 0.5)
    script = f"import os, signal, sys, time\n{child}\nprint(*sys.argv[1].split(','), sep='\\n')"
    monkeypatch.setattr(access, "_HUNT_SCRIPT", script)
    read_in = []  # the page count of each document the detector read a page of, in process
    find_tables = pymupdf.Page.find_tables

    def watched(page: pymupdf.Page, *args, **kwargs):
        read_in.append(page.parent.page_count)
        return find_tables(page, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "find_tables", watched)
    slides = TABLE_SLIDES.read_bytes()
    pages = pymupdf.open(stream=slides).page_count
    assert pages > 1
    result = analyze(slides, pages=read, table_search_limited=limited)
    assert result.elements
    assert result.tables_not_searched == not_searched
    assert set(read_in) == {"the page": {pages}, "nothing": set()}[detector_reads]
    if detector_reads != "nothing":
        assert any(e.kind is Kind.TABLE for e in result.elements)


def _raises(*_args, **_kwargs):
    raise RuntimeError("the search failed")


@pytest.mark.parametrize(
    ("fault", "value"),
    [
        (("load_detector",), lambda: False),
        (("MAX_DETECTOR_ITEMS",), lambda: 0),
        ((pymupdf.Page, "find_tables"), lambda: _raises),
        (("_proposal",), lambda: _raises),
    ],
    ids=["no detector", "too many drawn items", "the search raises", "a grid cannot be read"],
)
def test_a_table_search_that_cannot_be_made_is_said_like_one_the_time_refused(
    monkeypatch, fault, value
):
    # Every table search not made is said (`tables_not_searched`), not only the ones the
    # document's time refused: a table there may be read as plain text. No time limit stopped
    # these, so the page is not listed and no "not finished" fact follows.
    target, name = (tables, fault[0]) if len(fault) == 1 else fault
    monkeypatch.setattr(target, name, value())
    slides = TABLE_SLIDES.read_bytes()
    result = analyze(slides, pages=[0], table_search_limited=False)
    assert result.tables_not_searched == []
    assert any(n.code == "tables_not_searched" and n.page == 0 for n in result.notices)


def test_a_page_that_is_only_a_drawing_does_not_say_its_table_search_was_not_made(monkeypatch):
    # The notice warns that a table may be read as plain text. A page layout reads no text on
    # (here axes and a staircase, kept as a figure) has no text a table could be lost in.
    monkeypatch.setattr(tables, "MAX_DETECTOR_ITEMS", 0)
    doc = pymupdf.open()
    shape = doc.new_page().new_shape()
    points = [(150, 211), (150, 371), (400, 371)]
    points += [(150 + 40 * (i + j), 366 - 25 * i) for i in range(6) for j in (0, 1)]
    for start, end in itertools.pairwise(points):
        shape.draw_line(start, end)
        shape.finish(color=(0, 0, 0.6), width=1)
    shape.commit()
    result = analyze(doc.tobytes(), table_search_limited=False)
    assert [e.kind for e in result.elements] == [Kind.FIGURE]
    assert not [n for n in result.notices if n.code == "tables_not_searched"]


def test_a_figures_picture_is_cut_clear_of_the_text_beside_it():
    """The box is close, not exact: the sentence above and the caption below ran through the
    picture's edges. Another block's line moves the edge; a label of the drawing, or a drawing
    that would lose something, does not."""

    def page_with(art: pymupdf.Rect) -> bytes:
        doc = pymupdf.open()
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 100), "The sled slows down as shown in the picture.", fontsize=11)
        page.draw_rect(art, color=(0, 0, 0), fill=(0, 0, 0))
        page.insert_text((150, 116), "time in seconds", fontsize=9)
        page.insert_text((90, 212), "Figure 4 The sled and its forces", fontsize=9)
        page.insert_text((90, 223), "against its time in seconds", fontsize=9)
        return doc.tobytes()

    figure = element((80, 98, 300, 210)).model_copy(
        update={"caption": "Figure 4 The sled and its forces against its time in seconds"}
    )
    text = "The sled slows down as shown in the picture. Its time in seconds is measured."
    above = Element(
        id="p1-e1", kind=Kind.PARAGRAPH, page=0, bbox=(70, 85, 400, 104), order=1, text=text
    )
    region = clear_region(page_with(pymupdf.Rect(90, 120, 280, 190)), figure, [above])
    assert region is not None
    x0, top, x1, bottom = region
    assert 100 < top < 109 and 190 < bottom < 206  # clear of both lines, the label whole
    assert (x0, x1) == (78, 302)
    touching = clear_region(page_with(pymupdf.Rect(90, 90, 280, 190)), figure, [above])
    assert touching is not None and touching[1] == 96  # the drawing reaches into the line
    alone = clear_region(
        page_with(pymupdf.Rect(90, 120, 280, 190)), element((80, 98, 300, 200)), []
    )
    assert alone is None

    # A caption above: the axis name close under it is in the caption's words too, and stays.
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((90, 100), "Graph 2: Velocity (m/s) of the cart against time", fontsize=9)
    page.insert_text((90, 112), "Velocity (m/s)", fontsize=9)
    page.draw_rect(pymupdf.Rect(90, 125, 280, 190), color=(0, 0, 0), fill=(0, 0, 0))
    graph = element((80, 96, 300, 200)).model_copy(
        update={"caption": "Graph 2: Velocity (m/s) of the cart against time"}
    )
    region = clear_region(doc.tobytes(), graph, [])
    assert region is not None and 100 < region[1] < 104


def test_a_page_is_read_without_its_pictures_files_and_with_the_same_text():
    """The words on both sides of an icon in a line stay two blocks, as with the picture read. The
    table detector's own reads carry no picture either, and find its box in place afterwards."""
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pixmap.clear_with(90)
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 100), "Press")
        page.insert_image((104, 90, 114, 102), pixmap=pixmap)
        page.insert_text((118, 100), "to start the cart.")
        data = doc.tobytes()

    def words(blocks):
        return [[line["bbox"] for line in b["lines"]] for b in blocks if "lines" in b]

    with pymupdf.open(stream=data) as doc:
        page = doc[0]
        whole = page.get_text("dict")["blocks"]
        no_pictures = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
        assert words(page.get_text("dict", flags=no_pictures)["blocks"]) != words(whole)
        with glyph_boxes.text_without_pictures(page):
            kept = page.get_textpage(flags=pymupdf.TEXTFLAGS_DICT)
            seen = page.get_text("dict", textpage=kept)["blocks"]
        assert page.get_text("dict", textpage=kept)["blocks"] == whole
    for read in (access.page_blocks(data, 0), seen):
        assert words(read) == words(whole) and not any("image" in block for block in read)


def test_a_crop_is_the_same_whether_or_not_the_text_read_packs_the_pictures():
    """MuPDF draws a part of a picture from the whole one when a read has left it decoded, and else
    from that part alone, a little beside it."""
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 900, 900), False)
    pixmap.clear_with(255)
    for n in range(0, 900, 7):
        pixmap.set_rect(pymupdf.IRect(n, 0, n + 3, 900), (20, 90, 160))
    with pymupdf.open() as doc:
        doc.new_page().insert_image((100, 100, 400, 400), pixmap=pixmap)
        data = doc.tobytes()
    box = (163, 171, 290, 333)

    def cropped(read):
        release()
        glyph_boxes.empty_store()
        with access._cached_page(data, 0) as page:
            read(page)
        return crop(data, element(box))

    whole = cropped(lambda page: page.get_text("dict"))
    assert cropped(lambda page: None) != whole
    assert cropped(lambda page: glyph_boxes.read_text(page, "dict")) == whole
