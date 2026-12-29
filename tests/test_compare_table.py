"""The comparison guide's table (D4): four tools, and every cell that states a fact names its
source and the day it was read. A cell with no source says so in words (we have not run it, not
compared here, or a date line)."""

from __future__ import annotations

import re

import pytest

from fixtures.web.support import WebEnv


@pytest.fixture(scope="module")
def page(tmp_path_factory) -> str:
    env = WebEnv(tmp_path_factory.mktemp("compare"))
    with env.running() as anon:
        response = anon.get("/guides/readablestem-mathpix-latexml")
        assert response.status_code == 200
        return response.text


def cells(page: str) -> list[list[str]]:
    table = page.split('<table class="compare-table compare-wide">', 1)[1].split("</table>", 1)[0]
    body = table.split("<tbody>", 1)[1]
    return [re.findall(r"<td>(.*?)</td>", row, re.S) for row in body.split("<tr>")[1:]]


def test_no_cell_claims_conformance(page):
    text = " ".join(" ".join(row) for row in cells(page)).lower()
    for word in ("conforms", "compliant", "certified", "guarantee"):
        assert word not in text, word
