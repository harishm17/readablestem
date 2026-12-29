"""Listen as a student: the transcript of what a screen reader says for a converted document.

`GET /jobs/{job_id}/listen` is for the owner and anyone the document was shared with (access
`view`, like the student preview, and like it never read out as a draft to a person who may not
take one: `output.shown`), and `GET /demo/listen` is public, for the stored demo. Both
only read: no POST, nothing stored, nothing logged, and the transcript is made from the same
HTML the student gets (`web.listen`), kept in memory per job result version. The page carries
no picture: each is loaded when its item is chosen, a document's from the crop route (the same
people have the same access there) and the demo's from `GET /demo/pictures/{element_id}`, which
serves only the pictures of the stored demo file.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import replace

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response

from readablestem.core.types import DocumentResult
from readablestem.web import documents, listen, output
from readablestem.web.db import session_scope
from readablestem.web.deps import ELEMENT_ID, UserDep, get_ctx, render
from readablestem.web.once import made_once
from readablestem.web.routes.files import current_file
from readablestem.web.routes.pages import DEMO_DIR, DEMO_MAX_AGE, DEMO_PAGE
from readablestem.web.shares import VIEW, role_of
from readablestem.web.views import audience_of

router = APIRouter()


@router.get("/jobs/{job_id}/listen")
def listen_page(request: Request, job_id: str, user: UserDep) -> Response:
    ctx = get_ctx(request)
    with session_scope(ctx.factory) as session:
        # A reader is not read a draft (`output.shown`): the transcript is built from it.
        job, _, (html, result_json) = current_file(
            ctx,
            session,
            job_id,
            user,
            output.shown,
            lambda job, _state: (job.html or "", job.result_json),
        )
        role = role_of(session, job, user) or VIEW
        audience = audience_of(role)
        if output.may_take_draft(role):
            job.seen()
        title = documents.document_title(job).text
        version = job.result_version or 0

    def speeches() -> dict[str, str]:
        return listen.stored_speeches(DocumentResult.model_validate(result_json or {}))

    def crop_url(element_id: str, mime: str) -> str:
        """Its crop, made again into the very picture the student page has: a JPEG there is what
        `student_image` makes of the crop as a photo, whatever the figure's type, and a PNG there
        is what it makes of it with no type."""
        if not ELEMENT_ID.match(element_id):
            return ""
        size = "photo" if mime == "image/jpeg" else "student"
        return f"/jobs/{job_id}/crops/{element_id}.png?size={size}"

    items = listen.transcript_for(job_id, version, html, speeches, crop_url)
    return render(
        request,
        "listen.html",
        {
            "items": items,
            "title": title,
            "audience": audience,
            "back_url": f"/jobs/{job_id}",
            "back_label": "Back to the results" if audience == "owner" else "Back to the document",
            "student_url": f"/jobs/{job_id}/view",
            "listen_doc": job_id,
            "listen_version": version,
        },
    )


@made_once
def _demo_pictures() -> dict[str, tuple[str, bytes]]:
    """The figures of the stored demo file: element id -> (media type, the picture)."""
    figure = r'<figure id="([\w-]+)"[^>]*><img src="data:(image/\w+);base64,([^"]+)"'
    found = re.findall(figure, DEMO_PAGE.read_text(encoding="utf-8"))
    return {element_id: (mime, base64.b64decode(data)) for element_id, mime, data in found}


@made_once
def _demo_items() -> list[listen.Item]:
    """The demo's transcript, from the stored demo file and the readings in its report. Play
    starts at the document's title, and what the file says about the demo comes last."""
    html = DEMO_PAGE.read_text(encoding="utf-8")
    report = json.loads((DEMO_DIR / "report.json").read_text(encoding="utf-8"))
    result = DocumentResult.model_validate(report["result"])

    def picture_url(element_id: str, _mime: str) -> str:
        return f"/demo/pictures/{element_id}" if element_id in _demo_pictures() else ""

    items = listen.build_transcript(html, listen.stored_speeches(result), picture_url=picture_url)
    about = [item for item in items if item.ref.startswith("aside1")]
    lesson = [item for item in items if not item.ref.startswith("aside1")]
    title = next((i for i, item in enumerate(lesson) if item.kind == "heading"), 0)
    return [replace(item, before=True) for item in lesson[:title]] + lesson[title:] + about


@router.get("/demo/pictures/{element_id}")
def demo_picture(element_id: str) -> Response:
    """A picture of the stored demo; any other name is a 404. Kept as long as `/demo` is."""
    if not DEMO_PAGE.is_file() or element_id not in _demo_pictures():
        raise HTTPException(status_code=404)
    mime, data = _demo_pictures()[element_id]
    kept = {"Cache-Control": f"public, max-age={DEMO_MAX_AGE}"}
    return Response(data, media_type=mime, headers=kept)


@router.get("/demo/listen")
def demo_listen(request: Request) -> Response:
    if not DEMO_PAGE.is_file():
        return render(request, "demo_pending.html")
    return render(
        request,
        "listen.html",
        {
            "items": _demo_items(),
            "title": "2.3 Position vs. Time Graphs",
            "back_url": "/demo/compare",
            "back_label": "Back to the demo",
            "student_url": "",
            "listen_doc": "demo",
            "listen_version": "demo",
        },
    )
