"""assemble.render_html and sanitize_mathml: structure, escaping, flags, MathML allowlist."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree

import pymupdf
import pytest
from latex2mathml.converter import convert

from readablestem.core.types import (
    Element,
    EquationFix,
    FigureFix,
    Fix,
    HeadingFix,
    Kind,
    Status,
)
from readablestem.pipeline.assemble import (
    ABOUT_TITLE,
    ABOUT_WORDING,
    CONTACT,
    EQUATION_NOT_CONVERTED_ALT,
    render_html,
    sanitize_mathml,
)
from readablestem.pipeline.html_checks import static_checks

FIXTURE = Path(__file__).parent / "fixtures" / "assemble" / "sample_document.json"
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"}


def png(width: int = 24, height: int = 12) -> bytes:
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), False)
    pixmap.set_rect(pixmap.irect, (40, 40, 40))
    return pixmap.tobytes("png")


def load_sample() -> tuple[str, str, list[Element], list[Fix], dict[str, bytes]]:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    elements = [Element.model_validate(e) for e in data["elements"]]
    fixes = [Fix.model_validate(f) for f in data["fixes"]]
    crops = {e.id: png() for e in elements if e.kind in (Kind.EQUATION, Kind.FIGURE)}
    return data["title"], data["lang"], elements, fixes, crops


def render(
    elements, fixes, crops=None, *, title="T", lang="en", source_note=None, notice=None
) -> str:
    return render_html(
        title=title,
        lang=lang,
        elements=elements,
        fixes=fixes,
        crops=crops or {},
        source_note=source_note,
        notice=notice,
    )


@pytest.fixture
def sample_html() -> str:
    title, lang, elements, fixes, crops = load_sample()
    return render(elements, fixes, crops, title=title, lang=lang, source_note="Test note.")


def block(html: str, element_id: str) -> str:
    """The outer element carrying `id`, up to the end of its line (one item per line)."""
    match = re.search(rf'<[^>]+ id="{re.escape(element_id)}"[^\n]*', html)
    assert match, f"no element with id {element_id}"
    return match.group(0)


class TagBalance(HTMLParser):
    """Every non-void start tag is closed, in order (our output never relies on implied ends)."""

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.errors: list[str] = []
        self.attrs: list[tuple[str, str, str | None]] = []

    def handle_starttag(self, tag, attrs):
        self.attrs.extend((tag, k, v) for k, v in attrs)
        if tag not in VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> (open: {self.stack[-3:]})")
        else:
            self.stack.pop()


def parse(html: str) -> TagBalance:
    parser = TagBalance()
    parser.feed(html)
    parser.close()
    return parser


# --------------------------------------------------------------------------- document


def test_content_follows_reading_order_not_list_order():
    _, _, elements, fixes, crops = load_sample()
    html = render(list(reversed(elements)), fixes, crops)
    ids = [e.id for e in sorted(elements, key=lambda e: e.order)]
    positions = [html.find(f'id="{i}"') for i in ids if f'id="{i}"' in html]
    assert positions == sorted(positions)
    assert len(positions) >= 10


def test_inline_markers_become_inline_maths(sample_html):
    assert "⟦" not in sample_html and "⟧" not in sample_html
    paragraph = block(sample_html, "p1-e1")
    assert paragraph.startswith('<p id="p1-e1">Average speed is distance over time, <math')
    assert '<math display="inline" id="p1-e2"><mrow><mi>v</mi><mo>=</mo><mfrac>' in paragraph
    assert "</math>, where " in paragraph
    assert sample_html.count('id="p1-e2"') == 1  # not rendered again at its own position


def test_block_equation_is_display_block_mathml(sample_html):
    equation = block(sample_html, "p1-e4")
    assert equation.startswith('<div class="equation" id="p1-e4"><math display="block">')
    assert '<mover><mrow><mi>v</mi></mrow><mo stretchy="true">' in equation  # \bar{v}
    assert "<img" not in equation


@pytest.mark.parametrize(
    ("element_id", "status", "alt", "label"),
    [
        ("p1-e5", "failed", EQUATION_NOT_CONVERTED_ALT, "Not converted."),
    ],
)
def test_not_converted_items_keep_the_original_with_a_visible_note(
    sample_html, element_id, status, alt, label
):
    item = block(sample_html, element_id)
    assert item.startswith(f'<div class="flagged" id="{element_id}" data-status="{status}"')
    assert 'src="data:image/png;base64,' in item
    assert f'alt="{alt}"' in item
    assert 'role="note"' in item
    # Text, not colour alone, for the eye. The picture's alt text says it to a screen reader,
    # so the label is not read a second time.
    assert f'<span class="flag-label" aria-hidden="true">{label}</span>' in item
    assert "<math" not in item  # a rejected proposal is never shown


def test_figure_with_alt_text_and_caption(sample_html):
    figure = block(sample_html, "p1-e6")
    assert figure.startswith('<figure id="p1-e6"><img src="data:image/png;base64,')
    assert 'alt="Line graph of position against time: a straight line rising' in figure
    assert "<figcaption>Figure 2.5 Position against time" in figure
    assert 'width="437" height="267"' in figure  # printed size: 328 x 200 pt in CSS px


def test_headings_follow_fixes_and_rejected_ones_become_paragraphs(sample_html):
    assert re.search(r'<h1 id="p1-e0"[^>]*>2.2 Speed and Velocity</h1>', sample_html)
    assert '<h2 id="p2-e0">Instantaneous velocity</h2>' in sample_html  # needs_review: kept
    # A rejected bold heading is bold text, as in the PDF ("Make them bold text").
    assert '<p id="p2-e3"><strong>NOTE TO STUDENTS</strong></p>' in sample_html


def test_a_paragraph_with_a_role_is_written_as_a_sidebar_or_a_quotation():
    def para(i: int, text: str, role=None) -> Element:
        return Element(
            id=f"p1-e{i}", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 10, 10), order=i, text=text,
            role=role,
        )  # fmt: skip

    elements = [
        para(0, "Body one."),
        para(1, "Side one.", "aside"),
        para(2, "Side two.", "aside"),
        para(3, "Said by someone else.", "quote"),
        para(4, "Body two."),
    ]
    html = render(elements, [], {})
    # Neighbours of one role are one sidebar; the sidebar has a name a screen reader says, and
    # a page with two sidebars names each one differently.
    assert re.search(r'<aside aria-label="[^"]+"><p id="p1-e1">Side one.</p><p id="p1-e2">', html)
    more = [*elements, para(5, "Another.", "aside")]
    names = re.findall(r'<aside aria-label="([^"]+)"', render(more, [], {}))
    assert len(names) == 2 and len(set(names)) == 2
    assert len(re.findall(r'<aside aria-label="([^"]+)"', html)) == 1
    assert '<blockquote><p id="p1-e3">Said by someone else.</p></blockquote>' in html
    assert '<p id="p1-e0">Body one.</p>' in html and '<p id="p1-e4">Body two.</p>' in html
    # An element with no role is stored without the field.
    assert "role" not in elements[0].model_dump(mode="json")
    assert Element.model_validate(elements[1].model_dump(mode="json")).role == "aside"


def heading(eid: str, order: int, level: int, status=Status.ACCEPTED) -> tuple[Element, Fix]:
    element = Element(
        id=eid, kind=Kind.HEADING, page=0, bbox=(0, 0, 10, 10), order=order, text=f"H {eid}"
    )
    fix = Fix(
        element_id=eid,
        kind=Kind.HEADING,
        status=status,
        heading=HeadingFix(level=level, text=f"H {eid}"),
    )
    return element, fix


def outline(html: str) -> list[str]:
    return [tag for tag, _ in re.findall(r'<(h\d|p) id="([a-z])"', html)]


# --------------------------------------------------------------------------- escaping


def test_hostile_text_is_escaped_everywhere():
    elements = [
        Element(
            id="p1-e0",
            kind=Kind.HEADING,
            page=0,
            bbox=(0, 0, 9, 9),
            order=0,
            text="</h1><script>alert(1)</script>",
        ),
        Element(
            id="p1-e1",
            kind=Kind.PARAGRAPH,
            page=0,
            bbox=(0, 0, 9, 9),
            order=1,
            text="<script>alert('p')</script><img src=x onerror=alert(2)> & \x00\x07",
        ),
        Element(
            id="p1-e2",
            kind=Kind.FIGURE,
            page=0,
            bbox=(0, 0, 9, 9),
            order=2,
            caption="<b onclick=alert(3)>Figure</b>",
        ),
    ]
    fixes = [
        Fix(
            element_id="p1-e0",
            kind=Kind.HEADING,
            status=Status.ACCEPTED,
            heading=HeadingFix(level=1, text="<script>alert('h')</script>"),
        ),
        Fix(
            element_id="p1-e2",
            kind=Kind.FIGURE,
            status=Status.ACCEPTED,
            figure=FigureFix(figure_type="photo", alt='"><img src=x onerror=alert(4)>'),
        ),
    ]
    html = render(
        elements,
        fixes,
        {"p1-e2": png()},
        title="</title><script>alert(5)</script>",
        lang='en" onload="alert(6)',
        source_note="<a href='javascript:alert(7)'>source</a>",
    )
    parsed = parse(html)
    assert parsed.errors == []
    assert "<script" not in html.lower()
    assert not [a for a in parsed.attrs if a[1].startswith("on")]
    assert {tag for tag, _, _ in parsed.attrs} <= {
        "html", "meta", "img", "h1", "p", "figure", "footer", "h2", "span", "div", "a",
        "section",  # the notice that opens an unreviewed page (SW7)
    }  # fmt: skip
    assert "&lt;script&gt;alert(&#x27;p&#x27;)&lt;/script&gt;" in html
    assert 'alt="&quot;&gt;&lt;img src=x onerror=alert(4)&gt;"' in html
    assert "\x00" not in html and "\x07" not in html
    assert '<html lang="en">' in html
    assert [c for c in static_checks(html) if not c.passed] == []


# --------------------------------------------------------------------------- MathML


def shape(mathml: str) -> list[tuple[str, str]]:
    """(local tag, stripped text) for every element: what the maths says."""
    root = ElementTree.fromstring(mathml)
    return [(el.tag.split("}")[-1], (el.text or "").strip()) for el in root.iter()]


@pytest.mark.parametrize(
    "latex",
    [
        r"v = \frac{d}{t}",
        r"{}^{14}_{6}\mathrm{C}",
    ],
)
def test_sanitizer_keeps_converter_output_intact(latex):
    original = convert(latex, display="block")
    cleaned = sanitize_mathml(original, display="block")
    assert cleaned is not None
    assert shape(cleaned) == shape(original)


@pytest.mark.parametrize(
    ("mathml", "expected"),
    [
        ('<math><mi href="javascript:alert(1)">x</mi></math>', "<mi>x</mi>"),
        ("<math><mi>x</mi><!-- a comment --><?pi data?></math>", "<mi>x</mi>"),
    ],
)
def test_sanitizer_strips_what_is_not_allowed(mathml, expected):
    cleaned = sanitize_mathml(mathml, display="inline")
    assert cleaned == f'<math display="inline">{expected}</math>'


@pytest.mark.parametrize(
    "mathml",
    [
        "<math><mi>x</mi><script>alert(1)</script></math>",
        "<svg><mi>x</mi></svg>",
        "",
    ],
)
def test_sanitizer_rejects_unusable_mathml(mathml):
    assert sanitize_mathml(mathml, display="block") is None


def equation(eid: str, order: int, *, parent: str | None = None, text=None) -> Element:
    return Element(
        id=eid,
        kind=Kind.EQUATION,
        page=0,
        bbox=(0, 0, 30, 12),
        order=order,
        display="inline" if parent else "block",
        parent_id=parent,
        text=text,
    )


def accepted(eid: str, mathml: str) -> Fix:
    return Fix(
        element_id=eid,
        kind=Kind.EQUATION,
        status=Status.ACCEPTED,
        confidence=0.99,
        equation=EquationFix(latex="x", mathml=mathml, speech="x"),
    )


def test_unsafe_mathml_in_an_accepted_fix_falls_back_to_the_original():
    html = render(
        [equation("e1", 0)],
        [accepted("e1", "<math><mi>x</mi><script>alert(1)</script></math>")],
        {"e1": png()},
    )
    item = block(html, "e1")
    assert 'data-status="accepted" data-reason="mathml_rejected"' in item
    assert f'alt="{EQUATION_NOT_CONVERTED_ALT}"' in item
    assert "<script" not in html and "<math" not in html
    # The note counts what the page shows: the refused one is a picture, not MathML.
    mixed = render(
        [equation("e1", 0), equation("e2", 1)],
        [accepted("e1", "<math><mi>x</mi><script>alert(1)</script></math>"),
         accepted("e2", "<math><mi>y</mi></math>")],
        {"e1": png(), "e2": png()},
    )  # fmt: skip
    assert "1 of its 2 equations is written so that screen readers" in about(mixed)
    assert block(mixed, "e2").count("<math") == 1


# --------------------------------------------------------------------------- about


def about(html: str) -> str:
    start = html.index('<section id="about-conversion"')
    return html[start : html.index("</section>", start)]


def test_the_student_note_ends_main_and_speaks_to_students(sample_html):
    """The note is for the people who read the file (MF7 of the UX review): what it is,
    how much of it a person reviewed and what is a picture (SW7: with their counts, so it
    never says more than was done), who to tell. No review screen's words."""
    note = about(sample_html)
    assert sample_html.index('<section id="about-conversion"') < sample_html.index("</main>")
    assert sample_html.count("About this version</p>") == 1
    # Its title labels the region; it is not a heading in the outline (T3-13).
    assert f'<p id="about-conversion-title" class="about-title">{ABOUT_TITLE}</p>' in note
    assert 'aria-labelledby="about-conversion-title"' in note and "<h" not in note
    assert ABOUT_WORDING in note and CONTACT in note
    assert "2 of its 5 equations are written so that screen readers can read them aloud" in note
    # Decisions are still open: the 2 a person made are counted, the 4 still open are not.
    assert "Your instructor reviewed 2 of 6 items the tool flagged." in note
    assert "4 items could not be converted and are shown as pictures of the original" in note
    assert "<p>Test note.</p>" in note
    for word in ("needs review", "rejected", "accepted", "reviewer", "checked"):
        assert word not in note.lower(), word


