"""Page structure and accessibility basics that can be checked without a browser,
public page content, template hygiene (CSP-safe, wording) and the vendored htmx.

The axe-core checks in a real browser are in test_web_browser.py (marker: browser).
"""

from __future__ import annotations

import base64
import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from fixtures.web.support import ADMIN, ALICE, WebEnv, job_id_from, login, make_pdf, upload
from readablestem.web.security import VIEW_CSP

WEB = Path(__file__).resolve().parents[1] / "src" / "readablestem" / "web"
TEMPLATES = WEB / "templates"
DOCS = Path(__file__).resolve().parents[1] / "docs" / "web.md"


class Page(HTMLParser):
    """Collects what the checks below need from one HTML page."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.labels: set[str] = set()
        self.controls: list[tuple[str, str | None]] = []
        self.title = ""
        self._in_title = False
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        self.tags.append((tag, attributes))
        if tag == "label" and attributes.get("for"):
            self.labels.add(attributes["for"] or "")
        if tag in {"textarea", "select"} or (
            tag == "input" and attributes.get("type") not in {"hidden", "submit", "button"}
        ):
            self.controls.append((tag, attributes.get("id")))
        self._in_title = tag == "title"

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data

    def count(self, tag: str) -> int:
        return sum(1 for t, _ in self.tags if t == tag)


SIGN_IN_PAGES = {"/login", "/dev-login", "not_allowed"}


@pytest.fixture(scope="module")
def pages(tmp_path_factory) -> dict[str, str]:
    """Every kind of page, rendered once, as the user who can see it."""
    from readablestem.web.routes import pages as pages_module

    root = tmp_path_factory.mktemp("pages")
    env = WebEnv(root)
    out: dict[str, str] = {}
    # The committed demo is a converted document, not an app page: render /demo here as it
    # looks before a demo is built (the real file is checked in test_committed_demo_*).
    with pytest.MonkeyPatch.context() as mp, env.running() as anon:
        mp.setattr(pages_module, "DEMO_PAGE", root / "no-demo" / "index.html")
        for path in (
            "/",
            "/demo",
            "/privacy",
            "/terms",
            "/limits",
            "/status",
            "/login",
            "/dev-login",
            "/help",
            "/help/review",
            "/help/posting",
            "/help/latex",
        ):
            response = anon.get(path)
            assert response.status_code == 200, path
            out[path] = response.text
        out["404"] = anon.get("/missing").text
        out["not_allowed"] = login(env.client(), "stranger@example.org").text
        env.allow(ALICE)
        alice = env.client()
        login(alice, ALICE)
        queued = job_id_from(upload(alice, make_pdf(1)))
        out["/jobs/{id} queued"] = alice.get(f"/jobs/{queued}").text
        env.run_worker()
        out["/app"] = alice.get("/app").text
        out["/jobs/{id}"] = alice.get(f"/jobs/{queued}").text
        out["/jobs/{id}/review"] = alice.get(f"/jobs/{queued}/review").text
        admin = env.client()
        login(admin, ADMIN)
        out["/admin"] = admin.get("/admin").text
    return out


def test_every_page_has_the_shared_accessible_layout(pages):
    for name, html in pages.items():
        page = Page(html)
        assert page.count("main") == 1, name
        assert page.count("h1") == 1, name
        assert html.lstrip().startswith("<!doctype html>"), name
        assert '<html lang="en">' in html, name
        assert '<a class="skip-link" href="#main">Skip to main content</a>' in html, name
        assert '<main id="main"' in html, name
        assert page.count("header") == 1 and page.count("footer") == 1, name
        for link in (
            'href="/privacy"',
            'href="/terms"',
            'href="/limits"',
            'href="/status"',
        ):
            assert link in html, (name, link)
        # The help pages are in every footer except the sign-in pages' one-task footer.
        if name not in SIGN_IN_PAGES:
            assert 'href="/help"' in html, name
        # The licence sentence is on the Terms page; every footer has a plain link to it.
        assert "offered under AGPL-3.0 terms" not in html or name == "/terms", name
        assert 'href="/terms#open-source">Open source</a>' in html, name
        # The short footers (signed-in pages, sign-in) keep the trust links and "Open source";
        # the source-code and accessibility-office links are in the full footer and the header.
        if "site-footer-compact" not in html:
            assert 'href="https://github.com/harishm17/readablestem">Source code</a>' in html, name
            assert 'href="/for-accessibility-offices">For accessibility offices</a>' in html, name


def test_every_form_control_has_a_label(pages):
    for name, html in pages.items():
        page = Page(html)
        for tag, control_id in page.controls:
            assert control_id, (name, tag)
            assert control_id in page.labels, (name, tag, control_id)


def test_page_titles_are_unique(pages):
    titles = {name: Page(html).title.strip() for name, html in pages.items()}
    distinct = {t for name, t in titles.items() if name != "/jobs/{id} queued"}
    assert len(distinct) == len(titles) - 1, titles
    assert all(t.endswith("| ReadableSTEM") for t in titles.values())


def test_privacy_and_terms_describe_real_behaviour(pages):
    for path in ("/privacy", "/terms"):
        assert "Draft" not in pages[path] and "draft-note" not in pages[path]
        assert "help@example.org" in pages[path]
    privacy = " ".join(pages["/privacy"].split())
    assert "deleted automatically <strong>24 hours</strong> after you last worked on it" in privacy
    assert "<strong>7 days</strong>" in privacy and "<strong>30 days</strong>" in privacy
    assert "can be made the default for new uploads in" in privacy
    assert "does not keep it longer" in privacy  # sharing does not extend the owner clock
    assert "We do not use your uploads to train models, sell them or share them" in privacy
    assert "beta built and maintained by Harish Manoharan" in privacy
    assert "an individual developer" not in privacy and "not a company" not in privacy
    assert "student records" in privacy
    assert "never contain document text" in privacy
    terms = " ".join(pages["/terms"].split())
    assert "student records" in terms and "assists" in terms
    assert "beta built and maintained by Harish Manoharan" in terms
    assert "an individual developer" not in terms and "not a company" not in terms
    assert "governed by the law of the State of Texas, USA" in terms
    assert "does not certify" in terms


def test_launch_check_reports_no_unfinished_public_copy(capsys):
    from readablestem.cli.main import main
    from readablestem.ops.launch import launch_blockers

    assert launch_blockers() == []
    assert main(["ops", "launch-check"]) == 0
    assert "launch_blockers=0" in capsys.readouterr().out


def test_demo_file_is_served_sandboxed(tmp_path, monkeypatch):
    from readablestem.web.routes import pages as pages_module

    demo = tmp_path / "index.html"
    demo.write_text("<!doctype html><title>demo</title><p style='color:red'>maths</p>")
    monkeypatch.setattr(pages_module, "DEMO_PAGE", demo)
    env = WebEnv(tmp_path)
    with env.running() as client:
        response = client.get("/demo")
    assert response.status_code == 200 and "maths" in response.text
    assert response.headers["content-security-policy"] == VIEW_CSP


def test_a_production_server_does_not_answer_builder_pages_or_serve_stored_data(tmp_path):
    """F-180, F-187: /style and the dev sign-in are 404 in production, and the demo's files
    are reachable only through their routes, never under /static."""
    from fastapi.testclient import TestClient

    from fixtures.web.support import make_settings
    from readablestem.web import dev_only
    from readablestem.web.app import create_app

    with WebEnv(tmp_path / "dev").running() as dev:
        assert dev.get("/style").status_code == 200  # the screenshot and axe checks use it

    settings = make_settings(
        tmp_path,
        env="prod",
        dev_login_enabled=False,
        database_url="postgresql+psycopg://u:p@127.0.0.1:1/never",
        base_url="https://beta.example.org",
        session_secret="s" * 40,
        google_client_id="client-id",
        google_client_secret="client-secret",
        anthropic_api_key="sk-test",
    )
    stored = sorted(p.name for p in (WEB / "demo").iterdir())
    assert stored, "the demo folder holds the stored demo"
    # No lifespan: nothing here connects to the database.
    client = TestClient(create_app(settings), follow_redirects=False)
    for path in dev_only.DEV_PATHS:
        assert client.get(path).status_code == 404, path
    for name in stored:
        for path in (f"/static/demo/{name}", f"/static/{name}"):
            assert client.get(path).status_code == 404, path
    demo = client.get("/demo")
    assert demo.status_code == 200 and demo.headers["content-security-policy"] == VIEW_CSP
    assert client.get("/demo/source.pdf").headers["content-type"] == "application/pdf"


# --------------------------------------------------------------------------- templates


def template_files() -> list[Path]:
    return sorted(TEMPLATES.glob("*.html"))


def test_templates_have_no_inline_script_or_style():
    for path in template_files():
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\sstyle\s*=", text), path.name
        assert "<style" not in text, path.name
        assert not re.search(r"\son[a-z]+\s*=", text), path.name
        assert "javascript:" not in text, path.name
        for match in re.finditer(r"<script\b([^>]*)>", text, re.I):
            assert "src=" in match.group(1), path.name


def test_no_compliance_claims_anywhere_in_the_web_package_or_docs():
    banned = re.compile(r"\b(" + "compl" + r"iant|ensures? compl" + r"iance)\b", re.IGNORECASE)
    files = [*template_files(), *WEB.rglob("*.py"), *WEB.rglob("*.md"), DOCS]
    for path in files:
        if path.exists():
            assert not banned.search(path.read_text(encoding="utf-8")), path


def test_vendored_htmx_matches_its_pinned_hashes():
    vendor = WEB / "static" / "vendor"
    data = (vendor / "htmx-2.0.11.min.js").read_bytes()
    readme = (vendor / "README.md").read_text(encoding="utf-8")
    assert hashlib.sha256(data).hexdigest() in readme
    sri = "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()
    base = (TEMPLATES / "base.html").read_text(encoding="utf-8")
    assert f'src="/static/vendor/htmx-2.0.11.min.js" integrity="{sri}"' in base
    assert sri in readme


# Tables with a fixed layout that stack into blocks below 600px (app.css, `.doc-table`): they
# never overflow, so their box is not a scrollable region and takes no tab stop.
STACKED = {"_documents.html", "_batch_rows.html"}


def test_every_scrolling_table_box_in_the_templates_is_focusable_and_named():
    """axe `scrollable-region-focusable`: a `.table-scroll` needs tabindex="0" and a group or
    region role with a name, wherever it is written (templates, the showcase site)."""
    bad = []
    for root in (TEMPLATES, WEB.parents[2] / "site/templates"):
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
