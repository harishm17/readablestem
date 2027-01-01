"""The words of the student page first, its pictures after them (`GET /jobs/{id}/view`).

The student file is one HTML file with every picture inside it, at its place, and pictures are nine
tenths of a long one: each paragraph waits for all pictures before it, 48 s for the last words of
100 pages at 1.6 Mbit/s. So the answer of `/view` alone, when the pictures are worth it (`WORTH`),
gives each large one an address of its own. The stored file, the downloads and everything made from
them stay one file.

**The right to a picture.** The page runs in a sandbox without an origin, so a browser sends no
session cookie with its pictures (Chromium, Firefox and WebKit, 2026-12-27). The address carries the
right instead (`Rights`): who asked for the page, their session's version and whether it proved
their address, signed with the session secret for this one document, for `LIFE_S`. It is not the
decision, only who asks: the route puts the same questions to the database as `/view` does, for
each picture, so a deletion, a share or a course grant taken back, a block, an erased account and a
sign-out all end it at once. What is left is that somebody who is given such an address sees that
picture without signing in, for `LIFE_S` at most and while the person it was made for still could.

**Never another picture.** A picture's name is a keyed hash of its document and its bytes. An
address from an earlier version finds the same picture in the file as it is now, or nothing. The
pictures of a kept draft are for those who are shown drafts.

**What is kept.** A cut page (`_cut`) stays in memory for the pictures that are asked for next and
for the next view: one of the stored file and one of a draft for each document, `CACHE_BYTES` in
all, gone `KEEP_S` after its last use and at once when the document is deleted in this process
(`forget_job`). When all of that is in use, the next document is answered whole: each of its
pictures would have it read and cut again. When a cut page is gone (a restart), one request reads
the stored file and cuts it, and the others wait for that one with no database connection.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import threading
from collections.abc import Callable, Iterable, Sequence
from typing import NamedTuple
from weakref import WeakValueDictionary

import itsdangerous
from sqlalchemy.orm import Session

from readablestem.config import Settings
from readablestem.web import drawing
from readablestem.web.page_images import RenderCache

# How long an address opens its picture. A browser asks for all of them as it reads the page, so
# this is for a slow or broken line, not for reading.
LIFE_S = 10 * 60
# Below this many characters of pictures the page is answered whole: its last picture would come a
# round trip later, for words that come less than a second sooner on a slow line.
WORTH = 200_000
# A picture shorter than this stays in the page: a request costs more than its bytes.
SMALL = 8_000

# 100 dense pages are about 10 MB, 100 scanned ones 22.
CACHE_BYTES = 128 * 1024 * 1024
LARGEST = CACHE_BYTES // 4
KEEP_S = 5 * 60
IN_USE_S = 60  # a page's pictures are asked for in one go, longer only on a broken line
CACHE = RenderCache[bytes](
    CACHE_BYTES, largest=LARGEST, keep_s=KEEP_S, from_use=True, in_use_s=IN_USE_S
)
STORED, DRAFT = "stored", "draft"  # what is kept of a document

# One lock for each document being cut; it goes when the last request lets go of it.
_LOCKS: WeakValueDictionary[str, threading.Lock] = WeakValueDictionary()
_LOCKS_GUARD = threading.Lock()

_PICTURE = '<img src="data:image/'  # as the page writes them; `<` is never written so in its text
_TYPES = ("image/png", "image/jpeg")
_HERE = "\0"  # stands for the address in the kept words; no HTML can hold it
_HOST = re.compile(r"[A-Za-z0-9.-]+(?::[0-9]{1,5})?")


class Holder(NamedTuple):
    """Whom a right was made for."""

    user_id: str
    session_version: int
    email_verified: bool


class Rights:
    """Signs and reads the part of a picture's address that says who asks. `secrets` are the
    app's session secrets, the current one last."""

    def __init__(self, secrets: Sequence[str]) -> None:
        self._signer = itsdangerous.URLSafeTimedSerializer(list(secrets))
        self.names = hmac.digest(secrets[-1].encode(), b"view picture names", "sha256")

    def give(self, job_id: str, holder: Holder) -> str:
        return str(self._signer.dumps(holder, salt=f"view-pictures:{job_id}"))

    def read(self, job_id: str, right: str) -> Holder | None:
        try:
            said = self._signer.loads(right, max_age=LIFE_S, salt=f"view-pictures:{job_id}")
        except itsdangerous.BadData:
            return None
        return Holder(*said)


def address(settings: Settings, host: str | None, job_id: str, right: str) -> str | None:
    """Where the pictures of one answer are, as `img-src` names them: this site, this document,
    this right. In production the site is `base_url`, whatever name a proxy passes on. Elsewhere
    it is the `Host` asked for, as a local run may be on any port: None for one that a policy
    cannot name (an IPv6 address), and the page is then answered whole."""
    site = settings.base_url.rstrip("/")
    if settings.env != "prod":
        if host is None or not _HOST.fullmatch(host):
            return None
        site = f"{site.partition('://')[0]}://{host}"
    return f"{site}/jobs/{job_id}/view/{right}/"


# --------------------------------------------------------------------------- a cut page


