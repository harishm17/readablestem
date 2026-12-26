"""The output audit counts what is wrong in a built file: each kind once per place, and
nothing in a file that is right."""

import json
from collections import Counter
from pathlib import Path

import pytest

from readablestem.cli.main import main
from readablestem.config import Settings
from readablestem.core.types import Element, Fix, Kind, Status, TableCell, TableFix, TableGrid
from readablestem.eval import outputs
from readablestem.eval.measure import Converted
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline import assemble, output_audit
from readablestem.pipeline.output_audit import CODES, Facts
from readablestem.pipeline.run import CONSERVATION_CHECK, convert_pdf

# A 1 x 1 picture.
PNG = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAj"
    "CB0C8AAAAASUVORK5CYII="
)

# A page in the shape the renderer writes, with one of everything the audit reads.
PAGE = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Motion on a slope</title>
</head>
<body>
<a class="skip-link readablestem" href="#main-content">Skip to main content</a>
<span id="main-content" tabindex="-1"></span>
<main>
<div class="pagebreak readablestem"><hr role="doc-pagebreak" aria-label="Page 1" \
id="pagebreak-1"><span aria-hidden="true">Page 1</span></div>
<h1 id="p1-e0">Motion on a slope</h1>
<p id="p1-e1">A cart rolls down a smooth slope from rest.\
<a id="noteref-p2-e5" role="doc-noteref" href="#p2-e5">1</a></p>
<h2 id="p1-e2">Setting up the problem</h2>
<p id="p1-e3">The speed is <math display="inline" id="p1-e4"><mi>v</mi></math> at the \
bottom of the slope.</p>
<p id="p1-e5">Press <img src="{PNG}" alt="the red button" width="10" height="10">, then \
release the cart.</p>
<figure id="p1-e6"><img src="{PNG}" alt="A cart at the top of a slope." width="10" \
height="10"><figcaption>Figure 1. The cart before it is released.</figcaption></figure>
<p id="p1-e7">See <a href="#p1-e6">Figure 1</a> for the starting position of the cart.</p>
<div class="pagebreak readablestem"><hr role="doc-pagebreak" aria-label="Page 2" \
id="pagebreak-2"><span aria-hidden="true">Page 2</span></div>
<h2 id="p2-e0">Measured values</h2>
<div class="table-scroll" id="p2-e1" role="group" aria-label="Table" tabindex="0"><table>\
<thead><tr><th scope="col">Trial</th><th scope="col">Time in seconds</th></tr></thead>\
<tbody><tr><td>First</td><td>2.1</td></tr></tbody></table></div>
<p id="p2-e2">The first trial was the slowest of the three trials.</p>
<p id="p2-e3">The second trial was faster than the first trial.</p>
<div class="flagged" id="p2-e4" data-status="failed"><img src="{PNG}" \
alt="A hand sketch of the track." width="10" height="10">\
<p class="flag-note readablestem" role="note"><span class="flag-label">Not converted.</span> \
This sketch is shown as a picture of the original.</p></div>
<div role="doc-footnote" id="p2-e5"><p>The slope is three metres long. \
<a role="doc-backlink" href="#noteref-p2-e5">Back to the text</a></p></div>
</main>
<footer id="about-conversion" class="about readablestem">
<p>This is a web version of a PDF from your course.</p>
</footer>
</body>
</html>
"""

FACTS = Facts(
    lang="en",
    order=(
        *(f"p1-e{n}" for n in range(8)),
        *(f"p2-e{n}" for n in range(6)),
    ),
    open=frozenset(),
    kept=frozenset({"p2-e4"}),
)


def _changed(page: str, *changes: tuple[str, str]) -> str:
    for old, new in changes:
        assert page.count(old) == 1, old
        page = page.replace(old, new)
    return page


SEE = '<p id="p1-e7">See <a href="#p1-e6">Figure 1</a> for the starting position of the cart.</p>'
FIRST = '<p id="p2-e2">The first trial was the slowest of the three trials.</p>\n'
SECOND = '<p id="p2-e3">The second trial was faster than the first trial.</p>\n'

# One defect of each kind, in a file made from the page.
EXPORT_DEFECTS = (
    ('alt="A cart at the top of a slope."', 'alt="A cart \ue000 at the top."'),  # out_char
    ('<h2 id="p1-e2">Setting up the problem</h2>\n', ""),  # out_text_lost
    (  # out_text_twice
        SEE,
        SEE + "<p>See Figure 1 for the starting position of the cart.</p>",
    ),
    (FIRST + SECOND, SECOND + FIRST),  # out_order
    ('<math display="inline" id="p1-e4"><mi>v</mi></math>', "v"),  # out_math_fallback
    ('href="#p1-e6"', 'href="#nowhere"'),  # out_link_dead
    (' alt="A hand sketch of the track."', ""),  # out_alt_missing
    (  # out_table_header
        '<thead><tr><th scope="col">Trial</th><th scope="col">Time in seconds</th></tr></thead>',
        "<thead><tr><td>Trial</td><td>Time in seconds</td></tr></thead>",
    ),
    ('<h2 id="p2-e0">Measured values</h2>', '<h4 id="p2-e0">Measured values</h4>'),  # out_heading
    ('<html lang="en">', "<html>"),  # out_lang
    ("<p>The slope is three metres long.", ""),  # out_note_lost
    (f'<img src="{PNG}" alt="the red button" width="10" height="10">, then', " , then"),  # out_hole
    (  # out_notice_missing
        '<p class="flag-note readablestem" role="note"><span class="flag-label">Not converted.'
        "</span> This sketch is shown as a picture of the original.</p>",
        "",
    ),
)

# One defect of each kind the page itself can have, against the stored result.
PAGE_DEFECTS = (
    (  # out_char: the placeholder of a picture left in a paragraph's words
        "A cart rolls down a smooth slope from rest.",
        "A cart rolls down a smooth slope \ufffc from rest.",
    ),
    ('<h2 id="p1-e2">Setting up the problem</h2>\n', ""),  # out_text_lost
    (  # out_text_twice
        SEE,
        SEE + '<p id="p1-e1">A cart rolls down a smooth slope from rest.</p>',
    ),
    (FIRST + SECOND, SECOND + FIRST),  # out_order
    (  # out_math_fallback: an equation kept as a picture that says nothing
        '<math display="inline" id="p1-e4"><mi>v</mi></math>',
        f'<span class="flagged-inline" id="p1-e4"><img src="{PNG}" alt=""></span>',
    ),
    ('href="#p1-e6"', 'href="#nowhere"'),  # out_link_dead
    (' alt="the red button"', ""),  # out_alt_missing
    (  # out_table_header
        '<thead><tr><th scope="col">Trial</th><th scope="col">Time in seconds</th></tr></thead>',
        "<thead><tr><td>Trial</td><td>Time in seconds</td></tr></thead>",
    ),
    ('<h2 id="p2-e0">Measured values</h2>', '<h4 id="p2-e0">Measured values</h4>'),  # out_heading
    ('<html lang="en">', "<html>"),  # out_lang
    ("three metres long. ", "three the -metres long. "),  # out_hole
    (  # out_notice_missing: a kept picture with nothing to say so
        '<div class="flagged" id="p2-e4" data-status="failed">',
        '<div id="p2-e4">',
    ),
    (
        '<p class="flag-note readablestem" role="note"><span class="flag-label">Not converted.'
        "</span> This sketch is shown as a picture of the original.</p>",
        "",
    ),
)


@pytest.mark.parametrize(
    ("output", "defects", "kinds"),
    [
        (output_audit.CANVAS_INDEX, EXPORT_DEFECTS, CODES),
        # A note that the page lost is an element that the page lost: `out_text_lost`.
        (output_audit.HTML, PAGE_DEFECTS, tuple(c for c in CODES if c != "out_note_lost")),
    ],
)
def test_one_defect_of_each_kind_is_one_count_of_each(output, defects, kinds):
    page = output_audit.read_html(PAGE)
    built = output_audit.read_html(_changed(PAGE, *defects), output)

    counts = Counter(count.code for count in output_audit.audit(built, page, FACTS))

    assert counts == dict.fromkeys(kinds, 1)


def test_the_report_adds_up_the_places_and_keeps_a_short_recording_apart(tmp_path, capsys):
    # Two uploads as a replay measured them: a page with every defect, and a page that is
    # right but whose recording lacked answers, which is no evidence either way.
    wrong = outputs.audit_files(_changed(PAGE, *PAGE_DEFECTS), FACTS, {})
    right = outputs.audit_files(PAGE, FACTS, {})
    run = [
        Converted("w_lecture_5111", pages=2, outputs=wrong),
        Converted("w_scan_slides+image_pages", pages=1, outputs=right, missed=3),
        Converted("w_pset_801", pages=4),  # a record kept before the files were audited
    ]
    records, out = tmp_path / "records.json", tmp_path / "outputs.json"
    records.write_text(json.dumps({"runs": [[done.as_dict() for done in run]]}))

    assert main(["eval", "outputs", "--from", str(records), "--out", str(out)]) == 0

    metrics = json.loads(out.read_text())["metrics"]
    assert metrics["uploads"] == {
        "measured": 1,
        "answers_missing": {"w_scan_slides+image_pages": 3},
        "not_measured": ["w_pset_801"],
    }
    whole = metrics["whole"]
    assert (whole["uploads"], whole["pages"]) == (1, 2)
    page_kinds = [code for code in CODES if code != "out_note_lost"]
    assert [code for code in CODES if whole["counts"][code][output_audit.HTML]] == page_kinds
    assert whole["documents"]["out_notice_missing"] == 1
    assert whole["by_upload"] == [{"upload": "w_lecture_5111", "places": len(wrong["places"])}]
    assert "1 uploads whose recording lacks answers" in capsys.readouterr().out


FIXTURES = Path(__file__).parent / "fixtures"
TWO_COLUMNS = FIXTURES / "layout" / "two_column.pdf"


def read_as_printed(element) -> dict:
    """A table reading that gives the cells the PDF prints, so the table's fix is accepted."""
    grid = element.table
    rows = [[""] * grid.cols for _ in range(grid.rows)]
    for cell in grid.cells:
        rows[cell.row][cell.col] = cell.text
    head = {"latex": "", "row_span": 1, "col_span": 1}
    return {
        "is_data_table": True,
        "caption": element.caption or "",
        "rows": [
            {"cells": [{**head, "text": t, "header": "none" if r else "col"} for t in row]}
            for r, row in enumerate(rows)
        ],
    }


