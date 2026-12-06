"""One allowance phrase: used, then total, then left, never "left of total"."""

from __future__ import annotations

from fixtures.web.support import ALICE, WebEnv, login
from readablestem.web.quota import PAGES_RULE


def test_the_account_page_prints_the_phrase_and_the_rule(tmp_path):
    env = WebEnv(tmp_path, per_user_daily_page_quota=150)
    with env.running() as client:
        env.allow(ALICE)
        login(client, ALICE)
        page = client.get("/account").text
    assert "0 of 150 pages used today, 150 left." in page
    assert PAGES_RULE in page
