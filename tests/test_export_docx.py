"""W1: the Word export (pipeline/export_docx.py, `readablestem export docx`).

The file is opened with python-docx and its XML read directly: as many Office Math equations as
`<math>` in the HTML, headings in Word's heading styles, alt text on every picture (and never
the picture's address), header rows on tables, lists, links, the language and the title. The
documents are the committed demo result, the golden documents and the LaTeX conversions, as in
test_export_canvas.py. They need pandoc: the tests skip, saying so, when it is not installed
(CI installs it).
"""

from __future__ import annotations

import base64
import io
import os
import re
import shutil
import socket
import stat
import subprocess
import threading
import zipfile
from html import unescape
from pathlib import Path
from xml.etree import ElementTree as ET

import docx
import pytest

import readablestem.cli.main as cli
from readablestem.pipeline import export_docx as ed
from readablestem.pipeline import export_epub as ee
from readablestem.pipeline.assemble import ABOUT_TITLE, CONTACT
from readablestem.pipeline.export_canvas import _parse, export_canvas
from readablestem.pipeline.validate import safe_latex_to_mathml
from readablestem.web import listen
from test_export_canvas import DATA_URI, source_html

pytestmark = pytest.mark.skipif(not ed.available(), reason="pandoc is not installed")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
PIC = "{http://schemas.openxmlformats.org/drawingml/2006/picture}"


def open_docx(data: bytes) -> docx.document.Document:
    return docx.Document(io.BytesIO(data))


def count(html: str, tag: str) -> int:
    return sum(1 for n in _parse(html).walk() if n.tag == tag)


def drawings(document) -> list:
    return list(document.element.body.iter(f"{WP}inline"))


PAGE = (
    '<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>La vitesse</title>'
    "<style>p { color: red }</style></head><body><main>"
    '<h1 id="t">La vitesse</h1><h2>Deux</h2><h3>Trois</h3><h6>Six</h6>'
    '<p>See <a href="#t">the top</a> and <a href="https://example.org/a?b=1&amp;c=2">the web</a>'
    ' and <math display="inline"><mi>x</mi><mo>=</mo><msup><mi>y</mi><mn>2</mn></msup></math>.</p>'
    '<div class="pagebreak readablestem"><hr role="doc-pagebreak" aria-label="Page 2"'
    ' id="pagebreak-2"><span aria-hidden="true">Page 2</span></div>'
    '<div class="equation"><math display="block"><mfrac><mi>d</mi><mi>t</mi></mfrac></math></div>'
    '<table><caption>Speeds</caption><thead><tr><th scope="col">Car</th>'
    '<th scope="col">km/h</th></tr></thead><tbody><tr><th scope="row">A</th><td>50</td></tr>'
    "</tbody></table>"
    f'<figure><img src="{DATA_URI}" alt="A dot at the origin" width="1" height="1">'
    "<figcaption>Figure 1</figcaption></figure>"
    '<details class="figure-description"><summary>Description of Figure 1</summary>'
    "<p>A single dot where the axes cross.</p></details>"
    f'<div class="decorative"><img src="{DATA_URI}" alt="" width="1" height="1"></div>'
    "<figure><p>A picture left out, in words.</p><figcaption>Figure 2</figcaption></figure>"
    '<img src="https://example.org/remote.png" alt="a remote picture">'
    "<ol><li>one</li><li>two<ul><li>nested</li></ul></li></ol>"
    # a list that prints its own markers, a page marker opening its first item
    '<ol class="printed-markers" role="list"><li><div class="pagebreak readablestem">'
    '<hr role="doc-pagebreak" aria-label="Page 3" id="pagebreak-3"></div>'
    '<span class="list-marker">(A)</span> Nucleus<ol><li>inner</li></ol></li>'
    '<li><span class="list-marker">(B)</span> Wall</li></ol>'
    '<script>alert(1)</script><form action="/x"><input name="a"><button>Go</button></form>'
    "</main></body></html>"
)


@pytest.fixture(scope="module")
def page():
    made = ed.export_docx(PAGE)
    return made, open_docx(made.data)


# --------------------------------------------------------------------- every document


@pytest.fixture
def made(request):
    html = source_html(getattr(request, "param", "demo"))
    export = ed.export_docx(html)
    return html, export, open_docx(export.data)


