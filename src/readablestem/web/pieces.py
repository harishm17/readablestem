"""A large upload that arrives in pieces, so that a slow or breaking line can bring it.

The host ends a request whose body is not whole in five minutes (`uploads.BODY_WHOLE_S`), and a
request that breaks has to begin again. So `static/app.js` sends a large upload as pieces of
`PIECE_BYTES`, each a request of its own that may be repeated, and then the form without its
files: `routes.uploads` takes the files from here and everything after that is as for any upload.
The form with its files in it stays the way for small uploads, for a browser without JavaScript
and for whoever finds no room here.

What has arrived is held in memory, as the body of an upload is, and never written anywhere. One
upload a person; what all of them say they will bring is under `room`, which is apart from the
room of `UploadGate`, so somebody who fills it keeps nobody from uploading. An upload is dropped
when its form has been answered, `KEEP_S` after its last piece, and `LONGEST_S` after it began at
the latest. A piece is taken once and only at its own place and size, so an upload never grows
past what it said. In memory of one process: a restart forgets it, and the page begins again.

Every method is called on the event loop, so nothing here needs a lock.
"""

from __future__ import annotations

import asyncio
import io
import secrets
import time
from dataclasses import dataclass, field

from readablestem.web.uploads import UploadedFile

PIECE_BYTES = 512 * 1024  # 10 s at 0.4 Mbit/s; under `security.DEFAULT_MAX_BODY_BYTES`
KEEP_S = 10 * 60.0
LONGEST_S = 2 * 60 * 60.0  # 100 MB at 0.12 Mbit/s
# A page that finds its upload gone begins again by itself, but not in the place of one that
# brought a piece this lately: that is another tab's, and the two would take turns for ever.
QUIET_S = 30.0


@dataclass
class _Arriving:
    id: str
    sizes: list[tuple[str, int]]
    missing: set[tuple[int, int]]  # (file, where the piece begins)
    ends: float
    buffers: list[io.BytesIO]
    last: float = field(default_factory=time.monotonic)
    timer: asyncio.TimerHandle | None = None
    taken: bool = False  # its form is being answered


class Pieces:
    def __init__(self, room: int) -> None:
        self.room = room
        self._arriving: dict[str, _Arriving] = {}  # by user id

    def begin(
        self, user_id: str, files: list[tuple[str, int]], *, again: bool = False
    ) -> str | None:
        """The id of a new upload of `files` (name, size), or None when there is no room for it.
        It takes the place of an earlier one of this person (a page that was reloaded), but not of
        one whose form is being answered, nor, when a page begins `again`, of another tab's."""
        old = self._arriving.get(user_id)
        if old is not None:
            if old.taken or (again and time.monotonic() - old.last < QUIET_S):
                return None
            self.drop(user_id)
        held = sum(size for one in self._arriving.values() for _, size in one.sizes)
        if held + sum(size for _, size in files) > self.room:
            return None
        new = _Arriving(
            id=secrets.token_urlsafe(24),
            sizes=files,
            missing={
                (number, at)
                for number, (_, size) in enumerate(files)
                for at in range(0, size, PIECE_BYTES)
            },
            ends=time.monotonic() + LONGEST_S,
            buffers=[io.BytesIO() for _ in files],
        )
        self._arriving[user_id] = new
        self._wait(user_id, new)
        return new.id

    def _wait(self, user_id: str, one: _Arriving) -> None:
        if one.timer is not None:
            one.timer.cancel()
        after = min(KEEP_S, one.ends - time.monotonic())
        one.timer = asyncio.get_running_loop().call_later(after, self.drop, user_id)

    def _find(self, user_id: str, sent: str) -> _Arriving | None:
        one = self._arriving.get(user_id)
        return one if one is not None and one.id == sent else None

    def put(self, user_id: str, sent: str, number: int, at: int, piece: bytes) -> bool | None:
        """Take one piece. False when it is none of this upload's, None when there is no such
        upload (any more). One that is here already is True and changes nothing: its answer was
        lost."""
        one = self._find(user_id, sent)
        if one is None:
            return None
        if not 0 <= number < len(one.sizes):
            return False
        size = one.sizes[number][1]
        if at not in range(0, size, PIECE_BYTES) or len(piece) != min(PIECE_BYTES, size - at):
            return False
        if (number, at) in one.missing:
            one.buffers[number].seek(at)
            one.buffers[number].write(piece)
            one.missing.discard((number, at))
            one.last = time.monotonic()
            self._wait(user_id, one)
        return True

    def take(self, user_id: str, sent: str) -> list[UploadedFile] | None:
        """The files of an upload that is whole, else None. They stay counted here until `drop`.
        `getvalue` hands out the buffer itself, not a copy (`uploads._body_of`)."""
        one = self._find(user_id, sent)
        if one is None or one.missing or one.taken:
            return None
        one.taken = True
        if one.timer is not None:
            one.timer.cancel()
        return [
            UploadedFile(name, buffer.getvalue())
            for (name, _), buffer in zip(one.sizes, one.buffers, strict=True)
        ]

    def answered(self, user_id: str) -> None:
        """The form of an upload was answered: what `take` gave is no longer needed."""
        one = self._arriving.get(user_id)
        if one is not None and one.taken:
            self.drop(user_id)

    def drop(self, user_id: str) -> None:
        one = self._arriving.pop(user_id, None)
        if one is not None and one.timer is not None:
            one.timer.cancel()
