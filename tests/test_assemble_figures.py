"""How assemble writes figures with a long description or a chart data table (a folded
`<details>` after the figure), and the re-encoded figure images of the student file
(UX review MF23)."""

from __future__ import annotations

import random
import re
import time

import pymupdf
import pytest

from readablestem.core.types import (
    Element,
    Fact,
    FigureFix,
    Fix,
    Kind,
    Status,
)
from readablestem.pipeline import figure_details, figure_images
from readablestem.pipeline.assemble import FIGURE_NOT_DESCRIBED_ALT, render_html
from readablestem.pipeline.html_checks import static_checks
from steps_support import reader_client

LONG = (
    "Line graph of the position of a car against time.\n"
    "Position rises in a straight line from 400 m at 0 s to 2000 m at 6.40 s."
)
ALT = "Line graph of position against time: a straight line rising."


def png(width: int = 40, height: int = 20, *, noise: bool = False, alpha: bool = False) -> bytes:
    n = 4 if alpha else 3
    if noise:
        samples = random.Random(width * height).randbytes(width * height * n)
    else:
        samples = bytes([90] * (width * height * n))
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, width, height, samples, alpha)
    return pixmap.tobytes("png")


def grid() -> object:
    return figure_details.data_grid(
        ["Time (s)", "Position (m)"], [["0", "400"], ["0.50", "525"], ["6.40", "<2000>"]]
    )


def figure_fix(status: Status = Status.ACCEPTED, **kw) -> Fix:
    figure = FigureFix(figure_type="chart", alt=ALT, **kw)
    return Fix(element_id="p1-e5", kind=Kind.FIGURE, status=status, confidence=0.9, figure=figure)


def figure_element(caption: str | None = "Figure 2.3 Position of a car.") -> Element:
    return Element(
        id="p1-e5", kind=Kind.FIGURE, page=0, bbox=(72, 72, 300, 220), order=5, caption=caption
    )


def render(fix: Fix, element: Element | None = None, crops=None) -> str:
    return render_html(
        title="T",
        lang="en",
        elements=[element or figure_element()],
        fixes=[fix],
        crops={"p1-e5": png()} if crops is None else crops,
    )


def details(html: str) -> str:
    match = re.search(r"<details.*?</details>", html, re.S)
    assert match, html
    return match.group(0)


# ---------------------------------------------------------------------- long descriptions


@pytest.mark.parametrize(
    ("captions", "summaries"),
    [
        # Figures with no number are counted, as sidebars are, so a screen reader's list of
        # buttons tells their summaries apart; one alone is "the figure".
        (
            [None, "Figure 4 Speed.", "A car on a ramp."],
            ["picture 1 of 2", "Figure 4", "picture 2 of 2"],
        ),
        ([None], ["the figure"]),
    ],
)
def test_each_description_summary_says_which_figure(captions, summaries):
    elements = [
        figure_element(caption).model_copy(update={"id": f"p1-e{i}", "order": i})
        for i, caption in enumerate(captions)
    ]
    fixes = [
        figure_fix(long_description=LONG).model_copy(update={"element_id": e.id}) for e in elements
    ]
    html = render_html(
        title="T", lang="en", elements=elements, fixes=fixes, crops={e.id: png() for e in elements}
    )
    said = re.findall(r'<summary class="readablestem">Description of ([^<]*)</summary>', html)
    assert said == summaries


def test_values_read_from_the_image_are_captioned_as_approximate():
    html = render(
        figure_fix(
            long_description=LONG,
            data_table=grid(),
            data_values_from_text=False,
        )
    )
    block = details(html)
    assert (
        '<div class="table-scroll" role="group" aria-labelledby="p1-e5-data-caption" '
        'tabindex="0"><table><caption id="p1-e5-data-caption">Data read from Figure 2.3; '
        "the values are approximate</caption>"
    ) in block
    assert '<th scope="col">Time (s)</th><th scope="col">Position (m)</th>' in block
    assert '<th scope="row">0.50</th><td>525</td>' in block
    assert "&lt;2000&gt;" in block and "<2000>" not in block  # cells are escaped
    assert "th, td {" in html  # the table CSS came with it
    assert all(c.passed for c in static_checks(html))


def test_model_text_in_the_description_is_escaped():
    html = render(figure_fix(long_description="A <b>bold</b> claim & more text here, enough."))
    assert "<p>A &lt;b&gt;bold&lt;/b&gt; claim &amp; more text here, enough.</p>" in html


