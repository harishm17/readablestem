"""layout.analyze on realistic PDFs printed by Chromium from tests/fixtures/layout/*.html.

The PDFs are committed (regenerate with tests/fixtures/layout/make_fixtures.py). Chromium
renders MathML with a maths font and math-italic code points, draws fraction bars and
radical overbars as thin filled rectangles, balances columns on its own, and prints
running headers/footers from templates, so these pages exercise the same paths real
course PDFs do.
"""

from __future__ import annotations

import importlib.util
import sys
import unicodedata
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import Element, Kind, inline_marker
from readablestem.pipeline.layout import Layout, analyze, crop, heading_levels

FIXTURES = Path(__file__).parent / "fixtures" / "layout"
NAMES = ("lecture_notes", "two_column", "worked_example")


def load(name: str) -> Layout:
    return analyze((FIXTURES / f"{name}.pdf").read_bytes())


def plain(text: str | None) -> str:
    """NFKC (math-italic letters become plain ones) with all whitespace removed."""
    return "".join(unicodedata.normalize("NFKC", text or "").split())


def outline(layout: Layout) -> list[tuple[int, str]]:
    levels = heading_levels(layout.elements)
    return [(levels[e.id], e.text or "") for e in layout.elements if e.kind == Kind.HEADING]


def children(layout: Layout, parent: Element) -> list[Element]:
    return [e for e in layout.elements if e.parent_id == parent.id]


def paragraph_starting(layout: Layout, start: str) -> Element:
    return next(
        e for e in layout.elements if e.kind == Kind.PARAGRAPH and (e.text or "").startswith(start)
    )


def assert_well_formed(layout: Layout) -> None:
    """Ids unique and per page, order global, every inline marker present exactly once."""
    elements = layout.elements
    assert [e.order for e in elements] == list(range(len(elements)))
    assert len({e.id for e in elements}) == len(elements)
    for page in {e.page for e in elements}:
        ids = [e.id for e in elements if e.page == page]
        assert ids == [f"p{page + 1}-e{i}" for i in range(len(ids))]
    for e in elements:
        if e.kind == Kind.EQUATION and e.display == "inline":
            parent = next(p for p in elements if p.id == e.parent_id)
            assert parent.kind == Kind.PARAGRAPH and parent.order < e.order
            assert (parent.text or "").count(inline_marker(e.id)) == 1
        elif e.kind == Kind.EQUATION:
            assert e.display == "block" and e.parent_id is None


# ---------------------------------------------------------------- lecture notes


def test_lecture_notes_outline_title_and_language():
    layout = load("lecture_notes")
    assert_well_formed(layout)
    assert layout.title == "Motion in One Dimension: Lecture Notes"  # <title> via metadata
    assert layout.lang == "en"  # Chromium's tagged PDF writes /Lang from <html lang>
    assert (layout.page_count, layout.pages) == (2, [0, 1])
    assert outline(layout) == [
        (1, "Chapter 2: Motion in One Dimension"),
        (2, "2.1 Position and Displacement"),
        (3, "Units"),
        (2, "2.2 Speed and Velocity"),
        (2, "2.3 Acceleration"),
        (3, "Free fall"),
    ]


def test_lecture_notes_running_header_and_page_footer_are_gone():
    layout = load("lecture_notes")
    for element in layout.elements:
        text = element.text or ""
        assert "PHYS 101" not in text and "Motion notes" not in text
        assert not text.startswith("Page ")


def test_lecture_notes_display_equations_with_fraction_bars_and_a_radical():
    layout = load("lecture_notes")
    blocks = [e for e in layout.elements if e.kind == Kind.EQUATION and e.display == "block"]
    assert [(e.page, plain(e.text)) for e in blocks] == [
        (0, "\u0394x=xf\u2212x0"),
        (0, "v=\u0394x\u0394t"),
        (0, "v=\u221a2Km"),
        (1, "a=\u0394v\u0394t"),
    ]
    reasons = [set(e.reasons) for e in blocks]
    assert "fraction bar" not in reasons[0]
    assert {"fraction bar", "2 lines merged"} <= reasons[1]
    assert {"fraction bar", "radical sign", "2 lines merged"} <= reasons[2]
    assert {"fraction bar", "2 lines merged"} <= reasons[3]
    assert all("math font" in r for r in reasons)


