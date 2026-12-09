"""WF2. A dense set of worked solutions, and the review it leaves.

The file is the solutions to a problem set of MIT 18.02 (14 pages, about 600 equations).
No decision is made here. Its recorded answers no longer match what the conversion asks
(0.5.28), and a file kept out of the repository is never sent to record them again
(harness.OWED): it converts as when no model answers, and these tests read only what holds
then.
"""

from __future__ import annotations

import re

import harness
import pytest

pytestmark = pytest.mark.workflow


@pytest.fixture(scope="module")
def solutions(site: harness.ReplaySite) -> str:
    return site.convert("w_solutions_1802")


def test_the_document_page_does_not_say_every_check_passed_with_decisions_open(
    site: harness.ReplaySite, solutions: str
) -> None:
    said = harness.words(site.page(f"/jobs/{solutions}").xpath("//main")[0])
    assert site.job(solutions).open_decisions > 0
    assert not re.search(r"All \d+ checks passed", said)