# --------------------------------------------------------------------------- audiences


def _four_cases():
    """A document with a page read from an image, an equation kept as a picture, a table kept
    as a picture and a figure with no description."""
    from readablestem.core.types import IMAGE_PAGE_ORIGINAL_REASON, TableCell, TableGrid

    def element(eid, kind, page, order, **more):
        return Element(id=eid, kind=kind, page=page, bbox=(72, 100, 300, 160), order=order, **more)

    grid = TableGrid(
        rows=1, cols=1, cells=[TableCell(row=0, col=0, text="x")], header_rows=0, source="local"
    )
    elements = [
        element("p1-e0", Kind.HEADING, 0, 0, text="Motion", level=1),
        element("p1-e1", Kind.EQUATION, 0, 1, text="v = d / t", equation_label="(2.4)"),
        element("p1-e4", Kind.EQUATION, 0, 6, text="v2 = 2ad", reasons=["fraction bar"]),
        element("p1-e2", Kind.FIGURE, 0, 2, caption="Figure 1 A cart."),
        element("p1-e3", Kind.TABLE, 0, 3, table=grid),
        element("p2-e0", Kind.FIGURE, 1, 4, reasons=[IMAGE_PAGE_ORIGINAL_REASON]),
        element("p2-e1", Kind.PARAGRAPH, 1, 5, text="Read from a scan."),
    ]
    fixes = [
        Fix(element_id="p1-e1", kind=Kind.EQUATION, status=Status.FAILED, reason="model_refused"),
        Fix(element_id="p1-e4", kind=Kind.EQUATION, status=Status.FAILED, reason="model_refused"),
        Fix(element_id="p1-e2", kind=Kind.FIGURE, status=Status.ABSTAINED, reason="low_confidence"),
        Fix(element_id="p1-e3", kind=Kind.TABLE, status=Status.FAILED, reason="table_not_rebuilt"),
    ]
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 20), False)
    pixmap.set_rect(pixmap.irect, (20, 20, 20))
    crops = {e.id: pixmap.tobytes("png") for e in elements if e.kind is not Kind.PARAGRAPH}
    return elements, fixes, crops