def test_lecture_notes_inline_equations_and_paragraph_markers():
    layout = load("lecture_notes")
    inline = [e for e in layout.elements if e.kind == Kind.EQUATION and e.display == "inline"]
    assert [plain(e.text) for e in inline] == [
        "x0",
        "xf",
        "\u22123m",
        "\u0394t",
        "v=\u0394x/\u0394t",
        "g",
    ]
    position = paragraph_starting(layout, "Position is measured")
    x0, xf = children(layout, position)
    assert position.text == (
        "Position is measured from a chosen origin. When a cart moves from an initial position "
        f"{inline_marker(x0.id)} to a final position {inline_marker(xf.id)}, its displacement "
        "is the change in position:"
    )
    units = paragraph_starting(layout, "Positions and displacements")
    # "3 m" typed as <mn>3</mn><mtext>m</mtext> has no maths font or symbol: it stays text.
    assert "A displacement of 3 m to the left" in (units.text or "")
    acceleration = paragraph_starting(layout, "Acceleration is the rate")
    # "3 m/s2" has no maths font: a unit with a raised 2 is text, written with <sup> (T2-4).
    assert (acceleration.text or "").endswith("average acceleration of 3 m / s2 .")
    assert [
        ((acceleration.text or "")[r.start : r.end], r.kind) for r in acceleration.script_runs
    ] == [("2", "sup")]


def test_lecture_notes_figure_and_reading_order():
    layout = load("lecture_notes")
    kinds = [(e.page, e.kind.value) for e in layout.elements if e.display != "inline"]
    assert kinds == [
        (0, "heading"),
        (0, "paragraph"),
        (0, "heading"),
        (0, "paragraph"),
        (0, "equation"),
        (0, "paragraph"),
        (0, "heading"),
        (0, "paragraph"),
        (0, "heading"),
        (0, "paragraph"),
        (0, "equation"),
        (0, "paragraph"),
        (0, "equation"),
        (0, "figure"),
        (1, "heading"),
        (1, "paragraph"),
        (1, "equation"),
        (1, "paragraph"),
        (1, "heading"),
        (1, "paragraph"),
    ]
    (figure,) = [e for e in layout.elements if e.kind == Kind.FIGURE]
    assert figure.caption == (
        "Figure 2.1 Position against time for a cart moving at constant velocity."
    )
    assert figure.reasons == ["vector drawing (5 paths)"]
    x0, y0, x1, y1 = figure.bbox
    assert (round(x1 - x0), round(y1 - y0)) == (195, 90)  # drawn part of the SVG, in pt


def test_lecture_notes_equation_crop_matches_its_box():
    data = (FIXTURES / "lecture_notes.pdf").read_bytes()
    equation = next(e for e in load("lecture_notes").elements if e.kind == Kind.EQUATION)
    pixmap = pymupdf.Pixmap(crop(data, equation, dpi=200, pad=2.0))
    x0, y0, x1, y1 = equation.bbox
    scale = 200 / 72
    assert abs(pixmap.width - (x1 - x0 + 4) * scale) <= 2
    assert abs(pixmap.height - (y1 - y0 + 4) * scale) <= 2


# ---------------------------------------------------------------- two columns


def test_two_column_reading_order_and_a_paragraph_split_by_the_column_break():
    layout = load("two_column")
    assert_well_formed(layout)
    sequence = [
        "figure" if e.kind == Kind.FIGURE else (e.text or "").split(".")[0]
        for e in layout.elements
        if e.display != "inline"
    ]
    assert sequence == [
        "2",  # the "2.4 Free Fall" heading
        "Introduction",
        "Paragraph A",
        "Paragraph B",
        "Paragraph C",
        "Paragraph D",
        "figure",
        "Paragraph E",
        "Summary",
    ]
    assert outline(layout) == [(1, "2.4 Free Fall")]
    # Chromium put the start of D at the bottom of the left column: it is one paragraph.
    assert paragraph_starting(layout, "Paragraph D").text == (
        "Paragraph D. A simple experiment drops a ball past two light gates and records the "
        "time between them. Repeating the drop several times reduces random error."
    )
    (figure,) = [e for e in layout.elements if e.kind == Kind.FIGURE]
    assert figure.caption == "Figure 2.4 Distance fallen against time for a dropped ball."
    assert figure.bbox[0] > 306  # in the right column
    b = paragraph_starting(layout, "Paragraph B")
    assert [plain(e.text) for e in children(layout, b)] == ["t", "v=gt"]