def test_a_long_description_keeps_its_lists_and_maths_and_estimated_facts_say_so():
    # Long (no cut), with a list, maths as MathML and facts; a fact whose value was only read
    # from the picture says it is estimated, once, while a relation placed roughly from the
    # drawing is part of the description and is written as it is.
    long = "Read left to right, with \\(x = 2\\).\n" + "\n".join(
        f"\u2022 Step {n} of the walk." for n in range(1, 16)
    )
    facts = [
        Fact(text="axis t", basis="printed"),
        Fact(text="about 3 at the end", basis="estimated"),
        Fact(text="The peak is 4 V.", kind="value", basis="estimated"),
        Fact(text="the curve ends near the middle", kind="relation", basis="estimated"),
    ]
    html = render(figure_fix(long_description=long, facts=facts))
    block = details(html)
    assert block.count("<li>") == 15 + 4 and "<math" in block and "\\(" not in block
    assert (
        "<li>axis t</li><li>about 3 at the end</li><li>The peak is 4 V (estimated).</li>"
        "<li>the curve ends near the middle</li></ul>"
    ) in block
    assert all(c.passed for c in static_checks(html))


# ---------------------------------------------------------------------- MF23 images


def size_of(data: bytes) -> tuple[int, int]:
    pixmap = pymupdf.Pixmap(data)
    return pixmap.width, pixmap.height


def test_a_photo_becomes_a_jpeg():
    crop = png(300, 200, noise=True)
    mime, data = figure_images.student_image(crop, "photo")
    assert mime == "image/jpeg" and len(data) < len(crop)
    assert size_of(data) == (300, 200)


@pytest.fixture
def fresh_cache():
    figure_images.clear_cache()
    yield
    figure_images.clear_cache()


def test_an_image_leaves_the_memory_at_its_time(fresh_cache, monkeypatch):
    """Nothing else is asked for: its document may have been deleted by another process."""
    monkeypatch.setattr(figure_images, "CACHE_TTL_S", 0.05)
    figure_images.student_image(png(100, 60, noise=True), "photo")
    assert figure_images._cache
    until = time.monotonic() + 10
    while figure_images._cache and time.monotonic() < until:
        time.sleep(0.02)
    assert not figure_images._cache


def test_deleting_a_job_forgets_the_images_made_from_its_figures(fresh_cache):
    from datetime import UTC, datetime

    from readablestem.ops.retention import delete_jobs
    from readablestem.web import db

    figure_images.student_image(png(100, 60, noise=True), "photo")
    assert figure_images._cache
    engine = db.make_engine("sqlite://")
    db.create_all(engine)
    with db.session_scope(db.make_sessionmaker(engine)) as session:
        user = db.User(email="x@example.org", is_allowed=True)
        session.add(user)
        session.flush()
        job = db.Job(
            user_id=user.id, filename="f.pdf", retain_until=datetime(2099, 1, 1, tzinfo=UTC)
        )
        session.add(job)
        session.flush()
        delete_jobs(session, [job.id])
    assert not figure_images._cache
    engine.dispose()


# ---------------------------------------------------------------------- decoration


def decorated_pdf() -> bytes:
    """Three pages of text with a logo at the same place on each, a thin rule on the first
    and a photo on the second: each a picture of its own pixels, none plain."""
    doc = pymupdf.open()
    logo = png(60, 60, noise=True)
    for n in range(3):
        page = doc.new_page(width=612, height=792)
        page.insert_text((72, 90), f"Section {n + 1}", fontsize=20)
        for i in range(6):
            line = f"Paragraph {i} of page {n + 1} says something about motion and force."
            page.insert_text((72, 130 + 18 * i), line, fontsize=11)
        page.insert_image(pymupdf.Rect(480, 260, 540, 320), stream=logo)
        if n == 0:
            page.insert_image(pymupdf.Rect(90, 400, 522, 414), stream=png(432, 14, noise=True))
        if n == 1:
            page.insert_image(pymupdf.Rect(150, 400, 450, 625), stream=png(200, 150, noise=True))
        page.insert_text((72, 700), "More words below the picture for the reader.", fontsize=11)
    return doc.tobytes()


def decorated_answers(role: str) -> list[str]:
    """`decorated_pdf` as a page reader that gives each picture `role` and no words writes it."""

    def picture(box: str) -> str:
        return f'<figure data-role="{role}" data-src="{box}"></figure>'

    logo, rule = picture("box:1324,717,1490,882"), picture("box:248,1103,1440,1142")
    photo = picture("box:414,1103,1241,1724")
    return [f"<h1>Section {n + 1}</h1>{logo}{more}" for n, more in enumerate((rule, photo, ""))]


