"""A sample document to practise on before risking a real file (T3-9).

An instructor deciding whether to upload a course PDF wants to see the review screen first:
what the tool proposes, what it asks, what a decision looks like. The sample is a real
conversion made once, ahead of time (`web/demo/`: OpenStax *Physics* 2.3 "Position vs.
Time Graphs", CC BY 4.0, its source PDF and its stored result, 13 pages, converted with
the real models), put in the person's list as a finished document of their own.

What makes it safe and free:

- **No model call, for anyone.** The result is the recorded one. The pictures cut from the
  pages (the crops the review screen shows) are made from the source PDF by the layout
  code, which reads no model.
- **Made with the image.** Cutting the pictures and writing the file takes seconds, so the image
  build does it (`write_made`) and the app reads what it wrote, once per process. A file that is
  missing, damaged, or made by other code or from another demo is not used: the first person to
  open the sample then waits while it is made here.
- **Outside every limit.** It uses none of the daily pages (no `quota_days` row), none of
  the daily spend (cost 0, no `spend_days` row), and takes no place from the documents a
  person may wait on or keep (`Job.is_sample`, `intake.live_job_count`). A person has at
  most one at a time; opening it again returns the same one.
- **Outside the numbers.** It is created already counted (`aggregated`), writes no usage
  events (`events` skips a sample) and is not in the review counts of a deleted document
  (`ops.retention`), so the beta's figures are about real documents.
- **Theirs to keep, change and delete.** Decisions made on it are saved like any other,
  and it is deleted by the same clock (a day after the last activity) or by "Delete now".

The source and licence are on the job page (`_job_sample.html`) and in `THIRD_PARTY_NOTICES.md`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from datetime import datetime
from functools import cache
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from readablestem.config import Settings
from readablestem.core.types import DocumentResult, Kind
from readablestem.web import retention
from readablestem.web.db import Blob, Job, JobStatus, session_scope, utcnow

logger = logging.getLogger(__name__)

DEMO_DIR = Path(__file__).resolve().parent / "demo"
SAMPLE_FILENAME = "sample-openstax-physics-2-3.pdf"
# Written by the image build (`readablestem ops demo-sample`), never committed.
MADE_FILE = DEMO_DIR / "sample.zip"


@dataclass(frozen=True)
class Source:
    """Where the recorded document comes from."""

    title: str
    url: str
    licence: str
    licence_url: str
    authors: list[str]


@dataclass(frozen=True)
class Sample:
    """The recorded document, ready to be copied into a person's list."""

    result: dict[str, Any]  # `Job.result_json`
    html: str
    pictures: dict[str, str]  # `Job.pictures`
    pdf: bytes
    crops: dict[str, bytes]


_LOCK = threading.Lock()
_CACHE: list[Sample] = []


def available() -> bool:
    """The sample's files are in this build."""
    return (DEMO_DIR / "report.json").is_file() and (DEMO_DIR / "source.pdf").is_file()


@cache
def source() -> Source:
    """What the sample's page says about it, without making the sample."""
    report = json.loads((DEMO_DIR / "report.json").read_text(encoding="utf-8"))
    meta = report["demo"]
    return Source(
        title=str(meta.get("page_title") or report["result"].get("title") or "Sample document"),
        url=str(meta.get("page_url") or ""),
        licence=str(meta.get("license_name") or ""),
        licence_url=str(meta.get("license_url") or ""),
        authors=[str(a) for a in meta.get("authors") or []],
    )


def load() -> Sample:
    """The recorded sample (read on first use, or made if the image has none, then kept for the
    process)."""
    with _LOCK:
        if not _CACHE:
            _CACHE.append(_read_made() or _build())
        return _CACHE[0]


def _build() -> Sample:
    from readablestem.pipeline import figure_images
    from readablestem.pipeline.run import recrop
    from readablestem.web.review import rerender_html

    report = json.loads((DEMO_DIR / "report.json").read_text(encoding="utf-8"))
    result = DocumentResult.model_validate({**report["result"], "html": ""})
    pdf = (DEMO_DIR / "source.pdf").read_bytes()
    # The pictures are cut again exactly as a conversion cuts them (an unconverted equation
    # sharp for the size of the file's text), and the file is written by today's assembler:
    # the sample shows the current output, not the output of the day it was recorded.
    crops = recrop(pdf, result.elements)
    with figure_images.recorded() as pictures:
        html = rerender_html(result, crops)
    return Sample(
        result=result.model_dump(mode="json", exclude={"html"}),
        html=html,
        pictures=pictures,
        pdf=pdf,
        crops=crops,
    )


