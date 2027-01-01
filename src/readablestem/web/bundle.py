"""A zip of several finished documents: "Download all" (T3-4).

An instructor who converted a whole unit has a dozen files to fetch one by one. The zip holds
the student file of every document that is finished, with no decision still
open (a document with decisions open is a draft, and the single download asks before giving
one; the zip leaves such documents out and says how many). Each file is named as its own
download is (`routes.files.download_filename`: the uploaded file's name and the start of the
id, so two uploads called "notes.pdf" never overwrite each other), its review record is beside
it in `records/` under the same name, and `contents.txt` says which uploaded file each one was
made from.

Made in memory, never on disk, like every copy of a document, and sent as it is made
(`Zip`): the server holds one document of it at a time, so the zip holds all of a person's
documents (`intake.MAX_LIVE_JOBS_PER_USER` is the most there can be) and the first of them
arrives at once. `contents.txt` is its last file, when what was left out is known.

The files are HTML, or Word (`docx`) or EPUB (`epub`) when the person asks for those (the
`format` of the download, `routes.bundle`). A document that cannot be made in that file type is
left out and counted, as the single download refuses it.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field

FORMATS = ("html", "docx", "epub")
_FILE_WORDS = {
    "html": "student files (HTML)",
    "docx": "Word files (.docx)",
    "epub": "EPUB files",
}
# A fixed time in every entry, so the same documents give the same zip and no clock leaks.
_STAMP = (1980, 1, 1, 0, 0, 0)


class _Unsent(io.BytesIO):
    """The end of a file that was not sent yet, with the positions of the whole file: `zipfile`
    goes back to the start of an entry to write its sizes."""

    sent = 0

    def tell(self) -> int:
        return self.sent + super().tell()

    def seek(self, offset: int, whence: int = io.SEEK_SET, /) -> int:
        if whence == io.SEEK_SET:
            offset -= self.sent
        return self.sent + super().seek(offset, whence)

    def take(self) -> bytes:
        data = self.getvalue()
        self.seek(self.sent)
        self.truncate()
        self.sent += len(data)
        return data


class Zip:
    """A zip that is sent as it is made: each call returns the next bytes of it."""

    def __init__(self) -> None:
        self._unsent = _Unsent()
        self._archive = zipfile.ZipFile(self._unsent, "w")

    def __enter__(self) -> Zip:
        return self

    def __exit__(self, *_: object) -> None:
        self._archive.close()  # one that was not sent to its end

    def add(self, name: str, raw: bytes) -> bytes:
        info = zipfile.ZipInfo(name, date_time=_STAMP)
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        self._archive.writestr(info, raw)
        return self._unsent.take()

    def end(self) -> bytes:
        self._archive.close()
        return self._unsent.take()


@dataclass
class Contents:
    """What a zip of one file type holds so far, and what it does not."""

    file_type: str = "html"
    included: list[tuple[str, str]] = field(default_factory=list)  # (source, file name)
    held_back: int = 0  # not ready: decisions still open
    failed: int = 0  # ready, but could not be made as this file type
    gone: int = 0  # ready when the zip began, deleted or being converted again at its turn

    def text(self) -> bytes:
        return _contents(self).encode("utf-8")


def everything_text(notes: list[str]) -> bytes:
    """`contents.txt` of "Download everything" (`routes.bundle`): what is in it, and in `notes`
    what was left out."""
    lines = [
        "Everything ReadableSTEM holds for your account that you can use again:",
        "",
        "documents/: the ready documents (html, word and epub folders).",
        "records/: the review record of each ready document, as a CSV file named as the document.",
        "courses.json: your courses and their notation, if you use courses.",
        "account.json: your account and its settings.",
        "",
        *notes,
    ]
    return ("\n".join(lines) + "\n").encode("utf-8")


def gone_line(count: int) -> str:
    """What `contents.txt` says of documents that were ready only when the zip began."""
    return (
        f"Not included: {count} {'document' if count == 1 else 'documents'} deleted or being "
        "converted again while this zip was made."
    )


def record_path(base: str) -> str:
    """Where a document's review record goes in a zip: `records/`, named as the document."""
    return f"records/{base}.csv"


def _contents(contents: Contents) -> str:
    words = _FILE_WORDS[contents.file_type]
    lines = [
        f"These are the {words} of the documents that were ready to",
        "post when you downloaded them. Put each one in your course as a file and link it",
        "where the PDF was; do not paste it into a page editor.",
        "",
    ]
    lines += [f"{name}  {source}" for source, name in contents.included]
    lines += [
        "",
        "records/: the review record of each of these documents, as a CSV file named as",
        "the document. It says what was converted and what a person decided.",
    ]
    if contents.held_back:
        lines += [
            "",
            f"Not included: {contents.held_back} "
            f"{'document' if contents.held_back == 1 else 'documents'} with questions still to "
            "answer. Finish the review, then download again.",
        ]
    if contents.failed:
        lines += [
            "",
            f"Not included: {contents.failed} "
            f"{'document' if contents.failed == 1 else 'documents'} that could not be made as "
            f"{words}. The HTML file of each is still available.",
        ]
    if contents.gone:
        lines += ["", gone_line(contents.gone)]
    return "\n".join(lines) + "\n"