def test_no_sentence_written_to_the_checker_is_in_the_student_file_or_a_file_made_from_it():
    """A notice written to the person who checks ("Check it against the original.") is only in
    a draft's page (`audience="checker"`): not in the student file, and so not in the Word file,
    the EPUB, the Canvas zip, the cartridge or the Listen transcript made from it."""
    import io
    import zipfile

    from readablestem.pipeline import (
        assemble,
        checked_words,
        export_cartridge,
        export_docx,
        export_epub,
    )
    from readablestem.pipeline import export_canvas as canvas
    from readablestem.web import listen

    elements, fixes, crops = _four_cases()
    checker_words = [
        w.checker for w in vars(assemble).values() if isinstance(w, assemble.Words) and w.checker
    ] + [checked_words.CHECK_BEFORE_USE]
    checker_words = [words.replace("{page}", "2") for words in checker_words]
    made = {
        audience: render_html(
            title="Motion", lang="en", elements=elements, fixes=fixes, crops=crops,
            audience=audience,
        )
        for audience in (assemble.STUDENT, assemble.CHECKER)
    }  # fmt: skip
    student = made[assemble.STUDENT]
    # The draft's page has every one of them, so the check below can fail.
    assert all(words in made[assemble.CHECKER] for words in checker_words), checker_words

    def zipped(data: bytes) -> str:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "\n".join(
                archive.read(n).decode("utf-8", "replace")
                for n in archive.namelist()
                if not n.lower().endswith((".png", ".jpg", ".jpeg"))
            )

    exported = canvas.export_canvas(student, title="Motion", folder="doc-1")
    files = {
        "student file": student,
        "Canvas zip": zipped(canvas.build_zip(exported)),
        "cartridge": zipped(export_cartridge.build_cartridge(exported)),
        "EPUB": zipped(export_epub.build_epub(export_epub.export_epub(student))),
        "Listen transcript": "\n".join(i.text + i.say for i in listen.build_transcript(student)),
    }
    if export_docx.available():
        files["Word file"] = zipped(export_docx.export_docx(student).data)
    for name, text in files.items():
        for words in checker_words:
            assert words not in text, f"{name} says {words!r}"


