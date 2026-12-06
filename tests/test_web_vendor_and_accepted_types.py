"""Who gets the pictures (D-008), what happens if the service closes, and the refusal of a file
type this installation does not take (D-009, X1-1).

The vendor line and the closure promise are honesty claims, so their wording is pinned. The
refusal is checked through the upload route.
"""

from __future__ import annotations

import html as html_lib
import re

import pytest

from fixtures import office
from fixtures.web.support import ALICE, WebEnv, csrf_from, login

# The vendor line is built from what the settings send (web/recipients.py `sent_material`);
# its three forms, each pinned: only the cut-outs; tables and scanned pages on (production's
# sentence since D-008); and whole pages that hold math on as well.
CUTOUTS_LINE = (
    "Pictures of the equations and figures in your file, with a little nearby text, go to "
    "Anthropic's Claude models to propose readings. They are not used to train models."
)
ANTHROPIC_LINE = (
    "Pictures of the equations, figures and tables in your file, with a little nearby text, go to "
    "Anthropic's Claude models to propose readings, and so do whole pages you ask to have read "
    "as scans. They are not used to train models."
)
MATH_PAGES_LINE = (
    "Pictures of the equations, figures and tables in your file, with a little nearby text, go to "
    "Anthropic's Claude models to propose readings, and so do pictures of whole pages that hold "
    "math and whole pages you ask to have read as scans. They are not used to train models."
)
TABLES_AND_SCANS = {"feature_tables": True, "feature_image_pages": True}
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
    "sending,line",
    [
        ({}, CUTOUTS_LINE),
        (TABLES_AND_SCANS, ANTHROPIC_LINE),
        ({**TABLES_AND_SCANS, "feature_page_witness": True}, MATH_PAGES_LINE),
    ],
    ids=["cut-outs", "tables and scans", "math pages"],
)
def test_the_vendor_line_names_anthropic_beside_the_upload_button_and_on_the_landing_page(
    tmp_path, sending, line
):
    env = WebEnv(tmp_path, model_provider="anthropic", **sending)
    with env.running() as client:
        signed_in(env, client)
        app = client.get("/app").text
        landing = client.get("/").text
    # The upload form's action carries its request token (SW43): "/jobs?request_token=...".
    form = app.split('<form method="post" action="/jobs?', 1)[1].split("</form>", 1)[0]
    after_button = form.split("Upload and convert", 1)[1]
    assert line in text_of(after_button)
    assert line in text_of(landing)


# ------------------------------------------------------------------ the refusal


def test_a_docx_in_production_is_refused_with_what_to_do_instead(tmp_path):
    env = WebEnv(tmp_path, office_input_enabled=False, feature_latex_source=True)
    response = upload(env, "b2.docx", office.docx(), DOCX)
    assert response.status_code in {415, 422}
    assert f"b2.docx is not a PDF or LaTeX file. {NO_OFFICE_NOTE}" in text_of(response.text)


OPENAI_LINE = (
    "Pictures of the equations, figures and tables in your file, with a little nearby text, go to "
    "OpenAI's models to propose readings, and so do whole pages you ask to have read as "
    "scans. They are not used to train models."
)


def test_the_vendor_line_follows_the_provider(tmp_path):
    env = WebEnv(tmp_path, model_provider="openai", **TABLES_AND_SCANS)
    with env.running() as client:
        signed_in(env, client)
        app = text_of(client.get("/app").text)
        landing = text_of(client.get("/").text)
    assert OPENAI_LINE in app and OPENAI_LINE in landing
    assert "Anthropic's Claude models" not in app
