"""Link previews: every page carries a description, Open Graph and Twitter card tags,
with absolute addresses when the site address is known."""

from __future__ import annotations

from fixtures.web.support import WebEnv


def test_error_pages_carry_no_page_address(tmp_path):
    # A 404 must not echo the requested address: it would make the 404 for someone else's
    # job differ from the 404 for a made-up one.
    with WebEnv(tmp_path).running() as client:
        html = client.get("/no-such-page").text
    assert 'rel="canonical"' not in html and 'property="og:url"' not in html
    assert 'property="og:title"' in html
