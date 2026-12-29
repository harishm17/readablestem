"""Where a redirect points is decided by the server's own rows, never by what the request
carried (CodeQL `py/url-redirection`): the id in a Location is the owned job's, and a view,
filter or item the form names can choose among the fixed destinations but is not copied
into the address."""

from __future__ import annotations

from urllib.parse import urlsplit

import pytest

from fixtures.web.support import token
from test_web_edits_record_exports import review as review  # fixture, re-exported for pytest
from test_web_edits_record_exports import version

EQUATION = "p1-e2"
CRAFTED = "//evil.example/\\evil?x=1#y"


def where(response) -> str:
    assert response.status_code == 303, response.text[:200]
    return response.headers["location"]


def on_site(location: str, job_id: str) -> None:
    """A path on this site, inside the job's own pages: no scheme, no host."""
    parts = urlsplit(location)
    assert not parts.scheme and not parts.netloc
    assert location.startswith(f"/jobs/{job_id}")
    assert "evil" not in location


def form(env, **fields) -> dict[str, str]:
    return {"csrf_token": token(env.browser, f"/jobs/{env.job_id}/review")} | fields


@pytest.mark.parametrize("view", ["list", CRAFTED])
def test_a_decision_redirects_inside_the_job_whatever_the_form_says(review, view):
    response = review.browser.post(
        f"/jobs/{review.job_id}/review/{EQUATION}",
        data=form(review, action="accept", view=view, flt=CRAFTED),
    )
    on_site(where(response), review.job_id)


def test_undo_with_a_crafted_view_goes_to_the_jobs_review(review):
    decided = review.browser.post(
        f"/jobs/{review.job_id}/review/{EQUATION}",
        data=form(review, action="accept", view="list"),
    )
    assert decided.status_code == 303
    for view in ("list", "split", CRAFTED):
        data = form(review, view=view, flt=CRAFTED, version=version(review))
        on_site(where(review.browser.post(f"/jobs/{review.job_id}/undo", data=data)), review.job_id)
    stale = form(review, view=CRAFTED, flt=CRAFTED, version="0")
    on_site(where(review.browser.post(f"/jobs/{review.job_id}/undo", data=stale)), review.job_id)
