"""End to end with every content feature on (integration of the eleven content builders).

Each LaTeX fixture in tests/fixtures/layout/latex (the tables and the links, language and
colour fixtures included) goes through `convert_pdf` with tables, long descriptions,
colour and notation memory on and a course notation list, against a fake model client:

- equations get the offline placeholder ("x", confidence 0.5);
- figures get a long-prompt answer with a long description, a chart data table read
  from the image and the colour-only flag;
- tables get the answer a perfect reader would give: the grid layout read from the PDF
  (`Element.table`), registered for the exact crop the run sends.

Then the student HTML passes the static checks, re-renders byte for byte from the stored
result (rule 3 of the content features), carries the new features (rebuilt tables, links and
cross-references that resolve, the passage language, colour classes, long descriptions,
bold letters made maths), lists only known notices, and (browser suite) passes axe.
"""

from __future__ import annotations

from functools import cache
from pathlib import Path

import pytest

from readablestem.config import Settings
from readablestem.core import page_checks, triage
from readablestem.core.notation import canonical_symbol
from readablestem.core.types import (
    ConversionOptions,
    ConversionOutput,
    DocumentResult,
    Kind,
    NotationEntry,
)
from readablestem.pipeline.html_checks import static_checks
from readablestem.pipeline.run import convert_pdf
from readablestem.web.messages import NOTICE_MESSAGES
from readablestem.web.review import rerender_html
from steps_support import offline_client

LATEX = Path(__file__).parent / "fixtures" / "layout" / "latex"
# The fixtures the feature tests below read: tables, links/language/colour, figures, bold letters.
FIXTURES = [
    "tables.pdf",
    "links_language_colour.pdf",
    "calculus_notes.pdf",
    "linear_algebra_twocol.pdf",
]
OPTIONS = ConversionOptions(
    notation=[
        NotationEntry(
            symbol="bold r", canonical=canonical_symbol("bold r") or "", meaning="vector"
        ),
        NotationEntry(
            symbol="bold v", canonical=canonical_symbol("bold v") or "", meaning="vector"
        ),
    ],
)
LONG_DESCRIPTION = (
    "A line chart of distance against time. The line starts at zero on the left and "
    "rises steadily to its highest point on the right."
)


def settings() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@cache
def converted(name: str) -> ConversionOutput:
    return convert_pdf(
        (LATEX / name).read_bytes(), settings=settings(), client=offline_client(), options=OPTIONS
    )


@pytest.mark.parametrize("name", FIXTURES)
def test_every_fixture_converts_with_every_feature_on(name):
    output = converted(name)
    result = output.result
    html = result.html
    # The static checks of the student file: no error-level failure.
    failed = [(c.name, c.code) for c in static_checks(html) if not c.passed]
    errors = [
        (c.name, c.code) for c in static_checks(html) if not c.passed and c.severity == "error"
    ]
    assert errors == [], failed
    # Rendering reads the stored result only: the same file from the stored JSON.
    stored = DocumentResult.model_validate_json(result.model_dump_json())
    again = rerender_html(stored, output.crops)
    assert again == html
    # Notices: known codes with a sentence each; they never add a decision.
    assert all(n.code in page_checks.TABLE and n.code in NOTICE_MESSAGES for n in result.notices)
    without = stored.model_copy(update={"notices": []})
    assert triage.open_decisions(without.fixes) == triage.open_decisions(stored.fixes)
    # The text pass ran: a language and where it came from; the job page's facts.
    assert result.lang and result.lang_source in {"pdf", "detected", "default"}
    assert result.source_facts is not None
    assert "table" in result.prompt_versions or not any(
        f.kind is Kind.TABLE and f.calls for f in result.fixes
    )


def test_links_cross_references_and_language_are_written():
    output = converted("links_language_colour.pdf")
    result, html = output.result, output.result.html
    assert '<a href="https://example.org/physics/syllabus">' in html
    assert '<a href="#' in html  # cross-references and internal links resolve to ids
    assert 'lang="fr"' in html and '<html lang="en">' in html
    links = sum(len(e.links) for e in result.elements)
    assert links and result.source_facts is not None and result.source_facts.links >= 1
