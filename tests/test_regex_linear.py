"""Patterns that read text a person or a model wrote stay linear on adversarial input (CodeQL
py/polynomial-redos): a long run that never completes a match must not take quadratic time."""

from __future__ import annotations

import re
import tempfile
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import (
    Element,
    Fix,
    Kind,
    Link,
    Note,
    Run,
    Status,
    TableCell,
    TableFix,
    TableGrid,
)
from readablestem.pipeline import (
    assemble,
    equation_step,
    figure_details,
    heading_step,
    inline_text,
    text_pass,
    text_words,
    validate,
)
from readablestem.pipeline.math_canonical import latex_stream
from readablestem.pipeline.pdf_pages import page_facts
from readablestem.source import intake, report
from readablestem.web import notice_places, table_card
from work_support import cpu_limit

N = 50_000


def _fast(fn) -> None:
    with cpu_limit(0.5):
        fn()


@pytest.mark.parametrize(
    "text",
    ["a-" * N, "<a" * N],
)
def test_alt_text_checks_are_linear(text: str) -> None:
    _fast(lambda: validate._has_file_name(text))
    _fast(lambda: validate._URL_OR_MARKUP.search(text))


# The pattern `_has_file_name` replaced; it must give the same answer on any text.


# The pattern `_is_file_stem` replaced.


@pytest.mark.parametrize("text", ["a_" * N + "!", "dsc0" + "0" * N + "!", "IMG" + "_" * N])
def test_file_stem_check_is_linear(text: str) -> None:
    _fast(lambda: validate._is_file_stem(text))


def _converter_said(line: str) -> None:
    with tempfile.TemporaryDirectory() as out:
        (Path(out) / "latexml.out").write_text(line)
        report.parse(Path(out))


def _page(line: str) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=3000)
    for n in range(8):
        page.insert_text((40, 60 + 6 * n), line, fontsize=4)
    return doc.tobytes()


def _element(n: int, kind: Kind, text: str, **more) -> Element:
    more = {"page": 0, **more}
    return Element(id=f"p1-e{n}", kind=kind, bbox=(0, 0, 9, 9), order=n, text=text, **more)


def _edited(text: str) -> None:
    link = Link(start=0, end=2, kind="uri", href="https://example.org")
    paragraph = _element(0, Kind.PARAGRAPH, text, links=[link])
    text_words.remap_spans(text, text.replace("xx ", "xxx "), paragraph)


def _styled(text: str) -> None:
    """Each word a link, in bold, or with a note after it: drawn in the page, then listed."""
    spans = [(m.start(), m.end()) for m in re.finditer(r"\S+", text)]
    links = [Link(start=a, end=b, kind="uri", href="https://example.org") for a, b in spans[::3]]
    runs = [Run(start=a, end=b, kind="strong") for a, b in spans[1::3]]
    notes = [Note(at=b, kind="look", text="seen") for _, b in spans[2::3]]
    paragraph = _element(0, Kind.PARAGRAPH, text, links=links, runs=runs, notes=notes)
    inline_text.render_inline_text(text, element=paragraph, equation=str)
    notice_places.unclear_links(paragraph)


def _headings(text: str) -> None:
    lines = enumerate(text.splitlines())
    heading_step.heading_fixes([_element(n, Kind.HEADING, line, page=n // 10) for n, line in lines])


def _table_question(text: str) -> None:
    rows = [line.split(",") for line in text.splitlines()]
    cells = [
        TableCell(row=r, col=c, text=word)
        for r, row in enumerate(rows)
        for c, word in enumerate(row)
    ]
    grid = TableGrid(rows=len(rows), cols=len(rows[0]), cells=cells, source="local")
    fix = Fix(
        element_id="p1-e0",
        kind=Kind.TABLE,
        status=Status.NEEDS_REVIEW,
        confidence=0.5,
        table=TableFix(grid=grid),
    )
    table_card.table_card(fix, _element(0, Kind.TABLE, "", table=grid))


SOURCE = "\\documentclass{article}\\begin{document}"


@pytest.mark.parametrize(
    ("read", "text"),
    [
        pytest.param(validate.safe_latex_to_mathml, "x" + "~" * 1950 + "y", id="formula"),
        pytest.param(validate.check_latex, "\\not{" + " " * 4900 + "x", id="formula-command"),
        pytest.param(equation_step.read_latex, "```" + "a" * 60_000, id="formula-answer"),
        pytest.param(_edited, "xx " * 600, id="edited-text"),
        pytest.param(
            lambda text: text_pass.source_links([_element(0, Kind.PARAGRAPH, text)]),
            "words, then (1) " * 2000,
            id="numbers-in-text",
        ),
        pytest.param(_styled, "here " * 9000, id="styled-text"),
        pytest.param(
            _headings,
            "\n".join(f"{n} Title" for n in range(1, 2001)),
            id="headings",
        ),
        pytest.param(
            _table_question, "\n".join([",".join(["two words"] * 8)] * 300), id="table-question"
        ),
        pytest.param(
            figure_details.clean_long_description, "```x " + "y" * 50_000, id="description"
        ),
        pytest.param(
            lambda text: intake.inspect("notes.tex", text.encode()),
            SOURCE + "\\write" + "\n" * 40_000 + "x",
            id="latex-source",
        ),
        pytest.param(
            lambda text: intake.inspect("notes.tex", text.encode()),
            SOURCE + "\\read[" * 40_000 + "]{" + "a" * 200_000,
            id="latex-options",
        ),
        pytest.param(_converter_said, "Conversion complete " + "1" * 60_000, id="latex-messages"),
        pytest.param(
            lambda cell: figure_details.data_grid(["Folder", "Files"], [[cell, "2"]]),
            "C:\\" + "folder" * 7 + "{1}",
            id="table-cell",
        ),
        pytest.param(lambda line: page_facts.read(_page(line)), "(" * 1200, id="pdf-line"),
        pytest.param(latex_stream, "x^{" * 22 + "2" + "}" * 22, id="powers-in-powers"),
        pytest.param(
            equation_step.read_latex, r"\si{\kilo " * 22 + "g" + "}" * 22, id="units-in-units"
        ),
        pytest.param(
            assemble.estimate_width_em,
            "<mtable><mtr><mtd>" * 20 + "<mn>1</mn>" + "</mtd></mtr></mtable>" * 20,
            id="tables-in-tables",
        ),
    ],
)
def test_reading_a_long_run_takes_time_in_proportion(read, text: str) -> None:
    """Each went over the limit when a run was read again from each of its characters, or all the
    items for each of them, and takes about a second or less read once."""
    with cpu_limit(5):
        read(text)