class _Head(NamedTuple):
    """The first line of a cut page, before its words and its pictures."""

    made_from: str
    words: int
    pictures: dict[str, tuple[str, int, int]]  # name: (type, first byte, length)


def _head(cut: bytes) -> tuple[_Head, int]:
    end = cut.index(b"\n")
    return _Head(*json.loads(cut[:end])), end + 1


def _cut(html: str, made_from: str, job_id: str, key: bytes) -> bytes | None:
    """`html` as words and pictures in one piece, or None when it is better answered whole."""
    found: list[tuple[str, int, int]] = []  # each large picture's type, and where its data: is
    taken = 0
    start = html.find(_PICTURE)
    while start >= 0:
        first = start + len('<img src="')
        end = html.index('"', first)
        if end - first >= SMALL:
            kind = html[first + len("data:") : first + 20].partition(";")[0]
            if kind in _TYPES:
                found.append((kind, first, end))
                taken += end - first
        start = html.find(_PICTURE, end)
    if taken < WORTH or len(html) - taken // 4 > LARGEST:
        return None
    text: list[str] = []
    pictures: dict[str, tuple[str, int, int]] = {}
    data: list[bytes] = []
    size = at = 0
    for kind, first, end in found:
        try:
            picture = base64.b64decode(
                html[first + len(f"data:{kind};base64,") : end], validate=True
            )
        except ValueError:
            continue  # not a picture: it stays as it is
        name = hashlib.blake2b(job_id.encode() + picture, key=key, digest_size=16).hexdigest()
        if name not in pictures:
            pictures[name] = (kind, size, len(picture))
            data.append(picture)
            size += len(picture)
        text += (html[at:first], _HERE, name)
        at = end
    written = "".join((*text, html[at:])).encode("utf-8")
    head = json.dumps(_Head(made_from, len(written), pictures)).encode("ascii")
    return b"".join((head, b"\n", written, *data))


def words(cut: bytes, where: str) -> bytes:
    """The page of a cut one, its pictures at `where` (`address`)."""
    head, start = _head(cut)
    return cut[start : start + head.words].replace(_HERE.encode(), where.encode("ascii"))


def _picture(cut: bytes, name: str) -> tuple[str, bytes] | None:
    head, start = _head(cut)
    if name not in head.pictures:
        return None
    kind, first, length = head.pictures[name]
    first += start + head.words
    return kind, cut[first : first + length]


# --------------------------------------------------------------------------- kept


def _made(
    session: Session, job_id: str, what: str, made_from: str, html: Callable[[], str], key: bytes
) -> tuple[bytes | None, str]:
    """The cut page kept for `made_from`, or the one made of `html()`; and that page itself when
    the cut is not kept ("" when it is). `html` may read the database; the connection is given
    back for the wait and for the cut."""

    def kept() -> bytes | None:
        cut = CACHE.get(job_id, None, what)
        return cut if cut is not None and _head(cut)[0].made_from == made_from else None

    if (cut := kept()) is not None:
        return cut, ""
    keeps_row = bool(session.info.get(drawing.KEEPS_ROW))  # others may wait for it: it waits not
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(job_id, threading.Lock())
    if not keeps_row:
        drawing.wait_for(session, lock)
    try:
        if (cut := kept()) is not None:
            return cut, ""
        page = html()
        drawing.give_back(session)
        cut = _cut(page, made_from, job_id, key)
        stays = cut is not None and CACHE.put(job_id, None, what, cut)
        return cut, "" if stays else page
    finally:
        if not keeps_row:
            lock.release()


def page_of(
    session: Session, job_id: str, what: str, made_from: str, html: Callable[[], str], key: bytes
) -> bytes | str:
    """The document's page cut (for `words`), or as `html` gives it when it is better answered
    whole: its pictures are small, there is no room to keep them, or as many requests as may wait
    already do, when a class opens it at one moment. Reading it whole needs no turn."""
    try:
        cut, whole = _made(session, job_id, what, made_from, html, key)
    except drawing.NoTurn:
        return html()
    return whole if cut is None or whole else cut


def kept_picture(
    job_id: str, name: str, made_from: str, *, drafts: bool
) -> tuple[str, bytes] | None:
    """(type, bytes) of the document's picture `name` from what is kept: of the stored file that
    `made_from` names, or with `drafts` of the last draft."""
    cut = CACHE.get(job_id, None, STORED)
    if cut is not None and _head(cut)[0].made_from == made_from and (found := _picture(cut, name)):
        return found
    cut = CACHE.get(job_id, None, DRAFT) if drafts else None
    return None if cut is None else _picture(cut, name)


def stored_picture(
    session: Session, job_id: str, name: str, made_from: str, html: Callable[[], str], key: bytes
) -> tuple[str, bytes] | None:
    """The same from the stored file (`html`, which `made_from` names), cut again when it is not
    kept. It may wait for another request that does so, and the connection is given back."""
    cut, _ = _made(session, job_id, STORED, made_from, html, key)
    return None if cut is None else _picture(cut, name)


def forget_job(job_ids: Iterable[str]) -> None:
    """Drop the cut pages of these jobs (they were deleted or expired)."""
    CACHE.forget_job(job_ids)
