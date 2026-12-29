"""Text the pipeline holds and the finished page lacks is a decision for a person."""

from pathlib import Path

import pytest

from readablestem.config import Settings
from readablestem.core.types import Element, Fix, Kind, Status, TableCell, TableFix, TableGrid
from readablestem.pipeline import assemble, output_audit
from readablestem.pipeline.run import CONSERVATION_CHECK, convert_pdf
from steps_support import offline_client, reader_client

FIXTURES = Path(__file__).parent / "fixtures"
TWO_COLUMNS = FIXTURES / "layout" / "two_column.pdf"


@pytest.mark.parametrize(
    ("page", "kind"),
    [
        ("<p>Uniform motion has a constant velocity.</p>", Kind.PARAGRAPH),
        ("<table><caption>Table 1 Speeds</caption><tr><td>5</td></tr></table>", Kind.TABLE),
    ],
    ids=["paragraph", "table"],
)
def test_an_element_whose_words_the_page_lacks_is_a_required_decision(monkeypatch, page, kind):
    # A rendering fault drops the words of one element the check holds, whatever its kind:
    # its accepted fix (or none) becomes a required decision, with its notice.
    def convert():
        settings = Settings(_env_file=None)  # type: ignore[call-arg]
        return convert_pdf(TWO_COLUMNS.read_bytes(), settings=settings, client=reader_client(page))

    element = next(e for e in convert().result.elements if e.kind is kind)
    monkeypatch.setattr(
        output_audit, "text_off_page", lambda page, words: [i for i in words if i == element.id]
    )

    result = convert()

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
        settings=Settings(_env_file=None),  # type: ignore[call-arg]
        client=offline_client(),
    )

    assert output.result.html
    assert output.facts is not None
    skipped = [f for f in output.facts.shadow if f.step == CONSERVATION_CHECK]
    assert [(f.outcome, f.error) for f in skipped] == [("failed", "RuntimeError")]
    assert not any(n.code == "text_not_on_page" for n in output.result.notices)