@pytest.mark.parametrize("made", ["demo", "latex/calculus_notes.pdf"], indirect=True)
def test_every_equation_is_a_native_equation(made):
    html, export, document = made
    equations = list(document.element.body.iter(f"{M}oMath"))
    assert len(equations) == count(html, "math") == export.equations


def test_the_note_about_this_version_is_in_every_output_once():
    """One page, one note: the Word file, the EPUB, the Canvas page and Listen's transcript
    each carry the note's facts, said once (pandoc reads only `<main>`, F-127). Its first
    sentence names the file it is (a PDF, a LaTeX source) and the version it sits in: only
    the web page says "a web version" (SW18.6)."""
    html = source_html("golden/sample")
    about = re.search(r'<section id="about-conversion".*?</section>', html, re.S)
    assert about is not None
    lines = [
        " ".join(unescape(re.sub(r"<[^>]+>", "", p)).split())
        for p in re.findall(r"<p\b[^>]*>(.*?)</p>", about.group(0), re.S)
    ]
    assert lines[0] == ABOUT_TITLE and len(lines) >= 3
    opening = lines[1]
    assert opening.startswith("This is a web version of a ")
    word = open_docx(ed.export_docx(html).data)
    canvas = export_canvas(html, title="Doc", folder="doc-3f9a2b", course_number="12345")
    texts = {
        "word": [" ".join(p.text.split()) for p in word.paragraphs],
        "epub": plain(ee.export_epub(html).content),
        "canvas": plain(canvas.page_html or ""),
        "listen": [item.text for item in listen.build_transcript(html, {})],
    }
    versions = {"word": "a Word", "epub": "an EPUB", "canvas": "a Canvas", "listen": "a web"}
    for name, text in texts.items():
        joined = " ".join(text) if isinstance(text, list) else text
        assert all(line in joined for line in lines[2:]), name
        assert opening.replace("a web", versions[name], 1) in joined, name
        assert joined.count(CONTACT) == 1, name


def test_a_figure_description_with_a_list_maths_and_facts_reaches_word_and_epub():
    """What `figure_details` writes after a figure (neutral words): paragraphs, a list, maths
    as maths and the facts as a list, in both formats; the picture and its alt text stay in
    the figure before it."""
    from readablestem.core.types import Fact, FigureFix
    from readablestem.pipeline import figure_details

    figure = FigureFix(
        role="diagram",
        alt="Two boxes joined by an arrow.",
        long_description="Read it left to right, with \\(x = 2\\).\n\u2022 Box one feeds box two.",
        facts=[Fact(text="Box one", kind="entity"), Fact(text="Arrow from one to two")],
    )
    details = figure_details.render_details(
        figure, "Figure 1", table_id=None, authored_class="readablestem"
    )
    html = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>T</title></head>'
        f'<body><main><h1>T</h1><figure><img src="{DATA_URI}" alt="{figure.alt}" width="1" '
        f'height="1"><figcaption>Figure 1</figcaption></figure>{details}</main></body></html>'
    )
    word = open_docx(ed.export_docx(html).data)
    text = " ".join(" ".join(p.text.split()) for p in word.paragraphs)
    assert "Read it left to right" in text and "Box one feeds box two" in text
    assert "Arrow from one to two" in text
    assert len(list(word.element.body.iter(f"{M}oMath"))) == 1
    assert len(drawings(word)) == 1
    content = ee.export_epub(html).content
    assert content.count("<li>") >= 3 and "<math" in content and 'alt="Two boxes' in content


def plain(markup: str) -> str:
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", markup)).split())


def test_headings_are_word_heading_styles(made):
    html, export, document = made
    levels = [
        int(p.style.name.removeprefix("Heading "))
        for p in document.paragraphs
        if p.style.name.startswith("Heading ")
    ]
    expected = [int(n.tag[1]) for n in _parse(html).walk() if re.fullmatch(r"h[1-6]", n.tag)]
    assert levels == expected
    assert export.headings == len(expected)


def test_every_picture_has_alt_text_and_never_its_address(made):
    html, export, document = made
    pictures = drawings(document)
    assert export.images == len(pictures)
    for inline in pictures:
        outer = inline.find(f"{WP}docPr").get("descr")
        assert outer
        for inner in inline.iter(f"{PIC}cNvPr"):
            assert inner.get("descr") == outer
        assert not outer.startswith(("data:", "http"))
    alts = [n.attrs.get("alt", "") for n in _parse(html).walk() if n.tag == "img"]
    assert sorted(i.find(f"{WP}docPr").get("descr") for i in pictures) == sorted(
        a for a in alts if a
    )


