"""The account's "Keep new documents for 7 days by default" and the job page's retention line.

The setting is remembered on the account (`users.keep_week_default`) and only sets the starting
state of the upload form's 7-day box: each upload still decides, and the job page says, near the
top, when this document will be deleted, with the one-click way to keep it a week.
"""

from __future__ import annotations

import re

import pytest

from fixtures.web.support import ALICE, WebEnv, csrf_from, login
from readablestem.web.db import User, session_scope
from readablestem.web.routes.account import KEEP_ON


@pytest.fixture
def web(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        env.browser = client
        yield env


def keep_box(page: str) -> str:
    match = re.search(r'<input type="checkbox" id="keep"[^>]*>', page)
    assert match, "no 7-day box"
    return match.group(0)


def stored(env) -> bool:
    with session_scope(env.ctx.factory) as session:
        user = session.query(User).filter_by(email=ALICE).one()
        return user.keep_week_default


def save(env, on: bool):
    page = env.browser.get("/account").text
    data = {"csrf_token": csrf_from(page)}
    if on:
        data["keep_default"] = "on"
    return env.browser.post("/account/keep-default", data=data, follow_redirects=False)


def test_turning_it_on_ticks_the_box_and_is_remembered(web):
    response = save(web, on=True)
    assert response.status_code == 303 and response.headers["location"] == "/account"
    assert stored(web) is True
    assert KEEP_ON in web.browser.get("/account").text  # the notice, once
    app = web.browser.get("/app").text
    assert "checked" in keep_box(app)
    assert "Checked by your" in app and 'href="/account#account-keep"' in app
