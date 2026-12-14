"""The navigation (skip link, contents list, page markers, footnote links) in the Canvas and
Common Cartridge exports, and when an LMS removes more than Canvas does.

Canvas keeps `nav`, `hr`, `role`, `aria-label`, `id` and relative `#` links (the allowlist
in tests/fixtures/canvas), so the contents list, the markers and the note links survive a
pasted page. It removes `<main>` and `tabindex`: the skip link would jump to a landmark that
is gone, so the paste version leaves it out. Moodle's purifier and others may remove roles
and labels; the page numbers and links are then still visible text.
"""

from __future__ import annotations

import io
import re
import zipfile

import pytest

import canvas_sanitizer as cs
from _cartridge_check import check_cartridge
from readablestem.core.types import Kind, Link
from readablestem.pipeline import export_cartridge as cc
from readablestem.pipeline.export_canvas import build_zip, export_canvas
from test_assemble_navigation import block, heading, numbered, render

FOLDER = "doc-3f9a2b"
COURSE = "12345"


def document() -> str:
    pairs = numbered(
        [
            heading(0, "Motion", 1),
            heading(1, "Speed", 2),
            block(2, Kind.PARAGRAPH, "Light travels fast.1 It is a constant.", page=1,
                  links=[Link(start=19, end=20, kind="internal", target_id="p2-e3")]),
            block(3, Kind.PARAGRAPH, "1 In a vacuum.", page=1),
            heading(4, "Velocity", 2, page=2),
            block(5, Kind.PARAGRAPH, "Last page text.", page=2),
        ]
    )  # fmt: skip
    return render(pairs, footnote_ids=["p2-e3"], page_labels={1: "12", 2: "13"})


@pytest.fixture(scope="module")
def html() -> str:
    return document()


@pytest.fixture(scope="module")
def export(html):
    return export_canvas(html, title="Doc", folder=FOLDER, course_number=COURSE)


def link_targets_exist(markup: str) -> None:
    ids = set(re.findall(r'\bid="([^"]+)"', markup))
    for target in re.findall(r'href="#([^"]+)"', markup):
        assert target in ids, target


def test_the_file_in_the_zip_keeps_all_of_it_and_adds_no_tab_stop(export):
    page = export.index_html
    # the skip link lands on the notice the page opens with; it and the h1 take focus from a
    # link and are not tab stops
    assert re.search(r'class="skip-link[^>]*href="#checked-notice"', page)
    assert re.findall(r'<h1 [^>]*tabindex="-1"', page) == ['<h1 id="p1-e0" tabindex="-1"']
    assert re.findall(r'tabindex="[^"]*"', page) == ['tabindex="-1"'] * 2
    assert export.notes.scroll_boxes == 0
    link_targets_exist(page)
    assert re.findall(r'aria-label="(P[^"]+)"', page) == ["PDF page 1", "Page 12", "Page 13"]


def test_canvas_loses_nothing_of_the_navigation_in_the_page_to_paste(export):
    page = export.page_html or ""
    before = cs.serialize(cs.parse(page), canonical=True)
    after = cs.serialize(cs.sanitize(cs.parse(page)), canonical=True)
    assert after == before
    kept = cs.sanitize(cs.parse(page))
    assert [h.attrs["role"] for h in kept.find_all("hr")] == ["doc-pagebreak"] * 3
    assert len(kept.find_all("nav")) == 1


def test_the_zip_and_the_cartridge_carry_it(export):
    names = zipfile.ZipFile(io.BytesIO(build_zip(export))).namelist()
    assert names[:3] == ["index.html", "canvas-page.html", "README.txt"]
    data = cc.build_cartridge(export)
    assert check_cartridge(data) == []
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        page = archive.read(f"web_resources/{FOLDER}/index.html").decode()
    # the same page, its note saying what this file is
    assert page == cc.with_medium(export.index_html, "Common Cartridge")
    link_targets_exist(page)
