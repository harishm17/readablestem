"""Patterns that read text a person or a model wrote stay linear on adversarial input (CodeQL
py/polynomial-redos): a long run that never completes a match must not take quadratic time."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pymupdf
import pytest

from readablestem.core.types import Element, Kind, Link
from readablestem.pipeline import assemble, equation_step, figure_details, text_words, validate
from readablestem.pipeline.math_canonical import latex_stream
from readablestem.pipeline.pdf_pages import page_facts
from readablestem.source import intake, report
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


def _edited(text: str) -> None:
    link = Link(start=0, end=2, kind="uri", href="https://example.org")
    paragraph = Element(
        id="p1-e0", kind=Kind.PARAGRAPH, page=0, bbox=(0, 0, 9, 9), order=0, text=text, links=[link]
    )
    text_words.remap_spans(text, text.replace("xx ", "xxx "), paragraph)


SOURCE = "\\documentclass{article}\\begin{document}"


@pytest.mark.parametrize(
    ("read", "text"),
    [
        pytest.param(validate.safe_latex_to_mathml, "x" + "~" * 1950 + "y", id="formula"),
        pytest.param(validate.check_latex, "\\not{" + " " * 4900 + "x", id="formula-command"),
        pytest.param(equation_step.read_latex, "```" + "a" * 60_000, id="formula-answer"),
        pytest.param(_edited, "xx " * 600, id="edited-text"),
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
    """Each took 10 s or more of processor time when a run was read again from each of its
    characters, and takes well under a second (a page about one) read once."""
    with cpu_limit(5):
        read(text)