# --------------------------------------------------------------------- one page with everything


def test_a_table_has_a_header_row_and_a_caption(page):
    export, document = page
    assert len(document.tables) == 1 == export.tables
    assert export.header_rows == 1
    table = document.tables[0]
    row = table.rows[0]._tr.find(f"{W}trPr")
    assert row is not None and row.find(f"{W}tblHeader") is not None
    assert [c.text for c in table.rows[0].cells] == ["Car", "km/h"]
    assert table.rows[1].cells[1].text == "50"
    assert any(p.text == "Speeds" for p in document.paragraphs)


def test_a_tables_columns_are_as_wide_as_their_words():
    """Equal columns broke "10:00" in two in LibreOffice, which keeps the widths of the file."""
    row = "<tr>" + "<td>10:00</td>" * 10 + "<td>Bring the notes of the last class</td></tr>"
    html = (
        '<html lang="en"><head><title>T</title></head><body><main><table><tbody>'
        f"{row}</tbody></table></main></body></html>"
    )
    body = open_docx(ed.export_docx(html).data).element.body
    widths = [int(column.get(f"{W}w")) for column in body.iter(f"{W}gridCol")]
    assert len(widths) == 11 and sum(widths) <= 9370  # the page's text width, rounded
    # five characters of Cambria at 12 points (30 points), and the cell's margins (10.8)
    assert min(widths) >= 20 * (30 + 10.8)
    listed = html.replace("<table>", "<ul><li>a<ul><li>b<table>").replace(
        "</table>", "</table></li></ul></li></ul>"
    )
    table = next(open_docx(ed.export_docx(listed).data).element.body.iter(f"{W}tbl"))
    widths = [int(column.get(f"{W}w")) for column in table.iter(f"{W}gridCol")]
    indent = int(table.find(f"{W}tblPr/{W}tblInd").get(f"{W}w"))
    assert indent > 0 and indent + sum(widths) <= 9370  # its right edge is the text's


def test_a_list_says_one_marker_per_item(page):
    """A Word list numbers its items as the browser does; a list whose items print their own
    markers ("(A)") stays a Word list but writes no number before them ("1. (A) Nucleus")."""
    export, document = page
    numbering = ET.fromstring(zipfile.ZipFile(io.BytesIO(export.data)).read("word/numbering.xml"))
    formats = {
        a.get(f"{W}abstractNumId"): {
            lvl.get(f"{W}ilvl"): lvl.find(f"{W}numFmt").get(f"{W}val")
            for lvl in a.findall(f"{W}lvl")
        }
        for a in numbering.findall(f"{W}abstractNum")
    }
    abstract = {
        n.get(f"{W}numId"): n.find(f"{W}abstractNumId").get(f"{W}val")
        for n in numbering.findall(f"{W}num")
    }
    written = {}  # each list paragraph's text: the format of the number Word writes before it
    for p in document.paragraphs:
        num = p._p.find(f"{W}pPr/{W}numPr")
        if num is not None:
            level = num.find(f"{W}ilvl").get(f"{W}val")
            written[p.text] = formats[abstract[num.find(f"{W}numId").get(f"{W}val")]][level]
    assert written["[Page 3] (A) Nucleus"] == written["(B) Wall"] == "none"
    assert written["one"] == "decimal" and written["inner"] != "none"  # the browser's numbers


def test_words_in_another_language_say_so_and_the_others_do_not():
    """A paragraph's language was lost, and a heading's went on over all that follows it."""
    html = (
        '<html lang="en"><head><title>T</title></head><body><main><h2 lang="fr">Bonjour</h2>'
        '<p>Hello</p><p lang="ta">வணக்கம்</p></main></body></html>'
    )
    said = {}  # by Word's kind of script: Tamil is read by `bidi`
    for run in open_docx(ed.export_docx(html).data).element.body.iter(f"{W}r"):
        language = run.find(f"{W}rPr/{W}lang")
        kinds = [f"{W}val", f"{W}bidi"]
        said[run.text] = {language.get(k) for k in kinds} if language is not None else None
    assert said == {"T": None, "Bonjour": {"fr"}, "Hello": None, "வணக்கம்": {"ta"}}


