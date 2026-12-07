"""WF6. Handwriting and scans, uploaded with "Convert scanned or handwritten pages" ticked.

Three files: four pages of handwritten lecture notes with drawings (MIT 6.006), a slide
deck scanned to pictures of its pages, and the same deck with every second slide scanned.
No decision is made here.
"""

from __future__ import annotations

from collections import Counter

import harness
import pytest

pytestmark = pytest.mark.workflow


@pytest.fixture(scope="module")
def mixed(site: harness.ReplaySite) -> str:
    return site.convert("w_mixed_slides", image_pages=True)


def test_the_scan_box_says_what_ticking_it_costs(site: harness.ReplaySite) -> None:
    upload = site.page("/app").xpath("//main")[0]
    (box,) = upload.xpath('.//input[@name="image_pages"]')
    (hint,) = upload.xpath(f'.//*[@id="{box.get("aria-describedby")}"]')
    assert "$" in harness.words(hint)


def test_the_title_slide_is_read_once(site: harness.ReplaySite, mixed: str) -> None:
    student = site.student_file(mixed)
    headings = Counter(harness.words(h) for h in student.xpath("//h1|//h2|//h3"))
    (top,) = student.xpath("//h1")
    assert headings[harness.words(top)] == 1
