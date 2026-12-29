"""The child that answers one question about a PDF (`web.pdf_probe`), and the one that waits for it.

A `pdf_probe` child is a new process for each question, confined before it reads anything
(`sandbox.confined`). Nearly all of the time a small question takes is its start: the launcher, the
interpreter, loading MuPDF. So the web server keeps one child that has done all that and waits
(`pdf_probe wait`), and a question is handed to it when there is one. It is the same command through
the same `sandbox.confined`, it is told one question and given one file, and it ends: a child is
never used twice, and none is made from another.

`child` is the way in, for every caller. What a caller has with a child started for it, it has with
one that waited: its stdin, its stdout, its exit status, and the caller's own limits, which start
when `child` gives it over.

- One waits. The next is started when a question has been answered, not while it is worked on. Of
  several questions at once the others start their children themselves, as without this module.
- Only `readablestem serve` has one (`web.app.served_app`), from its start to its
  stop. The command line, the hourly jobs, a conversion's child and the tests start every child when
  they need it. So does a machine that cannot confine one (`sandbox.confinement_available`).
- The question goes over first, and the child says it has it (`pdf_probe.TAKEN`). Only then is
  the PDF sent. A child that says nothing (it was killed while it waited, it never started) has seen
  nothing of the file, and the question goes to a child started for it. From then on what becomes
  of the child is the file's own answer: a file that kills one is not tried on a second.
- It ends with the server, however that ends: its stdin closes, and the launcher watches the
  server's pid.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import select
import subprocess
import sys
import threading
from collections.abc import Generator

from readablestem.core import sandbox, structure_move
from readablestem.core.childenv import child_env
from readablestem.web.logsafe import log_exception
from readablestem.web.pdf_probe import TAKEN

logger = logging.getLogger(__name__)

# How long a child may take to say it has the question. One that is still starting says it when it
# is done, sooner than a new one would; only one that is stuck takes this long.
TAKEN_WITHIN_S = 5.0


@contextlib.contextmanager
def child(args: list[str], *, moved: bool) -> Generator[subprocess.Popen[bytes]]:
    """A confined `pdf_probe` child that has `args` and waits for its PDF on stdin: the one that
    waited, or one started now. `moved`: the server vouches that the PDF it gets is
    `structure_move.Moved`. The child is ended and reaped when the block ends. MuPDF's own messages
    (stderr) are discarded, never logged: they can quote the PDF. Raises `OSError` where no child
    can start."""
    try:
        waited = WAITING.take(args, moved)
        with waited or _started(args, child_env(moved=moved)) as proc:
            try:
                yield proc
            finally:
                sandbox.stop(proc)  # one that is done is not touched
    finally:
        WAITING.fill()


def run(
    args: list[str],
    data: bytes,
    timeout_s: float,
    *,
    max_output: int = sandbox.MAX_CONFINED_OUTPUT,
) -> tuple[int, bytes]:
    """`(exit status, stdout)` of a `child` that reads `data` to its end. Raises what
    `sandbox.run_confined` raises: `TimeoutExpired`, and `OSError` (`TooMuchOutput` is one)."""
    with child(args, moved=isinstance(data, structure_move.Moved)) as proc:
        out = sandbox.exchange(proc, data, timeout_s, max_output=max_output)
        return proc.returncode, out


@contextlib.contextmanager
def _started(args: list[str], env: dict[str, str]) -> Generator[subprocess.Popen[bytes]]:
    command = [sys.executable, "-m", "readablestem.web.pdf_probe", *args]
    with (
        sandbox.confined(command, env) as (argv, environment),
        subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=environment,
        ) as proc,
    ):
        yield proc


class _Waiter:
    """One child in the mode `wait`, from its start to its end."""

    def __init__(self) -> None:
        self._held = _started(["wait"], child_env())
        self._proc = self._held.__enter__()

    def __enter__(self) -> subprocess.Popen[bytes]:
        return self._proc

    def __exit__(self, *_: object) -> None:
        sandbox.stop(self._proc)
        self._held.__exit__(None, None, None)

    def has_taken(self, question: bytes) -> bool:
        """Whether the child says it has `question`."""
        proc = self._proc
        assert proc.stdin is not None and proc.stdout is not None
        try:
            os.write(proc.stdin.fileno(), question)
        except OSError:  # it is gone
            return False
        said = select.poll()  # (not `select`: a busy server's descriptors go past 1024)
        said.register(proc.stdout.fileno(), select.POLLIN)
        return bool(said.poll(TAKEN_WITHIN_S * 1000)) and os.read(proc.stdout.fileno(), 1) == TAKEN


class Waiting:
    """The place for the one child that waits. Closed, as it is until `open`, it stays empty."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._open = False
        self._waiter: _Waiter | None = None

    def open(self) -> None:
        """Keep a child waiting from now on: the web server runs."""
        self._open = sandbox.confinement_available()
        self.fill()

    def close(self) -> None:
        """End the child that waits, and start no other: the server stops."""
        with self._lock:
            self._open = False
            waiter, self._waiter = self._waiter, None
        if waiter is not None:
            waiter.__exit__()

    def fill(self) -> None:
        """Start the next child, on a thread of its own: nobody waits for it to start."""
        if self._open and self._waiter is None:
            with contextlib.suppress(RuntimeError):  # no thread can start: the next question tries
                threading.Thread(target=self._start, name="next-child", daemon=True).start()

    def _start(self) -> None:
        with self._lock:
            if not self._open or self._waiter is not None:
                return
            try:
                self._waiter = _Waiter()
            except OSError as exc:  # no room for a process or its folder: the next question tries
                log_exception(logger, "waiting_child_failed", exc)

    def take(self, args: list[str], moved: bool) -> _Waiter | None:
        """The child that waited, now with this question; None where there is none to be had."""
        question = json.dumps({"args": args, "moved": moved}).encode() + b"\n"
        if len(question) > select.PIPE_BUF:  # more than is sure to be written without waiting
            return None
        with self._lock:
            waiter, self._waiter = self._waiter, None
        if waiter is None or waiter.has_taken(question):
            return waiter
        waiter.__exit__()
        return None


WAITING = Waiting()
