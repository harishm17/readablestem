"""What is sent to a model, stated from one list (`web.recipients.sent_material`).

An honesty claim, so the words are checked as a visitor reads them: each setting that sends a
kind of material, turned on alone, adds it to the privacy notice, and turns the short lines on the
offices page and its summary to whole pages when it sends whole pages. A production start is
refused while a sending setting is on that the notice does not state with the day it was first
stated.
"""

from __future__ import annotations

import dataclasses
import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from fixtures.web.support import WebEnv, make_settings
from readablestem.config import ConfigError
from readablestem.ops import launch
from readablestem.web import offices, recipients
from readablestem.web.dates import format_day
from readablestem.web.recipients import MATERIALS, html_text

# Each test turns on the sending it is about: the page reader is on unless it is turned off.
NO_READER = {
    "feature_page_reader": False,
    "page_reader_scans": False,
    "page_reader_typed_pages": False,
}
PROD = {
    "env": "prod",
    "dev_login_enabled": False,
    "database_url": "postgresql+psycopg://u:p@127.0.0.1:1/never",
    "base_url": "https://beta.example.org",
    "session_secret": "s" * 40,
    "google_client_id": "client-id",
    "google_client_secret": "client-secret",
    "openai_api_key": "sk-test",
    "anthropic_api_key": "sk-ant-test",
}


def places(env: WebEnv) -> dict[str, str]:
    """The pages that say what is sent, as text."""
    with env.running() as client:
        pages = {
            "privacy": client.get("/privacy").text,
            "offices": client.get(offices.PAGE_PATH).text,
            "summary": client.get(offices.SUMMARY_PATH).text,
        }
    return {name: html_text(page) for name, page in pages.items()}


@pytest.mark.parametrize(
    "switch", ["feature_page_reader", "page_reader_typed_pages", "feature_image_pages"]
)
def test_each_sending_setting_adds_what_it_sends_to_the_pages_that_say_so(tmp_path, switch):
    off = {"model_provider": "anthropic", **NO_READER}
    base_env = WebEnv(tmp_path / "base", **off)
    on_env = WebEnv(tmp_path / "on", **{**off, switch: True})
    base, on = places(base_env), places(on_env)
    row = next(m for m in recipients.sent_material(on_env.settings) if switch in m.switches)
    # A row stated as coming is on the privacy page before it is on, with its start day.
    coming = {m.key for m in recipients.coming_material(base_env.settings)}
    assert row.what in on["privacy"]
    assert (row.what in base["privacy"]) == (row.key in coming)
    for name, text in on.items():
        assert "never the whole PDF" not in text, name
    if row.whole_pages:
        for name in ("offices", "summary"):
            assert "Pictures of the pages with their text" in on[name], name


def test_every_page_being_sent_is_announced_first_and_then_stands_alone(tmp_path, monkeypatch):
    """The three states of the row for every typed page: not named; named as coming, with the
    day it may start, beside what is sent today; on, with no other row still saying that only
    some typed pages are sent, and the day each kind was first named still listed."""
    rows = {m.key: m for m in MATERIALS}
    whole, maths, order = (
        rows[key].what for key in ("page_reader_typed", "page_reader", "reading_order")
    )
    today = datetime.now(UTC).date()
    start = today + timedelta(days=2)

    def privacy(name: str, **kw: Any) -> str:
        on = {**NO_READER, "feature_page_reader": True, **kw}
        env = WebEnv(tmp_path / name, model_provider="anthropic", **on)
        with env.running() as client:
            return html_text(client.get("/privacy").text)

    dated(monkeypatch, "page_reader_typed", today + timedelta(days=1), starts=start)
    before = privacy("before")
    assert whole not in before and maths in before and order in before
    dated(monkeypatch, "page_reader_typed", today, starts=start)
    announced = privacy("announced")
    assert whole in announced and maths in announced and order in announced
    assert f"Not before {format_day(start)} (UTC), and not sent yet" in announced
    on = privacy("on", page_reader_typed_pages=True)
    assert whole in on and maths not in on and order not in on
    assert f"Not before {format_day(start)}" not in on
    assert f"{rows['page_reader'].label}: {rows['page_reader'].stated_text}" in on


# ------------------------------------------------------------------ the production gate


def prod(tmp_path, **kw):
    return make_settings(tmp_path, **{**PROD, **kw})


def dated(monkeypatch, key: str, stated: date | None, **more: Any) -> None:
    rows = tuple(
        dataclasses.replace(m, stated=stated, **more) if m.key == key else m for m in MATERIALS
    )
    monkeypatch.setattr(recipients, "MATERIALS", rows)


def silent_page(tmp_path, monkeypatch) -> None:
    """The real templates, with the privacy page's list of what is sent taken out."""
    folder = tmp_path / "templates"
    shutil.copytree(launch.TEMPLATES_DIR, folder)
    page = folder / "privacy.html"
    text = page.read_text(encoding="utf-8")
    page.write_text(text.replace("{{ m.what }} {{ m.stored }}", ""), encoding="utf-8")
    monkeypatch.setattr(launch, "TEMPLATES_DIR", folder)


@pytest.mark.parametrize(
    "case,match",
    [
        ("no sentence", "always on sends pictures of tables but the privacy notice does not"),
        ("no date", "PAGE_READER_TYPED_PAGES sends .* has no date it was first stated"),
    ],
)
def test_production_refuses_a_sending_setting_the_pages_do_not_state(
    tmp_path, monkeypatch, case, match
):
    # The shipped settings start: every row they turn on is stated and dated. A release is built
    # before the day its new row starts, so that day counts as come here.
    today = datetime.now(UTC).date()
    for m in MATERIALS:
        if m.starts and m.starts > today:
            dated(monkeypatch, m.key, m.stated, starts=today)
    profile = prod(tmp_path, daily_spend_cap_usd=5, contact_email="a@b.c")
    profile.production_profile().check_production()
    settings = prod(tmp_path)
    if case == "no sentence":
        silent_page(tmp_path, monkeypatch)
    elif case == "no date":
        dated(monkeypatch, "page_reader_typed", None)
        settings = prod(tmp_path, page_reader_typed_pages=True)
    with pytest.raises(ConfigError, match=f"production start refused: .*{match}"):
        settings.check_production()
    assert any(match.split(" ")[0] in item for item in launch.launch_blockers(settings=settings))


def test_production_refuses_a_storage_statement_that_does_not_match_its_setting(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(offices, "BACKUP_DAYS", 9)  # backups kept longer than the page says
    with pytest.raises(ConfigError, match="does not say 'kept for about 9 days'"):
        prod(tmp_path).check_production()


ROOT = Path(__file__).resolve().parents[1]


SWITCHES = [s for m in MATERIALS for s in m.switches]


def test_the_vendor_sheet_and_security_doc_name_every_sending_setting():
    for doc in ("docs/vendor-information.md", "docs/security.md"):
        text = (ROOT / doc).read_text(encoding="utf-8")
        for switch in SWITCHES:
            assert switch.upper() in text, (doc, switch)
        assert "never the whole PDF" not in text, doc