@pytest.mark.parametrize(
    "role", ["decoration", "photo"], ids=["reader-says-decoration", "reading-failed"]
)
def test_only_decoration_with_evidence_has_empty_alt_text_in_every_output(role):
    """WS6.4 (F-246): a logo repeated on every page is decoration when the reader says
    so; a picture on one page, or one the reader wrote no words for, is not. Every output
    writes words for it: what kind of picture it is, with nothing to decide, or "Figure not
    described" and a required decision. A person can still say it is decoration."""
    import zipfile
    from io import BytesIO

    from readablestem.config import Settings
    from readablestem.core import triage
    from readablestem.pipeline import export_canvas, export_docx, export_epub
    from readablestem.pipeline.run import convert_pdf
    from readablestem.web import listen, review

    client = reader_client(*decorated_answers(role))
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    output = convert_pdf(decorated_pdf(), settings=settings, client=client, concurrency=1)
    result, html = output.result, output.result.html
    figures = [e for e in result.elements if e.kind is Kind.FIGURE]
    (photo,) = [e for e in figures if e.bbox[3] - e.bbox[1] > 100]
    proposal = result.fix_for(photo.id).figure
    said = (proposal and proposal.alt) or FIGURE_NOT_DESCRIBED_ALT
    assert said
    silent = 3 if role == "decoration" else 0  # the logos; the rule and the photo have words
    expected = [""] * silent + [said] * (5 - silent)

    def alts(page: str) -> list[str]:
        return sorted(re.findall(r'<img\b[^>]*?\balt="([^"]*)"', page.split("<main", 1)[-1]))

    assert alts(html) == expected
    assert alts(export_epub.export_epub(html).content) == expected
    assert alts(export_canvas.export_canvas(html, title="T", folder="t").index_html) == expected
    heard = [i for i in listen.build_transcript(html) if i.role.startswith(("Image", "Figure"))]
    assert [said in i.text for i in heard] == [True] * (5 - silent)
    if export_docx.available():
        with zipfile.ZipFile(BytesIO(export_docx.export_docx(html, title="T").data)) as docx:
            xml = docx.read("word/document.xml").decode()
        described = sorted(
            re.search(r'\bdescr="([^"]*)"', tag)[1] if "descr=" in tag else ""
            for tag in re.findall(r"<wp:docPr\b[^>]*>", xml)
        )
        assert described == expected
    # The evidenced decoration passes the output's checks; a picture with no words is a decision.
    assert all(c.passed for c in static_checks(html) if c.name.startswith("html.img_alt"))
    assert result.fix_for(photo.id).review == ("optional" if role == "decoration" else "required")
    assert (triage.required_decisions(result.fixes) == 0) == (role == "decoration")
    # A person's decision is evidence.
    review.apply_review(result, photo.id, "edit", {"alt": "", "decorative": "on"})
    left = [""] * (silent + 1) + [said] * (4 - silent)
    assert alts(review.rerender_html(result, output.crops)) == left


# ---------------------------------------------------------------------- browser


def wide_grid():
    header = ["Time (s)", *(f"Position of cart {n} (m)" for n in range(1, 8))]
    rows = [[str(t), *(str(t * n) for n in range(1, 8))] for t in range(6)]
    return figure_details.data_grid(header, rows)


def described_page() -> str:
    return render(
        figure_fix(
            long_description=LONG,
            data_table=wide_grid(),
            data_values_from_text=False,
        ),
        crops={"p1-e5": png(600, 300, noise=True)},
    )


def opened(html: str) -> str:
    return html.replace(
        '<details class="figure-description">', '<details class="figure-description" open>'
    )


@pytest.mark.browser
def test_axe_finds_no_problems_with_a_described_figure():
    pytest.importorskip("playwright.sync_api")
    from readablestem.pipeline import html_checks

    checks = html_checks.axe_checks(opened(described_page()))
    if checks == [html_checks.AXE_SKIPPED]:
        pytest.skip("Chromium for Playwright is not installed")
    assert checks == [html_checks.Check(name="axe", passed=True)]


@pytest.mark.browser
def test_the_keyboard_opens_the_description_and_reaches_the_table_at_320_px():
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error:
            pytest.skip("Playwright's Chromium is not installed")
        try:
            page = browser.new_page(viewport={"width": 320, "height": 640})
            page.set_content(described_page())
            for _ in range(8):  # the skip link and the notice's link come first
                page.keyboard.press("Tab")
                focused = page.evaluate("() => document.activeElement.tagName")
                if focused == "SUMMARY":
                    break
            page.keyboard.press("Enter")
            is_open = page.evaluate("() => document.querySelector('details').open")
            size = """() => { const i = document.querySelector('figure img');
                              return [i.clientWidth, Number(i.getAttribute('width'))]; }"""
            page.wait_for_function(
                "() => document.querySelector('figure img').clientWidth <= 288"
            )  # it shrinks a moment after the figure loses the focus
            page.locator("figure").first.evaluate("f => f.focus()")
            focused_picture = page.evaluate(size)
            page.locator("summary").first.focus()
            page.keyboard.press("Tab")
            box = page.evaluate(
                """() => [document.activeElement.className,
                          document.activeElement.scrollWidth > document.activeElement.clientWidth,
                          document.documentElement.scrollWidth,
                          document.documentElement.clientWidth]"""
            )
        finally:
            browser.close()
    assert focused == "SUMMARY" and is_open
    name, table_overflows, page_width, viewport = box
    assert name == "table-scroll" and table_overflows  # the table scrolls in its box...
    # ...as the picture does, at its printed size, while its figure has the focus...
    assert focused_picture[0] == focused_picture[1] > 288
    assert page_width <= viewport  # ...and the page does not (WCAG 1.4.10)