def test_the_page_numbers_are_kept_and_take_no_items_number(page):
    _, document = page
    said = [p.text for p in document.paragraphs]
    assert "Page 2" in said
    assert "[Page 3] (A) Nucleus" in said  # in the item's own paragraph


def test_nothing_that_runs_or_loads_is_carried(page):
    export, document = page
    names = zipfile.ZipFile(io.BytesIO(export.data)).namelist()
    assert not [n for n in names if "vba" in n.lower() or n.endswith(".js")]
    text = " ".join(p.text for p in document.paragraphs)
    assert "alert(1)" not in text and "Go" not in text.split()
    assert "a remote picture" not in [i.find(f"{WP}docPr").get("descr") for i in drawings(document)]
    assert "a remote picture" in text  # the remote picture became its alt text


def test_a_remote_picture_is_never_fetched():
    """The address of a picture in the page is not opened, by pandoc or by this module."""
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(5)
    server.settimeout(0.5)
    hits: list[bytes] = []
    done = threading.Event()

    def accept() -> None:
        while not done.is_set():
            try:
                conn, _ = server.accept()
            except (TimeoutError, OSError):
                continue
            hits.append(conn.recv(100))
            conn.close()

    thread = threading.Thread(target=accept, daemon=True)
    thread.start()
    port = server.getsockname()[1]
    try:
        html = (
            f'<html lang="en"><body><h1>T</h1><img src="http://127.0.0.1:{port}/a.png" alt="x">'
            '<img src="file:///etc/hostname" alt="y"><img src="/etc/hostname" alt="z">'
            "</body></html>"
        )
        made = ed.export_docx(html)
    finally:
        done.set()
        thread.join(2)
        server.close()
    assert hits == []
    assert made.images == 0


def test_a_document_of_many_scanned_pages_is_made_within_the_childs_memory(monkeypatch):
    """O-396: pandoc holds a picture's data address about 200 times its size, so a scanned
    100-page document (a picture a page) needed more than the child's heap and failed. The
    heap here is a tenth of production's and the pages are 12 of the 100."""
    from PIL import Image

    monkeypatch.setattr(ed, "HEAP_LIMIT", "150m")
    figures = []
    for number in range(6):
        picture = Image.effect_noise((425, 550), 20 + number).convert("RGB").resize((1275, 1650))
        buffer = io.BytesIO()
        picture.save(buffer, "JPEG", quality=60)
        uri = "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()
        figures.append(f'<figure><img src="{uri}" alt="Scanned page {number}"></figure>')
    html = f'<html lang="en"><body><h1>T</h1>{"".join(figures)}</body></html>'
    assert ed.export_docx(html).images == 6


# --------------------------------------------------------------------- the child process


def fake_pandoc(tmp_path: Path, monkeypatch, body: str) -> None:
    """A `pandoc` that runs `body`, first on PATH."""
    script = tmp_path / "pandoc"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)


COPY_TO_OUT = 'out=""\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\n'
SIMPLE = '<html lang="en"><body><h1>T</h1><p>Hi</p></body></html>'


def test_a_failing_child_is_a_failure_without_text(tmp_path, monkeypatch):
    fake_pandoc(tmp_path, monkeypatch, "echo SECRET-TEXT >&2; exit 3\n")
    with pytest.raises(ed.DocxExportError) as error:
        ed.export_docx(SIMPLE)
    assert error.value.code == "failed" and "SECRET" not in str(error.value)


def test_the_child_has_no_secrets_in_its_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "hunter2")
    monkeypatch.setenv("DATABASE_URL", "postgres://x")
    seen = tmp_path / "env.txt"
    real = shutil.which("pandoc")
    fake_pandoc(tmp_path, monkeypatch, f'env > "{seen}"\nexec "{real}" "$@"\n')
    ed.export_docx(SIMPLE)
    env = seen.read_text()
    assert "hunter2" not in env and "DATABASE_URL" not in env and "SESSION_SECRET" not in env