@pytest.mark.parametrize(
    ("pdf", "kind"),
    [
        (TWO_COLUMNS, Kind.PARAGRAPH),
        (TWO_COLUMNS, Kind.HEADING),
        (FIXTURES / "tables" / "word_tables.pdf", Kind.TABLE),
    ],
    ids=["paragraph", "heading", "table"],
)
def test_an_element_whose_words_the_page_lacks_is_a_required_decision(monkeypatch, pdf, kind):
    # A rendering fault drops the words of one element the check holds, whatever its kind:
    # its accepted fix (or none) becomes a required decision, with its notice.
    settings = Settings(_env_file=None, feature_page_reader=False)  # type: ignore[call-arg]
    data = pdf.read_bytes()
    first = convert_pdf(data, settings=settings, client=FakeVisionClient()).result
    element = next(e for e in first.elements if e.kind is kind)
    answers = {"table": lambda request: read_as_printed(element)} if kind is Kind.TABLE else {}
    monkeypatch.setattr(
        output_audit, "text_off_page", lambda page, words: [i for i in words if i == element.id]
    )

    result = convert_pdf(data, settings=settings, client=FakeVisionClient(responders=answers))

    [fix] = [f for f in result.result.fixes if f.element_id == element.id]
    assert (fix.status, fix.review, fix.reason) == (
        Status.NEEDS_REVIEW,
        "required",
        "text.not_on_page",
    )
    notices = result.result.notices
    assert any(n.code == "text_not_on_page" and n.element_id == element.id for n in notices)


