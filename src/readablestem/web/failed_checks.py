"""The failed structure checks of a finished file, as the job page and the review record list
them.

A check of the output HTML says what is wrong somewhere in the file. For the one fault a person
can act on, a data table with no header cell, the file's own tables say which one it is and why:
the page prints no headers (`none_printed`: worth a look), or the page may print them and none
was marked (`no_headers`: must be fixed). A table a person has decided is said as checked.
"""

from __future__ import annotations

from dataclasses import dataclass

from readablestem.core.types import DocumentResult, Fix, Kind
from readablestem.pipeline.assemble_tables import rebuilt_grid
from readablestem.pipeline.notices import TABLE_HEADER_CARRIED
from readablestem.web import strings
from readablestem.web.messages import explain_check, severity_label

MUST_BE_FIXED = "Must be fixed"
CHECKED = "Checked by a person"


@dataclass(frozen=True)
class CheckLine:
    """One failed check. `ask` is what to do about it, said above the download with `hint`
    under it; empty when there is nothing left to do. `item` is the element it is about."""

    text: str
    code: str  # "name: code"
    severity: str
    ask: str = ""
    hint: str = ""
    item: str = ""


def _without_headers(result: DocumentResult) -> list[Fix]:
    """The data tables written in the file with no header cell."""
    carried = {n.element_id for n in result.notices if n.code == TABLE_HEADER_CARRIED}
    found = []
    for fix in result.fixes:
        if fix.kind is Kind.TABLE and fix.element_id not in carried:
            grid = rebuilt_grid(fix)
            if grid is not None and not any(cell.header for cell in grid.cells):
                found.append(fix)
    return found


def _table_line(fix: Fix, name: str, code: str) -> CheckLine:
    if fix.decided_by_reviewer:
        return CheckLine(f"{name} has no headers.", code, CHECKED)
    if any(c.code == "none_printed" for c in fix.failed_checks):
        return CheckLine(
            f"{name} has no headers marked, because its page shows none.",
            code,
            strings.WORTH_A_LOOK,
            ask=f"Check {name}",
            hint="Its page shows no headers, so none are marked.",
            item=fix.element_id,
        )
    return CheckLine(
        f"{name} has no headers marked, so screen readers cannot say what its values mean.",
        code,
        MUST_BE_FIXED,
        ask=f"Mark the headers of {name}",
        hint="Must be fixed: without them, screen readers cannot say what its values mean.",
        item=fix.element_id,
    )


def lines(result: DocumentResult, *, paged: bool) -> list[CheckLine]:
    """Every failed check, those that must be fixed first. `paged`: the original has pages (a
    LaTeX or Word file has none to name)."""
    from readablestem.web.review import item_labels  # it imports this package's messages

    found: list[CheckLine] = []
    for check in result.html_checks:
        if check.passed:
            continue
        explained = explain_check(check)
        tables = _without_headers(result) if check.code == "table_no_headers" else []
        if tables:
            labels = item_labels(result)
            pages = {e.id: e.page + 1 for e in result.elements}
            for fix in tables:
                name = labels.get(fix.element_id, "a table")
                if paged and fix.element_id in pages:
                    name = f"{name} on page {pages[fix.element_id]}"
                found.append(_table_line(fix, name, explained.code))
            continue
        must = check.severity == "error"
        found.append(
            CheckLine(
                explained.text,
                explained.code,
                severity_label(check),
                ask="See the structure check that failed" if must else "",
                hint=explained.text if must else "",
            )
        )
    return sorted(found, key=lambda line: line.severity != MUST_BE_FIXED)
