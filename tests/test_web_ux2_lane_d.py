"""UX round 2, lane D: the public pages and the shared chrome.

What these pin: the offices page, its one-page summary and the privacy notice are written from
one list of data (so they cannot drift); every scrollable table region can be reached by
keyboard; the short summaries that lead the long pages; the comparison guide's decision list and
its LaTeX-source wording; sign-in consent; the short footers; and the style page's labels.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path

from fixtures.web.support import WebEnv
from readablestem.web import offices

ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "src/readablestem/web/templates"


class Plain(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in {"style", "script"}

    def handle_endtag(self, tag):
        self.skip -= tag in {"style", "script"}

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def get(tmp_path, path: str, **settings) -> str:
    env = WebEnv(tmp_path, **settings)
    with env.running() as client:
        response = client.get(path)
    assert response.status_code == 200, path
    return response.text


# ------------------------------------------------------------- one list of data


def test_the_model_companies_keeping_times_match_the_privacy_notices_wording():
    macro = (TEMPLATES / "_recipients.html").read_text(encoding="utf-8")
    assert "within\n    30 days" in macro or "within 30 days" in " ".join(macro.split())
    assert "30 days" in offices.COMPANY_KEEPS["Anthropic"]
    assert "API data policies" in offices.COMPANY_KEEPS["OpenAI"]


# ----------------------------------------------------- scrollable regions by keyboard


# Tables with a fixed layout that stack into blocks below 600px (app.css, `.doc-table`): they
# never overflow, so their box is not a scrollable region and takes no tab stop.
STACKED = {"_documents.html", "_batch_rows.html"}


def test_every_scrolling_table_box_in_the_templates_is_focusable_and_named():
    """axe `scrollable-region-focusable`: a `.table-scroll` needs tabindex="0" and a group or
    region role with a name, wherever it is written (templates, the showcase site)."""
    bad = []
    for root in (TEMPLATES, ROOT / "site/templates"):
        for path in sorted(root.glob("*.html")):
            if path.name in STACKED:
                continue
            for tag in re.findall(
                r'<div[^>]*class="[^"]*\btable-scroll\b[^"]*"[^>]*>',
                path.read_text(encoding="utf-8"),
            ):
                named = "aria-label=" in tag or "aria-labelledby=" in tag
                if not (
                    'tabindex="0"' in tag and re.search(r'role="(group|region)"', tag) and named
                ):
                    bad.append((path.name, tag))
    macro = (TEMPLATES / "_table_scroll.html").read_text(encoding="utf-8")
    assert 'tabindex="0"' in macro and 'role="group"' in macro and "aria-label" in macro
    assert not bad, bad
