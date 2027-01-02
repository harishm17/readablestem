"""pdf_pages.crop: region rendering, size limits, rotation, the document cache, threads, and
the child-process probe that keeps a crashing PDF from taking the process down."""

from __future__ import annotations

import time
from collections import OrderedDict

import pymupdf
import pytest

from readablestem.core.types import Element, Kind
from readablestem.pipeline import glyph_boxes, page_type
from readablestem.pipeline.pdf_pages import (
    PdfRefused,
    access,
    clear_region,
    crop,
    page_facts,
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


def test_crop_reports_unreadable_and_encrypted_pdfs_like_the_conversion():
    with pytest.raises(PdfRefused) as exc:
        crop(b"not a pdf", element((0, 0, 10, 10)))
    assert exc.value.code == "unreadable"
    doc = pymupdf.open()
    doc.new_page()
    locked = doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u", owner_pw="o")
    with pytest.raises(PdfRefused) as exc:
        crop(locked, element((0, 0, 10, 10)))
    assert exc.value.code == "encrypted"


# ---------------------------------------------------------------- crash isolation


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
    with pytest.raises(PdfRefused) as exc:
        page_facts.read(data)
    assert exc.value.code == "unreadable"
    with pytest.raises(PdfRefused) as exc:
        crop(data, element((100, 100, 200, 150)))
    assert exc.value.code == "unreadable"
    # A SIGKILL this process did not send is the kernel's memory killer: the PDF asks for too
    # much, as for a page that runs out of the child's own memory.
    monkeypatch.setattr(
        access, "_PROBE_SCRIPT", "import os, signal; os.kill(os.getpid(), signal.SIGKILL)"
    )
    with pytest.raises(PdfRefused) as exc:
        page_facts.read(data)
    assert exc.value.code == "too_complex"


def test_a_pdf_that_hangs_the_renderer_is_too_complex_not_a_hang(monkeypatch, unprobed):
    monkeypatch.setattr(access, "_PROBE_SCRIPT", "import time; time.sleep(60)")
    monkeypatch.setattr(access, "PROBE_TIMEOUT_S", 0.5)
    started = time.monotonic()
    with pytest.raises(PdfRefused) as exc:
        page_facts.read(block_pdf())
    assert exc.value.code == "too_complex" and time.monotonic() - started < 10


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


def test_the_edge_of_a_tall_picture_is_looked_at_in_one_copy(monkeypatch):
    """PyMuPDF copies the whole strip each time its pixels are asked for: once, not for each row."""
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.draw_rect(pymupdf.Rect(200, 60, 500, 700), color=(0, 0, 0), fill=(0, 0, 0))
    words = "The mast is one picture."
    page.insert_text((72, 400), words, fontsize=11)
    beside = Element(
        id="p1-e1", kind=Kind.PARAGRAPH, page=0, bbox=(70, 385, 195, 405), order=1, text=words
    )
    copies = []
    samples = pymupdf.Pixmap.samples
    monkeypatch.setattr(
        pymupdf.Pixmap, "samples", property(lambda p: copies.append(p.height) or samples.fget(p))
    )
    region = clear_region(doc.tobytes(), element((188, 58, 502, 702)), [beside])
    assert region is not None and 190 < region[0] < 200  # clear of the words
    assert 1 <= len(copies) <= 4 < max(copies)


def test_a_page_is_read_without_its_pictures_files_and_with_the_same_text():
    """The words on both sides of an icon in a line stay two blocks, as with the picture read."""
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
    read = access.page_blocks(data, 0)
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
    assert cropped(lambda page: glyph_boxes.read_text(page, "dict")) == whole


def test_a_page_with_no_words_in_one_reading_still_gives_them_in_the_other():
    """A page found to hold no text is not read again, in any document opened from the same bytes.
    ActualText can say that the letters drawn stand for nothing: that page holds text."""
    with pymupdf.open() as doc:
        for content in (b"0 0 m 90 90 l S", b"/Span <</ActualText ()>> BDC %s EMC"):
            page = doc.new_page()
            page.insert_text((72, 100), "Label")
            drawn = page.read_contents()
            doc.update_stream(page.get_contents()[0], content.replace(b"%s", drawn))
        data = doc.tobytes()

    def words(page, flags):
        blocks = glyph_boxes.dict_blocks(page, flags=flags)
        return [s["text"] for b in blocks for line in b["lines"] for s in line["spans"]]

    for _ in range(2):
        with pymupdf.open(stream=data) as doc:
            assert [page_type.turn_page(page) for page in doc] == [0, 0]  # looks for text
            assert [words(page, 0) for page in doc] == [[], []]
            plain = [words(page, pymupdf.TEXT_IGNORE_ACTUALTEXT) for page in doc]
            assert plain == [[], ["Label"]]
            assert [glyph_boxes.textless(page) for page in doc] == [True, False]
