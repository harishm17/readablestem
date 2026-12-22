"""A zip of several finished documents: "Download all" (T3-4).

An instructor who converted a whole unit has a dozen files to fetch one by one. The zip holds
the student file of every document that is ready to post: finished, with no decision still
open (a document with decisions open is a draft, and the single download asks before giving
one; the zip leaves such documents out and says how many). Each file is named as its own
download is (`routes.jobs.download_filename`: the uploaded file's name and the start of the
id, so two uploads called "notes.pdf" never overwrite each other), its review record is beside
it in `records/` under the same name, and `contents.txt` says which uploaded file each one was
made from.

Built in memory, never on disk, like every copy of a document, so it is bounded: at most
`MAX_DOCUMENTS` documents and `MAX_BYTES` of files in one zip. Past either, the rest are
left out and the page says so, and the person downloads them in another go (the course page
or the single downloads).

The files are HTML, or Word (`docx`) or EPUB (`epub`) when the person asks for those (the
`format` of the download, `routes.bundle`). A Word zip holds fewer documents
(`MAX_DOCUMENTS_BY_FORMAT`): each one is a pandoc run, and a request waits for all of them.
A document that cannot be made in that file type is left out and counted, as the single
download refuses it.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field

MAX_DOCUMENTS = 25
# Each Word file is a pandoc child process (`pipeline.export_docx`), so a Word zip holds fewer.
MAX_DOCUMENTS_BY_FORMAT = {"docx": 10}
FORMATS = ("html", "docx", "epub")
_FILE_WORDS = {
    "html": "student files (HTML)",
    "docx": "Word files (.docx)",
    "epub": "EPUB files",
}
MAX_BYTES = 80 * 1024 * 1024
# A fixed time in every entry, so the same documents give the same zip and no clock leaks.
_STAMP = (1980, 1, 1, 0, 0, 0)


@dataclass
class Bundle:
    data: bytes
    included: list[tuple[str, str]] = field(default_factory=list)  # (source, file name)
    left_out_size: int = 0  # ready, but over the zip's limits
    held_back: int = 0  # not ready: decisions still open
    failed: int = 0  # ready, but could not be made as this file type
    file_type: str = "html"
    records: int = 0  # review records beside the documents


def limit(file_type: str) -> int:
    """The most documents one zip of this file type holds."""
    return min(MAX_DOCUMENTS, MAX_DOCUMENTS_BY_FORMAT.get(file_type, MAX_DOCUMENTS))


def build(
    items: list[tuple[str, str, str | bytes]],
    *,
    held_back: int = 0,
    failed: int = 0,
    left_out: int = 0,
    file_type: str = "html",
    records: dict[str, bytes] | None = None,
) -> Bundle:
    """The zip of `items` (what it was made from, file name, HTML text or the file's bytes), in
    order, as far as the limits allow. `left_out` counts ready documents the caller did not
    make, because the zip was already full. `records`: each document's review record (CSV), by
    its file name, put in `records/` under that name for each document the zip holds."""
    buffer = io.BytesIO()
    bundle = Bundle(
        b"", left_out_size=left_out, held_back=held_back, failed=failed, file_type=file_type
    )
    total = 0
    cap = limit(file_type)
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for title, name, content in items:
            raw = content.encode("utf-8") if isinstance(content, str) else content
            if len(bundle.included) >= cap or total + len(raw) > MAX_BYTES:
                bundle.left_out_size += 1
                continue
            _add(archive, name, raw)
            total += len(raw)
            bundle.included.append((title, name))
            if (record := (records or {}).get(name)) is not None:
                _add(archive, record_path(name), record)
                bundle.records += 1
        _add(archive, "contents.txt", _contents(bundle).encode("utf-8"))
    bundle.data = buffer.getvalue()
    return bundle


def build_everything(files: list[tuple[str, bytes]], notes: list[str]) -> bytes:
    """The zip of "Download everything" (`routes.bundle`): `files` are (path, bytes) in order,
    and `contents.txt` says in words what is in it and what was left out."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, raw in files:
            _add(archive, path, raw)
        lines = [
            "Everything ReadableSTEM holds for your account that you can use again:",
            "",
            "documents/: the ready documents (html, word and epub folders).",
            "records/: the review record of each ready document, as a CSV file named as the "
            "document.",
            "courses.json: your courses and their notation, if you use courses.",
            "account.json: your account and its settings.",
            "",
            *notes,
        ]
        _add(archive, "contents.txt", ("\n".join(lines) + "\n").encode("utf-8"))
    return buffer.getvalue()


def record_path(name: str) -> str:
    """Where a document's review record goes in a zip: `records/`, named as the document."""
    return f"records/{name.rpartition('.')[0] or name}.csv"


def _add(archive: zipfile.ZipFile, name: str, raw: bytes) -> None:
    info = zipfile.ZipInfo(name, date_time=_STAMP)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    archive.writestr(info, raw)


def _contents(bundle: Bundle) -> str:
    lines = [
        f"These are the {_FILE_WORDS[bundle.file_type]} of the documents that were ready to",
        "post when you downloaded them. Put each one in your course as a file and link it",
        "where the PDF was; do not paste it into a page editor.",
        "",
    ]
    lines += [f"{name}  {source}" for source, name in bundle.included]
    if bundle.records:
        lines += [
            "",
            "records/: the review record of each of these documents, as a CSV file named as",
            "the document. It says what the tool did and what a person decided.",
        ]
    if bundle.held_back:
        lines += [
            "",
            f"Not included: {bundle.held_back} "
            f"{'document' if bundle.held_back == 1 else 'documents'} with decisions still to "
            "make. Finish the review, then download again.",
        ]
    if bundle.failed:
        lines += [
            "",
            f"Not included: {bundle.failed} "
            f"{'document' if bundle.failed == 1 else 'documents'} that could not be made as "
            f"{_FILE_WORDS[bundle.file_type]}. The HTML file of each is still available.",
        ]
    if bundle.left_out_size:
        lines += [
            "",
            f"Not included: {bundle.left_out_size} more "
            f"{'document' if bundle.left_out_size == 1 else 'documents'}, because one zip holds "
            f"at most {limit(bundle.file_type)} documents and {MAX_BYTES // (1024 * 1024)} MB. "
            "Download them one by one.",
        ]
    return "\n".join(lines) + "\n"