def test_a_file_that_lacks_an_equation_is_refused(tmp_path, monkeypatch):
    """If pandoc cannot convert a `<math>`, the export fails rather than drop it."""
    plain = ed.export_docx(SIMPLE).data
    stub = tmp_path / "plain.docx"
    stub.write_bytes(plain)
    fake_pandoc(tmp_path, monkeypatch, COPY_TO_OUT + f'cp "{stub}" "$out"\n')
    html = '<html lang="en"><body><h1>T</h1><p><math><mi>x</mi></math></p></body></html>'
    with pytest.raises(ed.DocxExportError) as error:
        ed.export_docx(html)
    assert error.value.code == "equations"


def test_kept_line_ends_and_an_algorithm_with_maths_are_written_as_lines():
    """A poem's `<br>` is a line break; an algorithm (a code block with a formula in a step)
    is lines of a paragraph with its line numbers and indentation, and its formula an
    Office equation. A unit crossed out in an equation is crossed out in Word."""
    html = (
        '<html lang="en"><head><title>T</title></head><body><main><h1>T</h1>'
        "<p>Whose woods these are<br>His house is in the village</p>"
        "<pre><code>1: for each word do\n2:   if x then\n"
        "3:     <math><mi>c</mi><mo>=</mo><mn>0</mn></math>"
        "\n4:   end if\n5: end for</code></pre>"
        '<p>Left: <math><mn>4</mn><menclose notation="updiagonalstrike"><mi>g</mi></menclose>'
        '<mo>=</mo><menclose notation="box"><mn>2</mn></menclose></math></p>'
        '<aside aria-label="Sidebar"><p>Set apart.</p></aside>'
        "<blockquote><p>Quoted.</p></blockquote></main></body></html>"
    )
    export = ed.export_docx(html)
    assert export.equations == 2
    with zipfile.ZipFile(io.BytesIO(export.data)) as archive:
        xml = archive.read("word/document.xml").decode()
    struck, boxed = re.findall(r"<m:borderBox>.*?</m:borderBox>", xml, re.S)
    assert "strikeBLTR" in struck and "hideTop" in struck
    assert re.findall(r"<m:t[^>]*>([^<]*)", struck) == ["g"] and "strike" not in boxed
    assert len(re.findall(r"<w:br ?/>", xml)) == 5  # one in the poem, four between the steps
    # A sidebar and a quotation keep a style of their own in Word, so neither reads as body text.
    assert re.search(r'w:val="Sidebar".*?Set apart', xml, re.S)
    assert re.search(r'w:val="BlockText".*?Quoted', xml, re.S)
    assert "3:" + "\N{NO-BREAK SPACE}" * 5 + "<m:oMath>" in xml.replace(
        "</w:t></w:r><m:oMath>", "<m:oMath>"
    )


def test_a_formula_means_in_word_what_it_means_on_the_page():
    r"""What pandoc loses of a formula: "5 choose 2" was 5 divided by 2, the line of an augmented
    matrix was gone, a nuclide was empty (with the version the image has), and a degree sign was a
    raised ring on nothing."""
    formulas = [
        r"\frac{\binom{5}{2}}{\binom{\frac{1}{2}}{k}}",
        r"\left[\begin{array}{c|c}1&2\\ \hline 3&4\end{array}\right]",
        r"{}^{14}_{6}\mathrm{C}",
    ]
    degrees = "<math><mrow><mn>30</mn><mi>\u00b0</mi></mrow></math>"
    body = "".join(f"<p>{m}</p>" for m in [*map(safe_latex_to_mathml, formulas), degrees])
    html = f'<html lang="en"><head><title>T</title></head><body><main>{body}</main></body></html>'
    word = open_docx(ed.export_docx(html).data)
    choose, matrix, nuclide, angle = word.element.body.iter(f"{M}oMath")
    kinds = [f.find(f"{M}fPr/{M}type").get(f"{M}val") for f in choose.iter(f"{M}f")]
    assert kinds == ["bar", "noBar", "noBar", "bar"]
    assert "".join(choose.itertext()) == "5212k"
    rows = [["".join(e.itertext()) for e in r] for r in matrix.iter(f"{M}mr")]
    assert rows == [["1", "|", "2"], ["\u2015"] * 3, ["3", "|", "4"]]
    assert "".join(nuclide.itertext()).replace("\u200b", "") == "614C"
    assert "".join(angle.itertext()) == "30\u00b0"


