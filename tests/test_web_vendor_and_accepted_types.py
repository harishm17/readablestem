"""Who gets the pictures (D-008), what happens if the service closes, and the refusal of a file
type this installation does not take (D-009, X1-1).

The vendor line and the closure promise are honesty claims, so their wording is pinned. The
refusal is checked through the upload route.
"""

from __future__ import annotations

import html as html_lib
import json
import re

import pytest

from fixtures import office
from fixtures.web.support import ALICE, WebEnv, csrf_from, login

LINE = "Your files are processed by {} and are not used to train AI models."
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
NO_OFFICE_NOTE = "For a Word or PowerPoint file, save a copy as a PDF first."


def text_of(html: str) -> str:
    html = re.sub(r"<(script|style)\b.*?</\1>", " ", html, flags=re.S)
    html = re.sub(r"<!--.*?-->", " ", html, flags=re.S)
    return " ".join(html_lib.unescape(re.sub(r"<[^>]+>", "", html)).split())


def signed_in(env: WebEnv, client):
    env.allow(ALICE)
    login(client, ALICE)
    return client


def upload(env: WebEnv, name: str, data: bytes, content_type: str):
    with env.running() as client:
        signed_in(env, client)
        token = csrf_from(client.get("/app").text)
        return client.post(
            "/jobs", data={"csrf_token": token}, files={"pdf": (name, data, content_type)}
        )


# ------------------------------------------------------------------ the vendor line


@pytest.mark.parametrize(
    "provider,models", [("anthropic", "Anthropic's Claude"), ("openai", "OpenAI's models")]
)
def test_the_vendor_line_names_the_provider_beside_the_upload_button_and_on_the_landing_page(
    tmp_path, provider, models
):
    env = WebEnv(tmp_path, model_provider=provider)
    with env.running() as client:
        signed_in(env, client)
        app = client.get("/app").text
        landing = client.get("/").text
    # The upload form's action carries its request token (SW43): "/jobs?request_token=...".
    form = app.split('<form method="post" action="/jobs?', 1)[1].split("</form>", 1)[0]
    for place in (form, landing):
        assert LINE.format(models) in text_of(place)
        assert 'href="/privacy#who-else-sees"' in place  # every kind of material, one by one


# ------------------------------------------------------------------ the refusal


def test_each_refused_file_type_is_told_its_own_next_step(tmp_path):
    """A .doc, slides, a photo and plain text (ux-instructor row 20) each get the step for their
    kind, from the one table the upload field's own check reads too; any other file gets the
    note for every type."""
    env = WebEnv(tmp_path, office_input_enabled=False, feature_latex_source=True)
    accepted = env.ctx.accepted_types()
    files = [
        (
            "Old syllabus.doc",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 512,
            "application/msword",
        ),
        ("b2.docx", office.docx(), DOCX),
        ("Lecture 7 slides.pptx", office.pptx(), "application/zip"),
        ("whiteboard photo.jpg", b"\xff\xd8\xff\xe0" + b"\0" * 64, "image/jpeg"),
        ("notes.txt", b"Lecture 7: limits", "text/plain"),
        ("data.xyz", b"something else", "application/octet-stream"),
    ]
    steps = []
    for name, data, content_type in files:
        response = upload(env, name, data, content_type)
        assert response.status_code in {415, 422}
        step = accepted.step_for(name)
        assert f"{name} is not a PDF or LaTeX file. {step}" in text_of(response.text)
        steps.append(step)
    assert steps[-1] == NO_OFFICE_NOTE
    assert len(set(steps[:-1])) == 4 and NO_OFFICE_NOTE not in steps[:-1]  # Word files share one
    with env.running() as client:
        form = signed_in(env, client).get("/app").text
    table = re.search(r"data-next-steps='([^']*)'", form)
    assert table is not None and json.loads(html_lib.unescape(table[1])) == accepted.steps