# ---------------------------------------------------------------- worked example


def test_worked_example_structure():
    layout = load("worked_example")
    assert_well_formed(layout)
    assert layout.title == "Kinematics Review"  # metadata says "Untitled document"
    assert outline(layout) == [
        (1, "Kinematics Review"),
        (3, "Constant Acceleration"),  # raw level; heading_step repairs h1 -> h3
        (4, "Worked example"),
        (2, "Summary"),
    ]
    simplest = paragraph_starting(layout, "With a constant acceleration")
    assert children(layout, simplest) == []  # the italic word "simplest" is not maths
    (derivation,) = [e for e in layout.elements if e.kind == Kind.EQUATION and e.display == "block"]
    assert plain(derivation.text) == "vf=v0+at=0+2\u00d73=6"
    assert "2 lines merged" in derivation.reasons


def test_worked_example_raster_figure_with_caption_above():
    layout = load("worked_example")
    (figure,) = [e for e in layout.elements if e.kind == Kind.FIGURE]
    assert figure.caption == "Figure 3 A cart on a ramp, drawn as a simple block on a slope."
    assert figure.reasons == ["raster image"]
    x0, y0, x1, y1 = figure.bbox
    assert (round(x1 - x0), round(y1 - y0)) == (216, 126)  # the CSS size of the <img>
    assert not any("Figure 3" in (e.text or "") for e in layout.elements)


def test_worked_example_plain_italic_maths_is_inline():
    layout = load("worked_example")
    ramp = paragraph_starting(layout, "The ramp in the figure")
    first, second = children(layout, ramp)
    assert ramp.text == (
        f"The ramp in the figure is smooth, so friction can be ignored. Here "
        f"{inline_marker(first.id)} and {inline_marker(second.id)}, typed as ordinary text "
        "rather than as an equation."
    )
    assert (first.text, second.text) == ("a = 2 m/s2", "t = 3 s")
    assert first.reasons == second.reasons == ["italic variable with operator"]


# ---------------------------------------------------------------- lines broken inside a token

NOTO_SANS = Path("/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf")


@pytest.mark.skipif(not NOTO_SANS.exists(), reason="needs Noto Sans for the non-breaking hyphen")
def test_a_date_an_address_and_a_compound_broken_at_line_ends_join_without_a_space():
    """A break that falls inside one token leaves it whole; a sentence end, a plain
    compound and a broken word join as they always did."""
    lines = [
        "The logger is easy\u2011",  # a non-breaking hyphen, as Word writes one
        "to-use. It started on (2012-08-",
        "17) and keeps files at project/",
        "memspectrum/ for review. Read www.example.",
        "org for more. The old run ended here.",
        "The velocity was well-",
        "known and the veloc-",
        "ity stayed small. See www.example.org/data.",
        "The result is in the table.",
    ]
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    page.insert_font(fontname="noto", fontfile=str(NOTO_SANS))
    for i, line in enumerate(lines):
        page.insert_text((40, 60 + 14 * i), line, fontsize=10, fontname="noto")
    [paragraph] = [e for e in analyze(doc.tobytes()).elements if e.kind == Kind.PARAGRAPH]
    assert paragraph.text == (
        "The logger is easy\u2011to-use. It started on (2012-08-17) and keeps files at "
        "project/memspectrum/ for review. Read www.example.org for more. The old run ended "
        "here. The velocity was well-known and the velocity stayed small. See "
        "www.example.org/data. The result is in the table."
    )


# ---------------------------------------------------------------- ActualText, chosen by page

SELFMADE = Path(__file__).parent / "workflows" / "corpus" / "selfmade"