def test_formulas_and_pictures_are_put_back_in_their_places():
    """Pandoc is given numbers for the formulas and pictures with nothing drawn. The file has each
    formula where the page has it, a caption in words, and the page's own pictures in their size."""
    from PIL import Image

    files, shown = [], ""
    for kind, size in (("png", (96, 48)), ("jpeg", (48, 144))):
        buffer = io.BytesIO()
        Image.new("RGB", size, "red").save(buffer, kind, dpi=(96, 96))
        files.append(buffer.getvalue())
        address = f"data:image/{kind};base64,{base64.b64encode(files[-1]).decode()}"
        shown += f'<p><img alt="{kind}" src="{address}"></p>'
    x, y = "<math><mi>x</mi></math>", "<math><mi>y</mi></math>"
    square = "<math><msup><mi>x</mi><mn>2</mn></msup></math>"
    struck = '<math><menclose notation="horizontalstrike"><mtext> </mtext></menclose></math>'
    data = ed.export_docx(
        f'<html lang="en"><head><title>T</title></head><body><h1>About {x}</h1>'
        f"<p>a {y}, b <strong>{x}</strong> and {y}{struck}</p>"
        f'<math display="block"><mi>x</mi></math>'
        f"<table><caption>Values of {square}3</caption><tr><th>{y}</th></tr></table>"
        f'<table aria-label="Blank, x squared"><caption><span>Blank'
        f'<span aria-hidden="true">____</span></span>, {square}</caption>'
        f"<tr><th>{y}</th></tr></table>{shown}</body></html>"
    ).data
    body = open_docx(data).element.body
    shown_maths = ["".join(m.itertext()) for m in body.iter(f"{M}oMath")]
    assert shown_maths == [*"xyxy", "", "x", "x2", "y", "x2", "y"]
    names = [c.get(f"{W}val") for c in body.iter(f"{W}tblCaption")]
    assert names == ["Values of x23", "Blank, x squared"]  # the page's name if any, never TeX
    sizes = [(int(e.get("cx")), int(e.get("cy"))) for e in body.iter(f"{WP}extent")]
    assert sizes == [(914400, 457200), (457200, 1371600)]
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        held = [archive.read(name) for name in archive.namelist() if "/media/" in name]
    assert sorted(held) == sorted(files)


def test_one_equation_pandoc_cannot_write_does_not_fail_the_file():
    """F-502: a bold `"` (an instructor's edit) makes pandoc leave raw TeX in the text, and an
    empty `<math>` leaves nothing. The file is made; each such equation is words in its place
    (its reading and the sentence, in the Not Converted style), the export names its element,
    the other equations are Office equations, and no TeX is left."""
    bad = '<mi mathvariant="bold">&quot;</mi>'
    html = (
        '<html lang="en"><head><title>T</title></head><body><main><h1>T</h1>'
        f'<p>a <math id="m1">{bad}</math> b <math id="m2"><mi>x</mi></math>'
        ' c <math id="m3"></math></p>'
        f'<div class="equation" id="m4"><math display="block">{bad}</math></div>'
        '<div class="equation" id="m5"><math display="block"><mi>y</mi></math></div>'
        "</main></body></html>"
    )
    export = ed.export_docx(html)
    assert export.not_word == ["m1", "m3", "m4"]
    assert export.equations == 2
    with zipfile.ZipFile(io.BytesIO(export.data)) as archive:
        xml = archive.read("word/document.xml").decode()
    assert xml.count("<m:oMath>") == 2
    assert xml.count("it is complete on the web page") == 3
    assert xml.count('<w:rStyle w:val="NotConverted" />') == 3
    assert '". This equation could not be written' in unescape(xml)
    assert "$" not in xml and "mathbf" not in xml
    # A reading too long to write would leave nothing of the equation in the file: no file.
    long_reading = html.replace(bad, f"{bad}<mtext>{'a plus b ' * 60}</mtext>", 1)
    with pytest.raises(ed.DocxExportError) as error:
        ed.export_docx(long_reading)
    assert error.value.code == "equations"


