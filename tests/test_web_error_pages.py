"""Calm error pages for 404, 500 and 503, whatever is broken behind them."""

from __future__ import annotations

import logging
import shutil

import jinja2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from fixtures.web.support import ALICE, WebEnv, csrf_from, login, make_settings
from readablestem.cli.main import main
from readablestem.web import app as web_app
from readablestem.web import deps, warm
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


def test_a_served_app_uses_the_templates_of_the_image_and_starts_with_a_broken_one(
    tmp_path, monkeypatch
):
    """Three of the image's files are lost, cut short or of an older text, and the folder cannot be
    written. Only those three are compiled, all before the first visitor, and the one that no
    longer compiles costs its own page and no other."""
    templates, compiled, made = tmp_path / "templates", tmp_path / "compiled", []
    shutil.copytree(web_app.TEMPLATES_DIR, templates)
    monkeypatch.setattr(web_app, "TEMPLATES_DIR", templates)
    monkeypatch.setattr(web_app, "get_settings", lambda: make_settings(tmp_path))
    monkeypatch.setattr(warm, "COMPILED_DIR", compiled)
    assert main(["ops", "page-templates"]) == 0
    # written by root in the image build, read by the app user
    assert all(file.stat().st_mode & 0o004 for file in compiled.iterdir())

    cache = warm.CompiledTemplates()
    lost, cut = (
        compiled / (cache.pattern % cache.get_cache_key(name, str(templates / name)))
        for name in ("landing.html", "login.html")
    )
    lost.unlink()
    cut.write_bytes(cut.read_bytes()[:30])
    (templates / "limits.html").write_text("{% if %}")
    compiled.chmod(0o500)
    compile_one = jinja2.Environment.compile

    def compiling(self, source, name=None, *args, **kwargs):
        made.append(name)
        return compile_one(self, source, name, *args, **kwargs)

    monkeypatch.setattr(jinja2.Environment, "compile", compiling)
    app = web_app.served_app()
    assert sorted(made) == ["landing.html", "limits.html", "login.html"]
    with TestClient(app, raise_server_exceptions=False) as visitor:
        answers = [visitor.get(path).status_code for path in ("/", "/login", "/privacy", "/limits")]
    assert answers == [200, 200, 200, 500]
    assert sorted(made) == ["landing.html", "limits.html", "limits.html", "login.html"]