def test_labels_a_file_replaces_with_actualtext_are_read_as_printed():
    """A tagged PDF can give a figure's labels an ActualText of the whole figure's alt text,
    and MuPDF then reads the label as that text: the printed words are lost."""
    doc = pymupdf.open()
    page = doc.new_page()
    for i, line in enumerate(("Income per person has grown at different rates since 1870.",) * 3):
        page.insert_text((72, 100 + 16 * i), line, fontname="helv", fontsize=11)
    marked = (
        b"/Span <</ActualText (Figure 1)>> BDC BT /helv 9 Tf 1 0 0 1 120 %d Tm (%s) Tj ET EMC\n"
    )
    stream = b"".join(marked % (y, word) for y, word in ((300, b"Switzerland"), (330, b"Nigeria")))
    xref = page.get_contents()[-1]
    doc.update_stream(xref, doc.xref_stream(xref) + stream)
    # ...while a page where ActualText only says that a hyphen at a line end is a soft one (the
    # two readings say the same words) keeps it: the file knows the word is one word.
    page = doc.new_page()
    page.insert_text((72, 80), "Growth.", fontname="helv", fontsize=11)
    xref = page.get_contents()[-1]
    soft = (
        b"BT /helv 11 Tf 1 0 0 1 72 692 Tm (The larger model shows clear signs of over) Tj "
        b"/Span <</ActualText <FEFF00AD>>> BDC (-) Tj EMC "
        b"1 0 0 1 72 676 Tm (fitting on the smaller of the two sets.) Tj ET\n"
    )
    doc.update_stream(xref, doc.xref_stream(xref) + soft)
    layout = analyze(doc.tobytes())
    text = " ".join(e.text or "" for e in layout.elements)
    assert "Switzerland" in text and "Nigeria" in text
    assert "Figure 1" not in text
    assert "overfitting" in text
    # The page read without its ActualText says so, and the page that kept it does not.
    assert [n.page for n in layout.notices if n.code == "actualtext_ignored"] == [0]


@pytest.mark.parametrize("name", ["d1_scripts", "d4_chinese_doc"])
def test_a_page_whose_script_needs_actualtext_keeps_it(name):
    """Chromium writes ActualText for Hindi conjuncts and for CJK; the glyphs alone read as
    U+FFFD and Kangxi radicals, so those pages keep ActualText."""
    text = "".join(e.text or "" for e in analyze((SELFMADE / f"{name}.pdf").read_bytes()).elements)
    assert "\ufffd" not in text
    assert not any("\u2f00" <= c <= "\u2fdf" for c in text)
    assert sum("\u0900" <= c <= "\u097f" or "\u4e00" <= c <= "\u9fff" for c in text) > 20


# ---------------------------------------------------------------- glyph ownership


def _assert_every_glyph_accounted_for(layout: Layout) -> None:
    held: dict[int, list[int]] = {}
    for element in layout.elements:
        for page, first, stop in element.owned_glyphs:
            held.setdefault(page, []).extend(range(first, stop))
    assert layout.glyphs
    for page, ledger in layout.glyphs.items():
        left_out = {g for ids in ledger.lost.values() for g in ids}
        ids = held.get(page, [])
        assert len(ids) == len(set(ids))  # no glyph in two elements
        assert not left_out & set(ids)  # no glyph both held and left out
        assert set(ids) | left_out == set(range(ledger.total))  # every glyph accounted for
        assert ledger.record(page).glyphs == ledger.total


@pytest.mark.parametrize("name", NAMES)
def test_every_glyph_of_the_text_layer_is_held_by_one_element_or_has_a_reason(name):
    _assert_every_glyph_accounted_for(load(name))


