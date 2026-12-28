"""Page types (`pipeline.page_type`): hidden text, handwriting, scans, the upload refusal.

The fixtures are synthetic (tests/fixtures/handwriting/make_fixtures.py): seeded ink in
the shapes note apps export, made-up text in the layers iPad notes apps and OCR programs
write, and the design review's failing cases rebuilt. No real handwriting or scan.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import PageType
from readablestem.pipeline import page_type

HANDWRITING = Path(__file__).parent / "fixtures" / "handwriting"


def classify(path: Path, **kwargs) -> list[page_type.PageTypeResult]:
    with pymupdf.open(path) as doc:
        return [
            page_type.classify(
                page,
                page.get_text("rawdict", flags=page_type.TEXT_FLAGS)["blocks"],
                page.get_cdrawings(),
                **kwargs,
            )
            for page in doc
        ]


def refusal(path: Path) -> str | None:
    with pymupdf.open(path) as doc:
        return page_type.probe_pages(doc)[0]


@pytest.mark.parametrize(
    ("name", "kinds", "kept", "refused"),
    [
        ("ios_notes.pdf", ["handwritten_ocr"], ["handwritten_page"], "handwritten"),
        ("ink_no_layer.pdf", ["handwritten"], ["handwritten_page"], "handwritten_no_text"),
        ("scan_ocr.pdf", ["scan_ocr"], ["scanned_page"], "scanned_ocr"),
        ("scan_text_under_image.pdf", ["scan_ocr"], ["scanned_page"], "scanned_ocr"),
        # Hidden-ratio rule: a visible stamp or a typed header does not make a page typed.
        ("scan_stamp_ocr.pdf", ["scan_ocr"], ["scanned_page"], "scanned_ocr"),
        ("ink_header_layer.pdf", ["handwritten_ocr"], ["handwritten_page"], "handwritten"),
        ("typed_with_ink.pdf", ["mixed_ink"], [None], None),
        ("typed_hidden.pdf", ["mixed_hidden_text"], [None], None),
        # See-through things over typed text never hide it (opacity checks).
        ("overlays.pdf", ["born_digital", "born_digital"], [None, None], None),
        # A short title over a big photo is a typed page with a figure, not a scan.
        ("photo_slides.pdf", ["vector_no_text"] * 3, [None] * 3, None),
        ("drawn_page.pdf", ["born_digital", "vector_no_text"], [None, None], None),
        (
            "mixed_course.pdf",
            ["born_digital", "handwritten_ocr", "handwritten", "scan_ocr"],
            [None, "handwritten_page", "handwritten_page", "scanned_page"],
            None,
        ),
        # The routing review's cases (2026-10-09). Boxes drawn with annotation tools hide
        # the line under them; a yellow highlight hides nothing.
        ("annot_redactions.pdf", ["mixed_hidden_text"] * 4 + ["born_digital"], [None] * 5, None),
        ("painted_over.pdf", ["mixed_hidden_text"] * 3, [None] * 3, None),
        # A CropBox that trims a scan's margins leaves a picture of the whole page. With a
        # short typed header and nothing hidden it is kept as an image (its header read,
        # not called a scan) and never refused; so is a title slide on a photo. (A header
        # that does not cover the picture makes it a page the image pass reads, as a scan:
        # `page_type.reads_image`.)
        ("cropped_scan.pdf", ["scan_no_text"], ["unread_page"], None),
        ("title_slide.pdf", ["scan_no_text"], ["unread_page"], None),
        # Square waves are drawings, not paper rules.
        ("timing_diagram.pdf", ["vector_no_text"], [None], None),
        # A row of five machine-drawn curves under a typed title is not handwriting.
        ("diagram_slides.pdf", ["vector_no_text"] * 2, [None] * 2, None),
        # A hidden OCR layer over machine-drawn vector content: drawings, not handwriting.
        ("vector_with_layer.pdf", ["vector_no_text"], [None], None),
        ("ink_titled.pdf", ["vector_no_text", "born_digital"], [None, None], None),
        ("big_drawings.pdf", ["born_digital", "born_digital", "vector_no_text"], [None] * 3, None),
        ("template_pages.pdf", ["vector_no_text"] * 2 + ["born_digital"], [None] * 3, None),
        # The final verifier's cases (2026-10-12). A few strokes under a typed title with a
        # hidden recognition layer over them: handwriting, kept and refused.
        ("note_titled_layer.pdf", ["handwritten_ocr"], ["handwritten_page"], "handwritten"),
        # Letters written as single curves (too simple for the stroke test) under a hidden
        # layer: drawings, whose picture the page reader reads; not refused as a scan.
        ("ios_single_curves.pdf", ["vector_no_text"] * 2, [None] * 2, None),
        # Pages of handwriting each under a short typed title: refused at upload too.
        (
            "ink_titled_pages.pdf",
            ["handwritten"] * 2,
            ["handwritten_page"] * 2,
            "handwritten_no_text",
        ),
    ],
)
def test_each_fixture_gets_its_page_type_and_what_happens_to_it(name, kinds, kept, refused):
    results = classify(HANDWRITING / name)
    assert [r.kind for r in results] == kinds
    assert [page_type.kept_reason(r) for r in results] == kept
    assert refusal(HANDWRITING / name) == refused


def test_the_upload_check_reads_only_the_doubtful_pages_glyph_by_glyph(monkeypatch):
    """A page that is surely typed is told from its spans (a dense file of 500 pages took longer
    than an upload may); any other is read glyph by glyph, and the answer is the same as when
    every page is."""
    doc = pymupdf.open()
    for name in ("mixed_course", "scan_ocr", "typed_hidden", "painted_over", "title_slide"):
        with pymupdf.open(HANDWRITING / f"{name}.pdf") as part:
            doc.insert_pdf(part)
    first = doc.page_count
    line = "A typed line of a course page, long enough to count."
    with pymupdf.open(HANDWRITING / "scan_ocr.pdf") as scan:
        photo = scan[0].get_pixmap()
    kinds = ("typed", "blank", "invisible", "short", "over a picture", "under a picture", "nowhere")
    for kind in kinds:
        page = doc.new_page()
        if kind == "over a picture":
            page.insert_image(page.rect, pixmap=photo)
        if kind != "blank":
            text = "Week 3" if kind == "short" else line
            page.insert_text((72, 90), text, render_mode=3 if kind == "invisible" else 0)
        if kind in ("under a picture", "nowhere"):
            page.insert_image(page.rect, pixmap=photo)
        if kind == "nowhere":  # its matrix overflows, so MuPDF gives the picture a box of NaN
            drawn = page.get_contents()[-1]
            huge = b"1000000000000000 0 0 1000000000000000 0 0 cm\n" * 3
            doc.update_stream(drawn, doc.xref_stream(drawn).replace(b"q\n", b"q\n" + huge, 1))
            assert any(math.isnan(box[0]) for _, box in page.get_bboxlog())
    read = []
    real = page_type.glyph_boxes.raw_blocks
    monkeypatch.setattr(
        page_type.glyph_boxes,
        "raw_blocks",
        lambda page, **kwargs: read.append(page.number) or real(page, **kwargs),
    )
    answer = page_type.probe_pages(doc, count=True)
    doubtful = set(read)
    assert not doubtful & {0, first} and doubtful >= {1, 2, 3, *range(first + 1, first + 7)}
    monkeypatch.setattr(page_type, "surely_convertible", lambda page: False)
    assert page_type.probe_pages(doc, count=True) == answer
    assert set(read) == set(range(doc.page_count))
    assert answer[0] is None and answer[1].scanned >= 3 and answer[1].handwritten == 2


def test_invisible_text_is_counted_never_visible():
    (ios,) = classify(HANDWRITING / "ios_notes.pdf")
    assert ios.text.visible_chars == 0 and ios.text.invisible_chars > 100
    assert {"invisible_text", "ocr_font", "ink_writing"} <= set(ios.reasons)
    assert ios.trust == "none" and ios.route == "vision_page"
    (hidden,) = classify(HANDWRITING / "typed_hidden.pdf")
    # Render mode 3 and alpha 0 (two phrases), and a line under a black box.
    assert hidden.text.invisible_chars == 80 and hidden.text.covered_chars == 32
    assert hidden.trust == "visible_only"


def _page_with(draw) -> page_type.PageTypeResult:
    doc = pymupdf.open()
    page = doc.new_page()
    draw(page)
    raw = page.get_text("rawdict", flags=page_type.TEXT_FLAGS)["blocks"]
    result = page_type.classify(page, raw, page.get_cdrawings())
    doc.close()
    return result


@pytest.mark.parametrize("on_top", [(150, 104), (72, 100)])  # (the second: on the same spot)
def test_text_under_a_box_with_other_text_on_it_is_covered(on_top: tuple[int, int]):
    """The check removes the covered words and looks for a change; removing them takes the words
    printed on the box above them too, which is no sign that the covered ones showed."""

    def slide(page: pymupdf.Page) -> None:
        page.insert_text((72, 100), "A sentence nobody can see under the box", fontsize=14)
        page.draw_rect((60, 80, 400, 110), color=None, fill=(1, 1, 1))
        page.insert_text(on_top, "On top", fontsize=14)

    assert _page_with(slide).text.covered_chars == len("Asentencenobodycanseeunderthebox")


def test_a_page_of_paper_rules_alone_is_blank():
    from fixtures.handwriting.make_fixtures import ruled

    result = _page_with(ruled)
    assert result.kind == "blank" and result.reasons == ["paper_only"]
    assert page_type.refusal_code([result.to_record(0)]) == "no_content"


def _record(kind: str, visible: int = 0, invisible: int = 0, reasons=()) -> PageType:
    return PageType(
        page=0, kind=kind, visible_chars=visible, invisible_chars=invisible, reasons=list(reasons)
    )


@pytest.mark.parametrize(
    ("pages", "code"),
    [
        ([_record("handwritten_ocr", 0, 300), _record("blank")], "handwritten"),
        ([_record("handwritten")], "handwritten_no_text"),
        ([_record("scan_no_text")], "scanned"),
        ([_record("scan_ocr", 0, 400), _record("scan_no_text")], "scanned_ocr"),
        ([_record("handwritten"), _record("scan_ocr", 0, 400)], "handwritten"),
        ([_record("scan_no_text"), _record("scan_no_text"), _record("handwritten")], "scanned"),
        ([_record("blank")], "no_content"),
        # Anything convertible, or not sure, never refuses.
        ([_record("handwritten"), _record("born_digital", 500)], None),
        ([_record("scan_no_text", 12)], None),  # a photo with a short title: maybe a slide
        # Handwriting under a typed title is handwriting: a few machine-drawn curves under
        # a title are not called handwriting in the first place.
        ([_record("handwritten", 16, reasons=["ink_few"])], "handwritten_no_text"),
        ([_record("handwritten", 16, reasons=["ink_some"])], "handwritten_no_text"),
        ([_record("handwritten", 0, reasons=["ink_few"])], "handwritten_no_text"),
        ([_record("handwritten_ocr", 16, 300, reasons=["ink_some"])], "handwritten"),
        ([_record("vector_no_text", reasons=["ink_not_analysed"])], None),
        ([_record("vector_no_text")], None),
        ([], None),
    ],
)
def test_refusal_codes(pages, code):
    assert page_type.refusal_code(pages) == code


def test_ink_the_clock_guard_stops_is_not_analysed_and_the_page_kept_as_an_image(monkeypatch):
    (page,) = classify(HANDWRITING / "ink_no_layer.pdf", budget=page_type.InkBudget(0))
    assert not page.ink.analysed and "ink_not_analysed" in page.reasons
    assert page.to_record(0).ink_cause == "time"
    assert page.kind == "vector_no_text" and page_type.kept_reason(page) == "unread_page"
    # Not sure what it is, so the upload is not refused: the conversion keeps the page.
    assert refusal(HANDWRITING / "ink_no_layer.pdf") == "handwritten_no_text"
    monkeypatch.setattr(page_type, "PROBE_GUARD_S", 0)
    assert refusal(HANDWRITING / "ink_no_layer.pdf") is None


def test_a_page_with_too_many_path_items_is_not_analysed(monkeypatch):
    monkeypatch.setattr(page_type, "INK_MAX_ITEMS", 100)
    (page,) = classify(HANDWRITING / "ios_notes.pdf")
    assert not page.ink.analysed and page.ink.strokes == 0
    # The hidden layer alone, with no picture of a page, still says handwriting.
    assert page.kind == "handwritten_ocr"


def test_the_stored_record_is_content_free():
    (page,) = classify(HANDWRITING / "typed_hidden.pdf")
    record = page.to_record(0).model_dump(mode="json")
    text = json.dumps(record)
    for word in ("Momentum", "phrase", "Answer", "velocity", "Displacement", "index"):
        assert word.lower() not in text.lower()
    assert record["kind"] == "mixed_hidden_text" and record["covered_chars"] == 32
    assert record["classifier_version"] == page_type.CLASSIFIER_VERSION
