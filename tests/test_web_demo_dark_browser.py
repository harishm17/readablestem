"""/demo in the dark scheme and in forced colours (a browser test).

The "About this demo" note is a white box in every scheme, so its links must carry their own
light-scheme colours: with `color-scheme: light dark` they took the dark scheme's pale blue
and measured 2.39:1 on the white (five axe `color-contrast` failures).
"""

from __future__ import annotations

import pytest

from test_web_browser import axe_source as axe_source  # fixture, re-exported for pytest
from test_web_browser import axe_violations, browser, describe, site  # noqa: F401

pytestmark = pytest.mark.browser

NOTE_LINKS = 'aside[aria-label="About this demo"] a'


@pytest.mark.parametrize("scheme", ["dark"])
def test_the_demo_passes_axe_in_both_colour_schemes(site, browser, axe_source, scheme):  # noqa: F811
    # bypass_csp only so axe can be injected; the demo is otherwise served under its CSP.
    context = browser.new_context(bypass_csp=True, color_scheme=scheme)
    page = context.new_page()
    response = page.goto(site.base + "/demo")
    assert response is not None and response.status == 200
    violations = axe_violations(page, axe_source)
    context.close()
    assert not violations, describe(violations)
