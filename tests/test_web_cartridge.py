"""T3-8: the Common Cartridge download of a finished job (`/jobs/{id}/download/cartridge`).
The package itself is tested in test_export_cartridge.py."""

from __future__ import annotations

from _cartridge_check import check_cartridge
from fixtures.web.support import fetch, job_id_from, make_pdf, upload
from readablestem.web.security import VIEW_CSP
from test_web_canvas_download import folder_of, ready_job, web, zip_of  # noqa: F401


def test_a_finished_job_downloads_as_a_common_cartridge(web):  # noqa: F811
    job_id = ready_job(web)
    response = fetch(web.browser, f"/jobs/{job_id}/download/cartridge")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["content-disposition"].startswith(
        f'attachment; filename="{folder_of(job_id)}.imscc"'
    )
    assert response.headers["content-security-policy"] == VIEW_CSP
    assert check_cartridge(response.content) == []
    archive = zip_of(response)
    assert archive.namelist()[0] == "imsmanifest.xml"
    page = archive.read(f"web_resources/{folder_of(job_id)}/index.html").decode()
    assert "SECRET-DOC-TEXT" in page and "<style" not in page


def test_an_unfinished_job_has_no_cartridge(web):  # noqa: F811
    waiting = job_id_from(upload(web.browser, make_pdf(1)))
    assert fetch(web.browser, f"/jobs/{waiting}/download/cartridge").status_code == 409