@pytest.mark.parametrize("later_rows", [[], [["delta", "4.0", "fourth"]]], ids=["dropped", "kept"])
def test_the_row_of_a_table_that_goes_on_to_the_next_page_keeps_its_glyphs(later_rows):
    """The end of a row a page break split moves to the table of the page before, and the glyphs
    of exactly those words with it: whether the next page's table has nothing else left (and is
    dropped, its repeated header said by nobody) or goes on with more rows."""

    def grid(page: pymupdf.Page, rows: list[list[str]]) -> None:
        xs = [72, 200, 330, 460]
        ys = [72 + 24 * i for i in range(len(rows) + 1)]
        for y in ys:
            page.draw_line((xs[0], y), (xs[-1], y), width=0.8)
        for x in xs:
            page.draw_line((x, ys[0]), (x, ys[-1]), width=0.8)
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                if text:
                    page.insert_text((xs[c] + 4, ys[r] + 16), text, fontsize=10)

    doc = pymupdf.open()
    first = doc.new_page()
    first.insert_text((72, 60), "Table 1 Measured values", fontsize=10)
    head = ["Name", "Value", "Note"]
    grid(
        first,
        [
            head,
            ["alpha", "1.0", "first"],
            ["beta", "2.0", "second"],
            ["gamma", "3.0", "the edges of the known"],
        ],
    )
    grid(doc.new_page(), [head, ["", "", "universe"], *later_rows])
    pdf = doc.tobytes()
    layout = analyze(pdf)
    _assert_every_glyph_accounted_for(layout)

    # The words each element holds on the second page, read from the page itself.
    page = pymupdf.open(stream=pdf, filetype="pdf")[1]
    letters = [
        ch["c"]
        for block in page.get_text("rawdict")["blocks"]
        for line in block["lines"]
        for span in line["spans"]
        for ch in span["chars"]
        if not ch["c"].isspace()
    ]
    holds = {
        e.id: "".join(letters[g] for n, a, z in e.owned_glyphs if n == 1 for g in range(a, z))
        for e in layout.elements
        if e.kind == Kind.TABLE
    }
    earlier, *rest = (e for e in layout.elements if e.kind == Kind.TABLE)
    assert (earlier.text or "").endswith("the known universe")
    assert holds[earlier.id] == "universe"  # held where the words are said
    if later_rows:
        assert holds[rest[0].id] == "NameValueNotedelta4.0fourth"  # and not held a second time
    else:
        assert not rest  # the repeated header is on the page's record, not held
        assert set(layout.glyphs[1].lost) == {"repeated_header"}


# ---------------------------------------------------------------- the files themselves


@pytest.mark.parametrize("name", NAMES)
def test_fixture_files_are_small_and_have_their_sources(name):
    assert (FIXTURES / f"{name}.pdf").stat().st_size < 300_000
    assert (FIXTURES / f"{name}.html").is_file()


def _make_fixtures_module():
    spec = importlib.util.spec_from_file_location("make_fixtures", FIXTURES / "make_fixtures.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up here
    spec.loader.exec_module(module)
    return module


def _fonts(pdf: Path) -> set[str]:
    """The fonts a PDF embeds, without the subset prefix Chromium adds."""
    with pymupdf.open(pdf) as doc:
        return {font[3].split("+")[-1] for page in doc for font in page.get_fonts() if font[3]}


@pytest.mark.browser
def test_regenerated_fixtures_give_the_same_structure(tmp_path):
    """Re-print the HTML with Chromium; fonts may move text, the structure must not.

    Which fonts Chromium prints with depends on what the machine has installed (Latin Modern
    Math from TeX Live comes ahead of Noto Sans Math for MathML, and the generic serif
    differs), and a PDF set in other fonts is a different input, not a changed converter:
    the same source printed on this machine and on the one that made the committed files
    differs in which words count as maths. So the comparison runs where the print used the
    committed fonts, and says so where it did not.
    """
    pytest.importorskip("playwright")
    written = _make_fixtures_module().build(tmp_path)
    assert sorted(p.name for p in written) == sorted(f"{n}.pdf" for n in NAMES)
    printed = set().union(*(_fonts(tmp_path / f"{n}.pdf") for n in NAMES))
    committed = set().union(*(_fonts(FIXTURES / f"{n}.pdf") for n in NAMES))
    if printed != committed:
        pytest.skip(f"this machine prints with other fonts: {sorted(printed ^ committed)}")
    for name in NAMES:
        fresh = analyze((tmp_path / f"{name}.pdf").read_bytes())
        committed = load(name)
        assert outline(fresh) == outline(committed)
        assert [(e.kind, e.display) for e in fresh.elements] == [
            (e.kind, e.display) for e in committed.elements
        ]
        assert [e.caption for e in fresh.elements] == [e.caption for e in committed.elements]