def _made_from() -> str:
    """What the sample is made from: the demo's files, this package's code with the data its
    pipeline reads, and MuPDF. The files are read whole (about 40 ms), so no version number has
    to be remembered."""
    import pymupdf

    package = DEMO_DIR.parents[1]
    files = [DEMO_DIR / "report.json", DEMO_DIR / "source.pdf"]
    files += sorted(package.rglob("*.py")) + sorted((package / "pipeline" / "data").iterdir())
    digest = hashlib.sha256(pymupdf.VersionBind.encode())
    for file in files:
        content = file.read_bytes()
        digest.update(f"\n{file.relative_to(package).as_posix()} {len(content)}\n".encode())
        digest.update(content)
    return digest.hexdigest()


def write_made() -> int:
    """Make the sample into `MADE_FILE`, for the image build; how many pictures it has. An error
    if a picture could not be cut, or if what is read back is not what was made."""
    if not available():
        return 0
    made = _build()
    pictured = {Kind.EQUATION, Kind.FIGURE, Kind.TABLE}
    missing = [
        e["id"]
        for e in made.result["elements"]
        if e["kind"] in pictured and e["id"] not in made.crops
    ]
    if missing:
        raise RuntimeError(f"the sample's pictures were not cut: {', '.join(missing)}")
    facts = {
        "made_from": _made_from(),
        "result": made.result,
        "html": made.html,
        "pictures": made.pictures,
        "crops": list(made.crops),
    }
    with ZipFile(MADE_FILE, "w") as file:  # its checksums find a damaged file
        file.writestr("sample.json", json.dumps(facts))
        for element_id, png in made.crops.items():
            file.writestr(f"crops/{element_id}.png", png)
    if _read_made() != made:
        raise RuntimeError("the sample was not read back as it was made")
    return len(made.crops)


def _read_made() -> Sample | None:
    """The sample the image build made; None when it is not there or not to be used."""
    if not MADE_FILE.is_file():
        return None
    try:
        with ZipFile(MADE_FILE) as file:
            facts = json.loads(file.read("sample.json"))
            if facts["made_from"] != _made_from():
                logger.warning("sample_file_not_used: made by other code or from another demo")
                return None
            return Sample(
                result=facts["result"],
                html=facts["html"],
                pictures=facts["pictures"],
                pdf=(DEMO_DIR / "source.pdf").read_bytes(),
                crops={i: file.read(f"crops/{i}.png") for i in facts["crops"]},
            )
    except Exception as exc:
        logger.warning("sample_file_not_used: %s", type(exc).__name__)
        return None


def live_sample(session: Session, user_id: str, now: datetime | None = None) -> str | None:
    """The id of the person's sample document, if they have one that is not past its
    deletion time (only the id is read: the list reads no stored result)."""
    moment = now or utcnow()
    return session.scalars(
        select(Job.id)
        .where(Job.user_id == user_id, Job.is_sample.is_(True), Job.retain_until > moment)
        .order_by(Job.created_at.desc())
        .limit(1)
    ).first()


def open_for(factory: sessionmaker[Session], settings: Settings, user_id: str) -> str:
    """The id of the person's sample document: the one they have, else a new one made now
    from the recorded result (no model, no pages, no spend)."""
    from readablestem.web import output  # output imports the app's deps

    sample = load()  # outside the transaction: the first call may have to make it
    now = utcnow()
    with session_scope(factory) as session:
        existing = live_sample(session, user_id, now)
        if existing is not None:
            return existing
        job = Job(
            user_id=user_id,
            status=JobStatus.DONE,
            filename=SAMPLE_FILENAME,
            page_count=sample.result["stats"]["pages"],
            pages_done=sample.result["stats"]["pages"],
            opt_in_retention=False,
            retention_mode="day",
            retain_until=retention.retain_until_at_upload(settings, "day", now),
            created_at=now,
            started_at=now,
            finished_at=now,
            attempts=1,
            cost_usd=0.0,
            model_calls=0,
            aggregated=True,  # counted nowhere: the beta's numbers are about real documents
            is_sample=True,
        )
        job.result_json = sample.result
        job.html = sample.html
        job.pictures = sample.pictures
        output.output_changed(job, output.CONVERTED, now)  # version 1, made again with its id
        session.add(job)
        session.flush()
        session.add(
            Blob(job_id=job.id, kind="upload", media_type="application/pdf", content=sample.pdf)
        )
        for element_id, png in sample.crops.items():
            session.add(
                Blob(
                    job_id=job.id,
                    kind="crop",
                    element_id=element_id,
                    media_type="image/png",
                    content=png,
                )
            )
        logger.info("sample_opened")
        return job.id