def test_code_is_written_in_the_one_form_of_its_kind():
    steps = "\n".join([" 1: Input n", " 2:   for i in 1..n", " 3:   add i", " 4: return"])
    code = "def f(x):\n    return x"
    html = render_html(
        title="Code",
        lang="en",
        elements=[
            Element(id="a", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=0, text=steps,
                    preformatted=True, code_kind="algorithm"),
            Element(id="b", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=1, text=code,
                    preformatted=True, code_kind="program"),
            Element(id="c", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=2, text=code,
                    preformatted=True),
        ],
        fixes=[],
        crops={},
    )  # fmt: skip
    algorithm = html[html.index('class="algorithm"') : html.index("</ol></div>")]
    assert "<pre" not in algorithm
    assert algorithm.count("<ol ") == 2  # the loop's steps are a list inside the step before
    assert algorithm.count('<ol role="list">') == 2  # `list-style: none` must keep the list
    assert "<li>1: Input n<ol" in algorithm
    # program code, with or without a kind, keeps its lines and spaces in a `pre`
    assert html.count("<pre") == 2
    assert "<code>def f(x):\n    return x</code>" in html


def test_an_algorithm_the_reader_wrote_keeps_every_word_and_its_nesting():
    """Left-aligned numbers of mixed width, an `a.` sub-step, and unnumbered lines, one of them
    back at column 0 after indented ones: no line loses a character and each keeps its level."""
    lines = ["1: x := 0", "2: for i in A", "   a. do it", "   3: add i"]
    lines += [f"{n}: pass {n}" for n in range(4, 11)]
    lines += ["   skip it", "return x", "end"]
    element = Element(id="a", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 1, 1), order=0,
                      text="\n".join(lines), preformatted=True, code_kind="algorithm")  # fmt: skip
    html = render_html(title="A", lang="en", elements=[element], fixes=[], crops={})
    depth, levels = 0, {}
    for tag in re.findall(r"<ol[^>]*>|</ol>|<li>[^<]*", html[html.index('class="algorithm"') :]):
        if tag.startswith("<ol"):
            depth += 1
        elif tag == "</ol>":
            depth -= 1
        else:
            levels[tag[4:]] = depth
        if depth == 0:
            break
    assert list(levels) == [line.strip() for line in lines]  # no word cut, in order
    assert [levels[line.strip()] for line in lines] == [1, 1, 2, 2, *[1] * 7, 2, 1, 1]
