"""What `readablestem convert` keeps between runs, and how Ctrl+C ends one.

`KeptAnswers` is the `pipeline.run.StepCache` of the command line: each answer of the model that a
conversion could use is one file in `$XDG_CACHE_HOME/readablestem/answers` (`~/.cache` without it),
under the keys the site uses (`web.step_cache`). The files hold the document's text, so the folder
is the user's alone (0700, each file 0600) and a file is deleted 7 days after it was written, by the
next `convert`. A file that cannot be read or written is a question asked again, never an error.

Ctrl+C (`ends_on_ctrl_c`): requests that are out are paid for whether or not their answers arrive,
so the first press sends no more, waits for those, keeps them and ends the command; the second ends
it at once.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import signal
import stat
import sys
import tempfile
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

from readablestem.core.budget import InMemorySpendGuard, Reservation
from readablestem.core.paths import cache_dir
from readablestem.core.types import Element, Fix, ModelCall

KEPT_DAYS = 7
# The names this module gives its files; the second is one that was not finished.
_OURS = re.compile(r"[0-9a-f]{64}(\.json|\.\w+\.tmp)")


class KeptAnswers:
    """`StepCache` over files. Making one deletes the files that are too old. `fresh`: nothing is
    given back, and the new answers take the place of the old."""

    def __init__(self, *, fresh: bool = False) -> None:
        self.folder = cache_dir("answers")
        self._fresh = fresh
        self._this_run: set[Path] = set()  # written by this run: not given back to it
        self.closed = False  # the run is being stopped: an answer kept before stays
        self.written = 0
        self.reused = 0
        self.reused_usd = 0.0  # what the answers given back had cost, and their requests
        self.reused_calls = 0
        self._delete_old()

    def lookup(self, element: Element, key: str) -> Fix | None:
        try:
            fix = Fix.model_validate(self._read(self._path(key, element)))
        except ValueError:  # none, damaged, or written by another version
            return None
        if fix.element_id != element.id or fix.kind != element.kind:
            return None
        self._count(fix.calls)
        return fix

    def store(self, element: Element, key: str, fix: Fix) -> None:
        self._write(self._path(key, element), fix.model_dump(mode="json"))

    def answer(self, key: str) -> dict[str, Any] | None:
        path = self._path(key)
        row = None if path in self._this_run else self._read(path)
        try:
            call = ModelCall.model_validate(row["call"]) if row else None
        except (KeyError, ValueError):
            call = None
        if call is None:
            return None
        self._count([call])
        return row

    def keep(self, key: str, row: dict[str, Any]) -> None:
        path = self._path(key)
        if row:
            self._write(path, row)
        elif not self.closed:  # nothing could be made of the answer: the question is asked again
            self._this_run.add(path)
            with contextlib.suppress(OSError):
                path.unlink()

    def _path(self, key: str, element: Element | None = None) -> Path:
        name = key if element is None else f"{element.id}\n{key}"
        return self.folder / (hashlib.sha256(name.encode()).hexdigest() + ".json")

    def _count(self, calls: list[ModelCall]) -> None:
        self.reused += 1
        self.reused_usd += sum(c.cost_usd for c in calls)
        self.reused_calls += sum(not c.shared for c in calls)

    def _is_ours(self) -> bool:
        """Whether the folder is a folder of this user's, and no link to one."""
        found = self.folder.lstat()
        return stat.S_ISDIR(found.st_mode) and found.st_uid == os.geteuid()

    def _read(self, path: Path) -> dict[str, Any] | None:
        try:
            if self._fresh or not self._is_ours():
                return None
            row = json.loads(path.read_bytes())
        except (OSError, ValueError):
            return None
        return row if isinstance(row, dict) else None

    def _write(self, path: Path, row: dict[str, Any]) -> None:
        self._this_run.add(path)
        try:
            self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not self._is_ours():
                return
            if self.folder.stat().st_mode & 0o077:
                self.folder.chmod(0o700)
            # (`mkstemp` makes a file only its owner can read.)
            handle, name = tempfile.mkstemp(".tmp", path.stem + ".", self.folder)
            try:
                with open(handle, "w", encoding="utf-8") as file:
                    json.dump(row, file)
                os.replace(name, path)
            except BaseException:
                os.unlink(name)
                raise
        except (OSError, ValueError):
            return
        self.written += 1

    def _delete_old(self) -> None:
        with contextlib.suppress(OSError):
            if not self._is_ours():
                return
            for entry in os.scandir(self.folder):
                with contextlib.suppress(OSError):
                    if (
                        _OURS.fullmatch(entry.name)
                        and entry.is_file(follow_symlinks=False)
                        and entry.stat(follow_symlinks=False).st_mtime
                        < time.time() - KEPT_DAYS * 86400
                    ):
                        os.unlink(entry.path)


class StoppableGuard(InMemorySpendGuard):
    """The spend cap of a run that Ctrl+C can stop: no request goes out without a reservation, a
    repeated one included, so refusing them all is what sends nothing new."""

    stopping = False

    def reserve(self, amount_usd: float) -> Reservation:
        if self.stopping:
            raise KeyboardInterrupt  # (no step takes this one for its own failure)
        return super().reserve(amount_usd)

    def in_flight(self) -> int:
        return len(self._held)  # (no lock: the signal may have come while this thread had it)


def _say(text: str) -> None:
    """A line on stderr. Not by `print`: the signal may have come in the middle of one. In a pipe
    (`2>&1 | tee log`) the reader may have ended by the same Ctrl+C: this command still has to end
    by the signal, or a loop over files goes on to the next."""
    with contextlib.suppress(OSError):
        os.write(2, f"{text}\n".encode())


@contextlib.contextmanager
def ends_on_ctrl_c(guard: StoppableGuard, kept: KeptAnswers) -> Generator[None]:
    """Ctrl+C within the block, as the module says. The command then ends by the signal itself, as
    it does without this (exit status 130 in a shell, and a loop over files stops too)."""

    def pressed(signum: int, _frame: object) -> None:
        signal.signal(signum, signal.SIG_DFL)  # the next press ends the process, whatever it does
        guard.stopping = kept.closed = True
        if waiting := guard.in_flight():
            answers = "1 answer that is" if waiting == 1 else f"{waiting} answers that are"
            _say(f"\nStopping: waiting for {answers} already paid for. Ctrl+C again stops now.")
        raise KeyboardInterrupt

    before = signal.getsignal(signal.SIGINT)
    if before is not signal.SIG_IGN:  # (a job a script put in the background has it ignored)
        signal.signal(signal.SIGINT, pressed)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)
        if guard.stopping:
            _say(
                f"Stopped. Paid ${guard.spent_usd():.4f}. New answers kept for the next run: "
                f"{kept.written}."
            )
            sys.excepthook = lambda *_: None  # (the line above says it, not a traceback)
            raise KeyboardInterrupt
