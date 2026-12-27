"""`GET /jobs/{id}/listen` and `GET /demo/listen`: who can open the listening transcript, what it
says, that LaTeX never reaches it, and that it is not in the file students download."""

from __future__ import annotations

import base64
import json
import re
from html import unescape

import pytest

from fixtures.web.support import (
    ALICE,
    BOB,
    WebEnv,
    as_current,
    job_id_from,
    login,
    make_pdf,
    upload,
)
from readablestem.ops import retention
from readablestem.pipeline.figure_images import img_html
from readablestem.web import listen
from readablestem.web.db import Job, session_scope
from readablestem.web.page_images import RenderCache
from test_assemble_figures import png
from test_job_shares import _settled, give

CAROL = "carol@example.org"

# A wide chart, which the student page has scaled down, and a scanned page: a photo, a JPEG there.
CROPS = {"p1-e4": png(2000, 20), "p1-e5": png(60, 60, noise=True)}

HTML = as_current(
    '<!doctype html><html lang="en"><head><title>Kinematics notes</title></head><body><main>'
    "<h1>Kinematics</h1><p>The speed is "
    '<math id="p1-e2"><mi>v</mi><mo>=</mo><mi>d</mi><mo>/</mo><mi>t</mi></math>.</p>'
    '<div class="equation" id="p1-e3"><math display="block"><mi>x</mi>'
    "<mo>+</mo><mn>1</mn></math></div>"
    f'<figure id="p1-e4">{img_html(CROPS["p1-e4"], "A rising line.", "", "chart")}</figure>'
    '<div class="image-page-note" role="note" id="p1-e5"><details><summary>Show the page</summary>'
    f"{img_html(CROPS['p1-e5'], 'The original page.', '', 'photo')}</details></div>"
    "</main></body></html>"
)


def pictures(client, listen_page: str, student_page: str) -> int:
    """How many pictures a Listen page names. It carries none of them (they would hold Play
    back), and each loads for the person who has the page, as the student page has it: not the
    full-size crop it was made from."""
    assert "data:image" not in listen_page
    named = [unescape(src) for src in re.findall(r'<img src="([^"]*)"', listen_page)]
    loaded = [client.get(src) for src in named]
    assert [(200, r.headers["content-type"], r.content) for r in loaded] == [
        (200, mime, base64.b64decode(data))
        for mime, data in re.findall(r'<img src="data:([^;]+);base64,([^"]*)"', student_page)
    ]
    return len(named)


@pytest.fixture
def site(tmp_path):
    env = WebEnv(tmp_path)
    with env.running() as owner:
        for email in (ALICE, BOB, CAROL):
            env.allow(email)
        login(owner, ALICE)
        viewer, stranger = env.client(), env.client()
        login(viewer, CAROL)
        login(stranger, BOB)
        env.owner, env.viewer, env.stranger = owner, viewer, stranger
        env.job_id = job_id_from(upload(owner, make_pdf(1)))
        env.converter.output.crops.update(CROPS)
        _settled(env)  # nothing left to decide: a reader is never read a draft
        assert env.run_worker() == env.job_id
        with session_scope(env.ctx.factory) as session:
            job = session.get(Job, env.job_id)
            job.html = HTML
            job.html_stale = False

        env.who = {"owner": owner}
        assert give(env, CAROL, "view").status_code in {200, 303}
        yield env
        viewer.close()
        stranger.close()


def test_the_owner_hears_the_converted_page(site):
    with session_scope(site.ctx.factory) as session:  # p1-e2 was read by rules since replaced
        job = session.get(Job, site.job_id)
        stored = json.loads(json.dumps(job.result_json))
        stored["fixes"][1]["equation"]["speech_version"] = 0
        job.result_json = stored
    response = site.owner.get(f"/jobs/{site.job_id}/listen")
    assert response.status_code == 200
    body = response.text
    assert "<h1>Listen as a student</h1>" in body
    # F-371: the tab says which document it is (the name every page uses), then "Listen".
    name = re.search(r'<p class="listen-doc"><strong>(.+?)</strong>', body).group(1)
    assert f"<title>{name}: Listen | ReadableSTEM</title>" in body
    assert (
        "Roughly what a screen reader says.</strong> Each one speaks differently: test with yours."
        in body
    )
    assert "Heading level 1" in body and "Kinematics" in body
    # The stored reading of p1-e2 ("d over t") is from older speech rules, so it is made again
    # from the equation's MathML; a reading from the rules in force (p1-e3) is kept.
    assert "The speed is v equals d slash t." in body
    assert "Equation" in body and "x plus 1" in body  # the stored reading of p1-e3
    assert 'data-listen="play"' in body and 'data-listen="stop"' in body
    assert f"/jobs/{site.job_id}/view" in body
    # F-465: every item links to its place on the student page; an equation's row carries the
    # equation itself for the second column, and the column is not announced.
    assert body.count('class="listen-place"') == body.count("data-listen-item")
    assert f'href="/jobs/{site.job_id}/view#p1-e3"' in body
    assert "<template data-listen-thing><math" in body
    assert 'data-listen-thing-panel aria-hidden="true"' in body
    assert re.search(r"/static/listen\.[0-9a-f]{12}\.js", body)
    assert "<script>" not in body  # script-src 'self': no inline script
    assert f'data-listen-doc="{site.job_id}"' in body  # the player keeps its place per document
    assert body.count("data-listen-id=") == body.count("data-listen-item")


def test_a_person_it_was_shared_with_can_open_it_and_a_stranger_gets_the_404(site):
    path = f"/jobs/{site.job_id}/listen"
    page = site.viewer.get(path)
    assert page.status_code == 200
    student = site.viewer.get(f"/jobs/{site.job_id}/view").text
    assert pictures(site.viewer, page.text, student) == 2
    stranger = site.stranger.get(path)
    missing = site.stranger.get(f"/jobs/{'0' * 32}/listen")
    assert stranger.status_code == missing.status_code == 404
    assert "Kinematics" not in stranger.text
    assert site.owner.post(path, data={}).status_code in {403, 405}


def test_a_transcript_is_made_once_and_goes_with_its_document(site, monkeypatch):
    kept = RenderCache(listen.CACHE_BYTES)
    monkeypatch.setattr(listen, "CACHE", kept)
    path = f"/jobs/{site.job_id}/listen"
    said = re.findall(r'data-say="[^"]*"', site.owner.get(path).text)
    monkeypatch.setattr(listen, "build_transcript", None)  # a second one would fail
    assert said and re.findall(r'data-say="[^"]*"', site.owner.get(path).text) == said
    assert kept.size()[0] == 1
    with session_scope(site.ctx.factory) as session:
        retention.delete_jobs(session, [site.job_id])
    assert kept.size() == (0, 0)


def test_the_demo_is_public(site):
    with site.client() as anonymous:
        response = anonymous.get("/demo/listen")
        assert response.status_code == 200
        assert "Equation 2.4: cap delta bold d over cap delta t" in response.text
        assert "\\frac" not in response.text
        assert 'content="noindex"' in response.text
        assert pictures(anonymous, response.text, anonymous.get("/demo").text) == 7
        assert anonymous.get("/demo/pictures/p1-e0").status_code == 404
        assert anonymous.post("/demo/listen").status_code in {403, 405}
