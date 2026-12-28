"""Calm error pages for 404, 500 and 503, whatever is broken behind them."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from fixtures.web.support import ALICE, WebEnv, csrf_from, login
from readablestem.web import deps
from readablestem.web.security import APP_CSP

SECRET = "postgresql://user:SECRET-PASSWORD@10.0.0.5/a11y"


@pytest.fixture
def env(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as client:
        env.browser = client
        yield env


def test_database_trouble_gives_a_static_503_page_without_the_error(env, caplog):
    error = OperationalError("SELECT 1", {}, Exception(SECRET))

    def fail():
        raise error

    env.app.add_api_route("/db-down", fail)
    caplog.set_level(logging.DEBUG)
    response = env.browser.get("/db-down")
    assert response.status_code == 503
    assert response.headers["retry-after"] == "30"
    assert "Not available right now" in response.text
    assert "Nothing is lost" in response.text
    assert 'href="/status"' in response.text and 'href="/"' in response.text
    assert "SECRET" not in response.text and "SECRET" not in caplog.text
    assert response.headers["content-security-policy"] == APP_CSP
    assert "database_unavailable" in caplog.text


def test_a_signed_in_page_still_answers_when_the_user_lookup_cannot(env, monkeypatch):
    """The usual error page looks the user up in the database; with it down that would
    fail again, so the 503 page must not."""
    env.allow(ALICE)
    login(env.browser, ALICE)

    def broken(factory):
        raise OperationalError("SELECT 1", {}, Exception(SECRET))

    monkeypatch.setattr(deps, "session_scope", broken)
    response = env.browser.get("/app")
    assert response.status_code == 503
    assert "Not available right now" in response.text and "SECRET" not in response.text


def test_a_wrong_address_is_drawn_once_and_each_visitor_gets_their_own_page(env, monkeypatch):
    """Scanners ask for thousands of addresses that do not exist. The page is drawn once for all
    of them, and never handed to somebody it was not drawn for."""
    env.allow(ALICE)
    drawn = []
    templates = env.app.state.ctx.templates
    draw = templates.TemplateResponse
    monkeypatch.setattr(
        templates, "TemplateResponse", lambda *a, **kw: drawn.append(1) or draw(*a, **kw)
    )
    stranger = TestClient(env.app)
    nobody = stranger.get("/wp-login.php")
    others = [stranger.get(path) for path in ("/a/b.php", "/.env", "/static/x.php")]
    assert [page.status_code for page in (nobody, *others)] == [404] * 4
    assert {page.text for page in others} == {nobody.text}
    assert len(drawn) == 1
    assert "A deleted course" in stranger.get("/courses.bak").text  # said for that part alone
    assert "not available at this address" in stranger.post("/robots.txt").text

    login(env.browser, ALICE)
    hers = env.browser.get("/wp-login.php")
    assert hers.status_code == 404 and ALICE in hers.text
    env.browser.post("/logout", data={"csrf_token": csrf_from(hers.text)}, follow_redirects=False)
    assert "You are signed out" in env.browser.get("/wp-login.php").text  # the waiting notice
    assert env.browser.get("/wp-login.php").text == stranger.get("/c.php").text == nobody.text


def test_an_error_in_the_outermost_layer_also_ends_a_switching_connection(tmp_path):
    """Starlette answers that error itself, outside every layer the app adds."""

    class Broken:
        def __init__(self, app):
            pass

        async def __call__(self, scope, receive, send):
            raise RuntimeError(SECRET)

    app = WebEnv(tmp_path).app
    app.add_middleware(Broken)
    client = TestClient(app, raise_server_exceptions=False)
    switching = client.get("/", headers={"Upgrade": "h2c"})
    assert switching.status_code == 500 and switching.headers["connection"] == "close"
    assert "connection" not in client.get("/").headers