def test_a_table_whose_caption_is_kept_twice_is_not_said_to_lack_words():
    caption = "Table 3: Scores of the four settings, with the best of each in the last row"
    grid = TableGrid(
        rows=2,
        cols=1,
        cells=[
            TableCell(row=0, col=0, text="Score", header="col"),
            TableCell(row=1, col=0, text="6"),
        ],
        caption=caption,
    )
    table = Element(
        id="p1-e1",
        kind=Kind.TABLE,
        page=0,
        bbox=(0, 0, 100, 100),
        order=0,
        text="Score 6",
        caption=caption,
        table=grid,
    )
    fix = Fix(
        element_id=table.id, kind=table.kind, status=Status.ACCEPTED, table=TableFix(grid=grid)
    )
    html = assemble.render_html(title="T", lang="en", elements=[table], fixes=[fix], crops={})

    held = output_audit.held_words([table], [fix])

    assert held[table.id]
    assert output_audit.text_off_page(output_audit.read_html(html), held) == []


def test_the_check_that_fails_is_skipped_counted_and_the_job_finishes(monkeypatch):
    def broken(page, words):
        raise RuntimeError("the secret words of the document")

    monkeypatch.setattr(output_audit, "text_off_page", broken)
    output = convert_pdf(
        TWO_COLUMNS.read_bytes(),
        settings=Settings(_env_file=None, feature_page_reader=False),
        client=FakeVisionClient(),
    )  # type: ignore[call-arg]

    assert output.result.html
    assert output.facts is not None
    skipped = [f for f in output.facts.shadow if f.step == CONSERVATION_CHECK]
    assert [(f.outcome, f.error) for f in skipped] == [("failed", "RuntimeError")]
    assert not any(n.code == "text_not_on_page" for n in output.result.notices)