LINKS = (
    '<html lang="en"><head><title>T</title></head><body><nav><a href="#h1">One</a></nav><main>'
    '<h1 id="h1">One</h1><p id="p1">Text<a id="noteref-n1" role="doc-noteref" href="#n1">1</a>'
    ' and <a role="doc-noteref" href="#n1">1</a>: <a href="#p3">a paragraph</a>,'
    ' <a href="#fig">a figure</a>, <a href="#l2">a list</a>, <a href="#c">a cell</a>,'
    ' <a href="#d">a description</a>, <a href="#pic">a picture</a>,'
    ' <a href="#gone">nothing</a>.</p>'
    '<p id="p3">Three</p><figure id="fig"><p>words</p><figcaption>F</figcaption></figure>'
    '<ul id="l2"><li><div class="pagebreak"><hr role="doc-pagebreak" aria-label="Page 2">'
    '<span aria-hidden="true">Page 2</span></div><p>a</p></li></ul>'
    '<table><tr><th>h</th></tr><tr><td id="c">x</td></tr></table>'
    '<details id="d"><summary>S</summary><p>long</p></details>'
    f'<figure id="pic"><img src="{DATA_URI}" alt="A dot" width="1" height="1">'
    "<figcaption>G</figcaption></figure>"
    '<div role="doc-footnote" id="n1"><p>The note says <math><mi>x</mi></math>.'
    ' <a role="doc-backlink" href="#noteref-n1">Back to the text</a></p></div>'
    "</main></body></html>"
)


def test_every_link_in_a_word_file_lands_and_a_note_is_a_word_footnote():
    """F-514, F-566: pandoc keeps an id on a heading, a div or a span and drops it on a
    paragraph, figure, list or cell, so most links led nowhere; a footnote's mark was an empty
    Word footnote beside a body paragraph. Now a link lands on a bookmark, the note's words are
    in the Word footnote (its equation too), and the one link with no target is its words."""
    export = ed.export_docx(LINKS)
    with zipfile.ZipFile(io.BytesIO(export.data)) as archive:
        body = ET.fromstring(archive.read("word/document.xml"))
        notes = ET.fromstring(archive.read("word/footnotes.xml"))
    bookmarks = {b.get(f"{W}name") for b in body.iter(f"{W}bookmarkStart")}
    anchors = [h.get(f"{W}anchor") for h in body.iter(f"{W}hyperlink")]
    assert anchors == ["h1", "p3", "fig", "l2", "c", "d", "pic"]
    assert set(anchors) <= bookmarks
    # A list item's bookmark is in its words, with the page's number: a paragraph before them
    # would take the item's number.
    held = [
        p
        for p in body.iter(f"{W}p")
        if "l2" in {b.get(f"{W}name") for b in p.iter(f"{W}bookmarkStart")}
    ]
    assert ["".join(t.text or "" for t in p.iter(f"{W}t")) for p in held] == ["[Page 2] a"]
    # One bookmark to a name, with any pandoc: 3.7 writes a figure's own id as well as the span.
    names = [b.get(f"{W}name") for b in body.iter(f"{W}bookmarkStart")]
    assert len(names) == len(set(names))
    assert export.links_unlinked == 1  # "nothing" is text
    real = [n for n in notes if n.get(f"{W}type") is None]
    assert len(real) == 1
    note = "".join(t.text or "" for t in real[0].iter(f"{W}t"))
    assert "The note says" in note and "Back to the text" not in note
    assert len(list(real[0].iter(f"{M}oMath"))) == 1 == export.equations
    assert len(list(body.iter(f"{W}footnoteReference"))) == 1
    assert "The note says" not in "".join(t.text or "" for t in body.iter(f"{W}t"))


# --------------------------------------------------------------------- the office programs


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice is not installed")
def test_libreoffice_opens_the_file(tmp_path):
    made = ed.export_docx(source_html("demo"))
    source = tmp_path / "in" / "demo.docx"
    source.parent.mkdir()
    source.write_bytes(made.data)
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run(
        [
            "soffice",
            f"-env:UserInstallation={(tmp_path / 'profile').as_uri()}",
            "--headless",
            "--convert-to",
            "pdf",
            "--outdir",
            str(out),
            str(source),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    assert (out / "demo.pdf").read_bytes().startswith(b"%PDF-")


# --------------------------------------------------------------------- the command


def test_the_command_writes_the_file(tmp_path, capsys):
    src = tmp_path / "doc.html"
    src.write_text(PAGE, encoding="utf-8")
    out = tmp_path / "doc.docx"
    assert cli.main(["export", "docx", str(src), str(out), "--title", "Mon titre"]) == 0
    assert open_docx(out.read_bytes()).core_properties.title == "Mon titre"
    assert "2 equations" in capsys.readouterr().out
