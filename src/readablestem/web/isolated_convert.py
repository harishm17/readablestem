"""Run one conversion in a child process the worker can kill.

`convert_isolated` has the signature of `pipeline.run.convert_pdf` (plus `cancelled`,
`limit_s` and, for tests, `fault`), so it is the worker's converter (`web.worker.
default_converter`). It starts `web.conversion_child`, which runs the whole conversion, and
answers what the child asks of the outside world on the calling thread and a thread per
model request:

- Model requests and the spend reservations behind them: the parent's real
  client, with the job's `JobBudget` on the job's row. The child holds no key, so spend
  accounting is exactly what it was; a model call that is still running when the child is
  killed finishes and settles in the parent as an abandoned conversion's did. A process that is
  told to stop waits for those (`wait_for_answers`, `web.worker.Workers.stop`).
- The answers kept for the next try (`StepCache.keep`): the parent's own copy of what the model
  said, under the key it works out from the request it sent (`_hold_answer`). The child says only
  which of its questions was answered well enough to keep. An answer that arrives once the child
  is gone is kept too, if the child had asked the cache for it (`DbStepCache.keep_late`).
- Progress, stage progress and the step cache: the worker's callbacks, so every database
  write is the parent's. A callback that raises (the job is no longer ours) kills the
  child and the exception propagates, as it aborted `convert_pdf` before.

Why the whole conversion and not only the MuPDF calls: MuPDF is used on every page by
the reading of its facts, page typing, the text pass, tagged structure, source
facts and every crop, and those calls are interleaved with the model steps (a crop is cut,
its step is submitted, the next crop is cut). A boundary at the PDF calls would mean
sending page objects, which cannot cross a process. The boundary at the model client
carries only plain data (requests, answers, results as JSON).

Outcomes, mapped to `Job.error_code` by `web.worker.error_code_for`:

- the child answers: the result, or the error it ended with (`PdfRefused`, `BudgetExceeded`,
  `ConfigError`, `UnknownModelError` raised again here; any other error "internal_error");
- the child dies of a signal or exits without an answer (MuPDF aborting, a segfault):
  `ConversionCrashed`, "conversion_crashed";
- it runs out of memory under its own address-space cap (`MemoryError`): `ConversionOom`,
  "conversion_oom";
- it is killed from outside (SIGKILL this process did not send, SIGTERM, SIGHUP, SIGINT: the
  kernel's OOM killer with other work on the host, an operator, the host stopping it): run once
  more, and if that is killed too, `ConversionInterrupted`, "conversion_interrupted", the
  service's side, offered "Try again". Only when the cgroup's OOM-kill counter rose for both
  runs is it the file's size: `ConversionOom`;
- it runs past `limit_s` (the worker's own limit cancels it first; this is for other callers)
  or the CPU limit: `ConversionTimeout`, "timeout";
- it cannot start, or cannot read a message this process sent it (it says which, by the
  exception's type): `ConversionUnavailable`, "conversion_unavailable", the service's fault;
- its answer is more than this process takes (`MAX_KEPT_BYTES`: a hundred photographed pages can
  be): `ConversionTooLarge`, "result_too_large";
- the worker cancels the attempt (deleted, taken over, shutting down): the child is killed
  within `POLL_S` and `BudgetExceeded("cancelled")` is raised.

None of the others is retried here: a PDF that crashes MuPDF will crash it again, and the job is
failed at once instead of waiting for three lease expiries. A person may use "Try again"
(at most 3 tries a job, `web.retry`), which is a conscious choice.

The child's limits: address space `Settings.conversion_memory_mb` plus twice the PDF's
size, CPU time `CPU_FACTOR` times `limit_s` (a backstop; the wall-clock limit is the
parent's), no core file, death with the parent. Its environment has no keys or tokens
(`core.childenv`).
"""

from __future__ import annotations

import dataclasses
import importlib
import itertools
import json
import logging
import math
import os
import pickle
import queue
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import Counter
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager, suppress
from typing import TYPE_CHECKING, Any, NamedTuple, get_args

from pydantic import BaseModel, SecretStr

from readablestem.config import ConfigError, Settings
from readablestem.core import sandbox, structure_move, triage
from readablestem.core.budget import BudgetExceeded
from readablestem.core.childenv import child_env
from readablestem.core.types import (
    ConversionOptions,
    ConversionOutput,
    DocumentResult,
    Kind,
    ModelCall,
    ProgressEvent,
    Step,
    StepFacts,
    TagFacts,
)
from readablestem.core.untrusted import validator
from readablestem.source import envelope as source_envelope
from readablestem.web import conversion_child as protocol
from readablestem.web.fair_queue import FULL_DOCUMENTS
from readablestem.web.logsafe import log_event
from readablestem.web.pdf_probe import MOVE_MEMORY_PER_BYTE

if TYPE_CHECKING:
    from readablestem.models.base import VisionClient, VisionRequest
    from readablestem.pipeline.run import ProgressFn, StageProgressFn, StepCache
    from readablestem.web.step_cache import DbStepCache

logger = logging.getLogger(__name__)

# How often the parent looks at the cancel flag and the clock while the child works.
POLL_S = 0.2
# CPU seconds the child may use per second of the job's wall-clock limit: a backstop, since a
# conversion waits on the API most of the time.
CPU_FACTOR = 4.0
# The converter's own wall-clock limit is this much past `limit_s`, so the worker's limit,
# which records the failure as "timeout", always fires first.
DEADLINE_SLACK_S = 5.0
REAP_WAIT_S = 5.0
# How long the child may take to read one answer. Its reader does nothing else, so a child that
# does not is broken or hostile, and the loop that answers it is the one that ends it.
REPLY_LIMIT_S = 60.0
# Environment the child needs besides `core.childenv`.
_EXTRA_ENV = (sandbox.BACKEND_ENV,)
# Settings the child does not get: where the database is, and who the people are.
_NOT_FOR_CHILD = frozenset({"database_url", "admin_emails"})
# Bounds on what a model request from the child may ask the parent to send.
MAX_IMAGES_PER_REQUEST = 32
# Its JSON: the instructions and the words of a page, 22 KB at most in the documents measured.
MAX_REQUEST_JSON_BYTES = 1024 * 1024
# The longest code or element id of a reported pair the parent logs.
MAX_REPORTED_CHARS = 120
# The longest name of a picture: what its column holds (`db.Blob.element_id`).
MAX_NAME_CHARS = 64
# Requests the child may have open at once: twice the steps it runs at once (a pass has its
# own pool), at least this many; more
# is not the pipeline, and each costs a thread here.
MIN_IN_FLIGHT = 4
# What the parent holds of the child's output at once (queued, being read, being handled).
HELD_BYTES = protocol.MAX_FRAME_BYTES
# What the parent takes of one result in all: the crops it keeps until the job is stored, and
# whatever is held beside them. Making the finished page of 100 photographed pages (383 MB of
# crops) took 2.2 GB in this process and its child, and each MB of crops adds 4.4 MB. So this much
# takes 2.3 GB, and 3.6 GB with a short photographed document finishing beside it, which fits in
# production's 8 GB with the other uses of this process (0.9 GB): docs/deploy-railway.md,
# "Memory, CPU and request size".
MAX_KEPT_BYTES = 400 * 1024 * 1024
# The most the JSON of one message may be, where the page in it only names its pictures.
MAX_JSON_BYTES = 64 * 1024 * 1024
# The most lists and objects it may hold, counted by their opening brackets (`_containers`): these
# are what JSON takes its memory for once read, up to 1,050 bytes each (small right objects,
# measured). This many take 1.5 GB with the rest of the 64 MB in names and texts, and about twice
# that while the result is stored. Results dense with formulas or tables have at most 0.85 million
# in 64 MB, so an honest one meets the limit in bytes first.
MAX_JSON_CONTAINERS = 1_000_000
# The same for one progress event: the worker keeps the latest of each stage until the job ends.
MAX_EVENT_JSON_BYTES = 4 * 1024 * 1024
# The modules whose pydantic models are what a step asks a model for.
_SCHEMA_MODULES = frozenset(
    f"readablestem.pipeline.{name}"
    for name in (
        "equation_step",
        "figure_step",
        "page_turn",
    )
)
# How long a child that closed its socket may take to exit before it is called stuck.
EXIT_WAIT_S = 2.0
CHECK_TIMEOUT_S = 90.0
MAX_OUTPUT_TOKENS = 64_000
_STEPS = frozenset(get_args(Step))
_DETAILS = frozenset({"low", "high", "auto"})


class ConversionFailed(Exception):
    """The child could not finish. `code` becomes `Job.error_code`; `detail`, for a source
    that would lose content, the names that stopped it (`Job.error_detail`)."""

    code = "internal_error"
    detail: dict[str, Any] | None = None


def _source_detail(raw: object) -> dict[str, Any] | None:
    """The child's `detail` for a stopped source, rebuilt from what is expected only: at most
    20 items of name, file and line, a count of the rest, and the words `views` picks the
    sentence by (`source.report.stop`, `source.convert`). Every string printable and at most 120
    characters (`source.report.clean`)."""
    from readablestem.source.report import MAX_DETAIL_ITEMS, clean

    if not isinstance(raw, dict):
        return None
    items = []
    for item in (raw.get("items") or [])[:MAX_DETAIL_ITEMS]:
        if not isinstance(item, dict):
            continue
        line = item.get("line")
        items.append(
            {
                "name": clean(str(item.get("name") or "")),
                "file": clean(str(item.get("file") or "")),
                "line": line if isinstance(line, int) and not isinstance(line, bool) else None,
            }
        )
    more = raw.get("more")
    detail: dict[str, Any] = {
        "items": items,
        "more": more if isinstance(more, int) and not isinstance(more, bool) and more > 0 else 0,
    }
    for key in ("class", "package", "origin", "character", "limit", "kind"):
        value = raw.get(key)
        if isinstance(value, str):
            detail[key] = clean(value)
    return detail


class ConversionCrashed(ConversionFailed):
    """The child died of a signal or exited without an answer (MuPDF aborted, say)."""

    code = "conversion_crashed"


class ConversionOom(ConversionFailed):
    """The child ran out of memory."""

    code = "conversion_oom"


class ConversionInterrupted(ConversionFailed):
    """The child was killed by a signal this process did not send (SIGKILL, SIGTERM, ...): the
    kernel's OOM killer with other work on the host using the memory, an operator, the host
    stopping it. Not the file's fault: `convert_isolated` runs the conversion once more, and a
    second kill fails the job with a code "Try again" is offered for (the model's answers are
    in the step cache)."""

    code = "conversion_interrupted"

    def __init__(self, message: str, *, oom_killed: bool = False) -> None:
        super().__init__(message)
        # The cgroup's OOM-kill counter rose while the child ran (False when it did not, or
        # cannot be read).
        self.oom_killed = oom_killed


class ConversionUnavailable(ConversionFailed):
    """The child could not start (an import failed, a library or the model file is missing),
    or could not read what this process sent it: the service's fault, not the PDF's. Worth
    trying again once it is fixed."""

    code = "conversion_unavailable"


class ConversionTimeout(ConversionFailed):
    """The child ran past its time (wall clock or CPU)."""

    code = "timeout"


class ConversionTooLarge(ConversionFailed):
    """The child's answer is more than this process takes (`MAX_KEPT_BYTES`, a frame over
    `MAX_FRAME_BYTES`, more parts than `MAX_PARTS`): the document has too many large pictures,
    and in smaller parts each has a limit of its own."""

    code = "result_too_large"


class _Protocol(Exception):
    """The child sent something that is not the protocol."""


_EOF = object()


def settings_for_child(settings: Settings) -> dict[str, Any]:
    """The settings the child is built from: every field but the secrets (`SecretStr`) and
    the ones it has no use for. The child's `Settings` is made without validation or
    environment, so a missing secret is simply unset."""
    values: dict[str, Any] = {}
    for name in type(settings).model_fields:
        value = getattr(settings, name)
        if isinstance(value, SecretStr) or name in _NOT_FOR_CHILD:
            continue
        values[name] = value
    return values


def child_command(fd: int, memory_bytes: int, cpu_seconds: int) -> list[str]:
    return [
        sys.executable,
        "-m",
        "readablestem.web.conversion_child",
        str(fd),
        str(memory_bytes),
        str(cpu_seconds),
    ]


def child_environment() -> dict[str, str]:
    env = child_env()
    env.update({name: os.environ[name] for name in _EXTRA_ENV if name in os.environ})
    # child_env() already caps BLAS/OpenMP threads and glibc arenas (MALLOC_ARENA_MAX=2) for
    # every capped child; see core/childenv.py.
    return env


def _number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _valid[M: BaseModel](model: type[M], data: Any) -> M:
    try:
        return validator(model).validate_python(data)
    except ValueError:  # pydantic's ValidationError
        raise _Protocol(model.__name__) from None


def _containers(data: bytearray) -> int:
    """How many lists and objects this JSON holds, never fewer: a bracket in a text counts too."""
    return data.count(b"[") + data.count(b"{")


def _question_key(value: Any) -> str:
    """A page-level question's key as the child names it: a SHA-256 in hex, nothing else."""
    if not isinstance(value, str) or len(value) != 64 or set(value) - set("0123456789abcdef"):
        raise _Protocol("key")
    return value


def resolve_schema(name: str) -> type[BaseModel]:
    """The pydantic model a request names ("module:Qualname"): one the steps define
    (`_SCHEMA_MODULES`), nothing else."""
    module_name, _, qualname = name.partition(":")
    if module_name not in _SCHEMA_MODULES or not qualname or "." in qualname:
        raise _Protocol("schema")
    target: Any = getattr(importlib.import_module(module_name), qualname, None)
    if not (
        isinstance(target, type)
        and issubclass(target, BaseModel)
        and target.__module__ == module_name
    ):
        raise _Protocol("schema")
    return target


def allowed_models(settings: Settings) -> frozenset[str]:
    """The model names this deployment is configured with: every `*_model` setting, every
    step's, and the models they fall back to. A request for any other is not sent."""
    from readablestem.models.router import REFUSED_TEXT_MODEL

    names = {
        value
        for name in type(settings).model_fields
        if name.endswith("model") and isinstance(value := getattr(settings, name), str) and value
    }
    for first, second in settings.fallback_for.items():
        names.update((first, second))
    return frozenset(names | {settings.model_for("page_reader"), REFUSED_TEXT_MODEL})


_CGROUP_EVENTS = "/sys/fs/cgroup/memory.events"

# Signals the child does not send itself and this process sends only on cancel or timeout
# (which it handles before it asks how the child died): the host, an operator or the kernel's
# OOM killer. MuPDF's own deaths are SIGSEGV, SIGABRT or SIGBUS.
_KILLED_FROM_OUTSIDE = frozenset({signal.SIGKILL, signal.SIGTERM, signal.SIGHUP, signal.SIGINT})


def cgroup_oom_kills() -> int | None:
    """How many processes of this cgroup the kernel's OOM killer has killed (cgroup v2), or
    None when that cannot be read. Compared before and after a child dies: for the log, and to
    tell the OOM killer from another kill (`ConversionInterrupted.oom_killed`)."""
    try:
        with open(_CGROUP_EVENTS) as handle:
            for line in handle:
                name, _, value = line.partition(" ")
                if name == "oom_kill":
                    return int(value)
    except (OSError, ValueError):
        return None
    return None


def self_check(timeout_s: float = CHECK_TIMEOUT_S) -> bool:
    """Start a child that only imports what a conversion needs: True if it can. Logs the
    failure (the type of what failed is not known here; the exit status is)."""
    command = [sys.executable, "-m", "readablestem.web.conversion_child", "--check"]
    try:
        # confined as a conversion is: this also checks that the confinement lets it start
        done = sandbox.run_confined(command, child_environment(), b"", timeout_s)
    except (OSError, subprocess.TimeoutExpired) as exc:
        log_event(
            logger, "conversion_child_check_failed", logging.ERROR, error_type=type(exc).__name__
        )
        return False
    if done.returncode != 0:
        log_event(logger, "conversion_child_check_failed", logging.ERROR, exit_code=done.returncode)
        return False
    log_event(logger, "conversion_child_check_ok")
    return True


class _OpenRequests:
    """The model requests of this process's conversions that are not settled yet."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._count = 0

    def add(self, change: int) -> None:
        with self._changed:
            self._count += change
            self._changed.notify_all()

    def wait(self, until: float) -> tuple[int, int]:
        with self._changed:
            before = self._count
            self._changed.wait_for(lambda: self._count == 0, max(0.0, until - time.monotonic()))
            return before, self._count


_OPEN = _OpenRequests()


class Turns:
    """The requests this process has out, over all its conversions: at most `most` of one, and
    those of `FULL_DOCUMENTS` such documents in all. When all are taken, the next is for the
    conversion that began first, so a later one does not slow it down."""

    def __init__(self) -> None:
        self._changed = threading.Condition()
        self._out: Counter[int] = Counter()
        self._waiting: Counter[int] = Counter()

    @contextmanager
    def one(self, began: int, most: int) -> Generator[None]:
        """Wait for a turn, and have it. `began`: the conversion's number (`_NUMBERS`)."""

        def free() -> bool:
            if self._out[began] >= most or self._out.total() >= FULL_DOCUMENTS * most:
                return False
            return not any(i < began and self._out[i] < most for i in self._waiting)

        with self._changed:
            self._waiting[began] += 1
            self._changed.wait_for(free)
            self._less(self._waiting, began)
            self._out[began] += 1
        try:
            yield
        finally:
            with self._changed:
                self._less(self._out, began)

    def _less(self, counted: Counter[int], began: int) -> None:
        counted[began] -= 1
        if not counted[began]:
            del counted[began]
        self._changed.notify_all()


_TURNS = Turns()
_NUMBERS = itertools.count()
# A question's key is made from its decoded pictures (`models.question`): one at a time, for the
# memory a large one takes.
_KEYING = threading.Lock()


def wait_for_answers(until: float) -> None:
    """Wait until every model request already sent has its answer, its price and its place in the
    step cache, at most until `until` (`time.monotonic`). At once when none is open."""
    started = time.monotonic()
    waiting, left = _OPEN.wait(until)
    if waiting:
        seconds = round(time.monotonic() - started, 1)
        log_event(logger, "answers_waited_for", requests=waiting, left=left, seconds=seconds)


class _Ask(NamedTuple):
    """A checked request of the child, and the call of the real client that sends it."""

    request: VisionRequest
    schema: type[BaseModel] | None  # None: free text
    send: Callable[[], Any]


def _kept_row(value: Any) -> dict[str, Any] | None:
    """A client's answer as the step cache keeps it, or None when it is not one to keep
    (`pipeline.run._CachedClient` has the same rule)."""
    answer, call = value
    if answer is None or call.outcome != "ok":
        return None
    payload = {"text": answer} if isinstance(answer, str) else answer.model_dump(mode="json")
    return {"payload": payload, "call": call.model_dump(mode="json")}


class _Conversion:
    """One run of the child: its process, its socket and what it asks."""

    def __init__(
        self,
        pdf_bytes: bytes,
        *,
        settings: Settings,
        client: VisionClient,
        pages: list[int] | None,
        progress: ProgressFn | None,
        concurrency: int,
        notice: str | None,
        source_note: str | None,
        options: ConversionOptions | None,
        stage_progress: StageProgressFn | None,
        step_cache: StepCache | None,
        call_observer: Callable[[ModelCall], None] | None,
        tag_observer: Callable[[TagFacts], None] | None,
        cancelled: Callable[[], bool] | None,
        limit_s: float | None,
        pictures_by_name: bool = False,
        fault: str | None,
        fault_at: str,
    ) -> None:
        self.pdf = pdf_bytes
        self.moved = isinstance(pdf_bytes, structure_move.Moved)  # the server vouches for it
        self.settings = settings
        self.client = client
        self.pages = pages
        self.progress = progress
        self.concurrency = concurrency
        self.notice = notice
        self.source_note = source_note
        self.options = options
        self.stage_progress = stage_progress
        self.step_cache = step_cache
        self.call_observer = call_observer
        self.tag_observer = tag_observer
        self.cancelled = cancelled
        self.limit_s = limit_s
        self.fault = fault
        self.fault_at = fault_at
        self.pictures_by_name = pictures_by_name
        # What is held of the child's output is bounded in bytes (`_admit`): a child that
        # sends faster than the parent handles waits on its socket instead of filling this
        # process's memory.
        self.frames: queue.Queue[Any] = queue.Queue()
        self.held = 0
        self.asking = 0  # the images of model requests not answered yet, held beside those
        self.crops: dict[str, bytes] = {}  # the result's pictures so far, kept to the end
        self.turned_pdf: bytes | None = None  # the PDF with its scanned pages turned upright
        self.kept = 0  # the bytes of the frames they came in
        self.held_changed = threading.Condition()
        self.refused = False
        self.closed = threading.Event()
        self.models = allowed_models(settings)
        self.max_in_flight = max(MIN_IN_FLIGHT, 2 * concurrency)
        self.number = next(_NUMBERS)
        self.killed_before = cgroup_oom_kills()
        self.send_lock = threading.Lock()
        self.unread = False  # the child does not read its answers (`REPLY_LIMIT_S`)
        self.proc: subprocess.Popen[bytes] | None = None
        # The child's confinement (`sandbox.confined`), ended once the child is reaped.
        self.confinement = ExitStack()
        self.sock: socket.socket | None = None
        self.reaped = False
        self.in_flight = 0
        self.flight_lock = threading.Lock()
        # The model's answers the child has not said to keep yet, by the key worked out here, and
        # the keys the child has looked up: only such a question is ever looked up again.
        self.answered: dict[str, dict[str, Any]] = {}
        self.looked_up: set[str] = set()
        self.over = False  # the child is gone: an answer is kept as it arrives
        self.answers_lock = threading.Lock()
        self.exit_code: int | None = None

    # ------------------------------------------------------------------ the child

    def start(self) -> None:
        # bytes that are not vouched for are moved by the child (`core.structure_move`): it has
        # the room the upload's own child has for it (`pdf_probe.move_limit`)
        per_byte = 2 if self.moved else MOVE_MEMORY_PER_BYTE
        memory = self.settings.conversion_memory_mb * 1024 * 1024 + per_byte * len(self.pdf)
        cpu = 0 if self.limit_s is None else max(1, math.ceil(self.limit_s * CPU_FACTOR))
        mine, theirs = socket.socketpair()
        try:
            # no keys or secrets for the process that reads the PDF, and confined: no other
            # process's environment, no network. A LaTeX or Word source job runs its own sandbox
            # inside (`sandbox.confined`, `source`).
            argv, env = self.confinement.enter_context(
                sandbox.confined(
                    child_command(theirs.fileno(), memory, cpu),
                    child_environment(),
                    keep_fds=(theirs.fileno(),),
                    source=source_envelope.is_envelope(self.pdf),
                )
            )
            self.proc = subprocess.Popen(
                argv,
                pass_fds=(theirs.fileno(),),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,  # MuPDF's own messages are never logged
                stderr=subprocess.DEVNULL,
                env=env,
                start_new_session=True,  # its own process group, so the render probes go too
                close_fds=True,
            )
        except BaseException:
            mine.close()
            self.confinement.close()
            raise
        finally:
            theirs.close()
        self.sock = mine
        init = {
            "op": "init",
            "settings": settings_for_child(self.settings),
            "pages": self.pages,
            "concurrency": self.concurrency,
            "notice": self.notice,
            "source_note": self.source_note,
            "options": self.options,
            "progress": self.progress is not None,
            "stage_progress": self.stage_progress is not None,
            "step_cache": self.step_cache is not None,
            "call_observer": self.call_observer is not None,
            "tag_observer": self.tag_observer is not None,
            "fault": self.fault,
            "fault_at": self.fault_at,
            "moved": self.moved,
            "pictures_by_name": self.pictures_by_name,
        }
        threading.Thread(
            target=self._send_init, args=(init,), name="conversion-init", daemon=True
        ).start()
        threading.Thread(target=self._read, name="conversion-reader", daemon=True).start()

    def _send_init(self, init: dict[str, Any]) -> None:
        # On its own thread: a large PDF does not fit the socket's buffer, and the child
        # reads it only once it has started; the cancel flag is looked at meanwhile.
        with suppress(OSError):  # the child is gone: the reader sees the end
            self._send([pickle.dumps(init), self.pdf])

    def _read(self) -> None:
        sock = self.sock
        assert sock is not None
        most = MAX_JSON_BYTES if self.pictures_by_name else None
        try:
            while (
                parts := protocol.read_frame(sock, head_limit=most, admit=self._admit)
            ) is not None:
                self.frames.put((parts, protocol.held_size([len(p) for p in parts])))
        except ValueError:  # over a limit (`_admit`'s too), or not a frame
            self.refused = True
        except OSError as exc:  # the socket failed under the reader: the end, and why
            log_event(
                logger,
                "conversion_child_read_failed",
                logging.WARNING,
                error_type=type(exc).__name__,
                errno=exc.errno or 0,
            )
        self.frames.put(_EOF)

    def _admit(self, size: int) -> bool:
        """Wait until `size` more bytes of the child's output may be held; False once the
        run is over. A frame is always admitted when nothing else is held, unless it would take
        what is held and kept past `MAX_KEPT_BYTES`: ValueError, before any of it is read."""
        with self.held_changed:
            while (
                (held := self.held + self.asking)
                and held + size > HELD_BYTES
                and not self.closed.is_set()
            ):
                self.held_changed.wait(0.5)
            if self.closed.is_set():
                return False
            if self.kept + self.held + size > MAX_KEPT_BYTES:
                raise ValueError("answer too large")
            self.held += size
        return True

    def _release(self, size: int, *, kept: bool = False) -> None:
        with self.held_changed:
            self.held -= size
            if kept:
                self.kept += size
            self.held_changed.notify_all()

    def _send(self, parts: list[bytes], limit_s: float | None = None) -> None:
        """Send the child one frame. With `limit_s`, TimeoutError (and `unread`) when it has not
        read it by then, or once the conversion is cancelled while it does not."""
        sock = self.sock
        if sock is None:
            raise OSError("closed")
        give_up = None
        if limit_s is not None:
            deadline = time.monotonic() + limit_s

            def give_up() -> bool:
                cancelled = self.cancelled is not None and self.cancelled()
                return cancelled or time.monotonic() > deadline

        while not self.send_lock.acquire(timeout=-1 if give_up is None else POLL_S):
            if give_up is not None and give_up():  # an earlier message is not read
                self.unread = True
                raise TimeoutError("the child does not read")
        try:
            if self.unread:
                raise TimeoutError("the child does not read")
            protocol.write_frame(sock, parts, give_up=give_up)
        except TimeoutError:  # part of the frame went: nothing after it can be read
            self.unread = True  # `run` ends the child
            raise
        finally:
            self.send_lock.release()

    def _reply(self, ident: int, *, value: Any = None, error: protocol.ErrorWire | None = None):
        try:
            message = (
                {"id": ident, "value": value} if error is None else {"id": ident, "error": error}
            )
            try:
                data = pickle.dumps(message)
            except Exception as exc:  # an answer that cannot be sent is a failed request
                data = pickle.dumps({"id": ident, "error": protocol.error_to_wire(exc)})
            self._send([data], REPLY_LIMIT_S)
        except OSError:
            pass  # the child was killed while the request ran, or does not read (`unread`)

    def kill_group(self) -> None:
        """End the child and everything it started (`sandbox.stop`: its supervisor kills and
        reaps them, the group kill is the backstop), and reap it."""
        if self.proc is not None:
            sandbox.stop(self.proc, group=True)

    def reap(self) -> int | None:
        """Kill the child's process group, wait for the child, close the socket. Returns
        its exit status (negative: the signal)."""
        proc, sock = self.proc, self.sock
        self.closed.set()
        with self.held_changed:
            self.held_changed.notify_all()
        if proc is not None and not self.reaped:
            self.kill_group()
            try:
                self.exit_code = proc.wait(timeout=REAP_WAIT_S)
                self.reaped = True
            except subprocess.TimeoutExpired:
                log_event(logger, "conversion_child_unreaped", logging.ERROR)
        if sock is not None:
            with suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            sock.close()
        if self.reaped:  # its private folder goes once nothing of it can write there
            self.confinement.close()
        return self.exit_code

    # ------------------------------------------------------------------ the loop

    def run(self) -> ConversionOutput:
        output = None
        try:
            self.start()
            deadline = (
                None if self.limit_s is None else time.monotonic() + self.limit_s + DEADLINE_SLACK_S
            )
            while True:
                if self.cancelled is not None and self.cancelled():
                    raise BudgetExceeded("cancelled", "the document was deleted or taken over")
                if deadline is not None and time.monotonic() > deadline:
                    log_event(logger, "conversion_child_timeout", logging.WARNING)
                    raise ConversionTimeout("the conversion ran past its time limit")
                if self.unread:
                    log_event(logger, "conversion_child_protocol", logging.ERROR, what="unread")
                    raise ConversionCrashed("the child does not read its answers")
                try:
                    item = self.frames.get(timeout=POLL_S)
                except queue.Empty:
                    continue
                if item is _EOF:
                    raise self._ended()
                parts, size = item
                held = len(self.crops), self.turned_pdf
                try:
                    output = self._handle(parts)
                except _Protocol as exc:
                    log_event(logger, "conversion_child_protocol", logging.ERROR, what=str(exc))
                    raise ConversionCrashed("the child broke the protocol") from None
                finally:
                    del item, parts  # (the next wait would hold the frame beside its crops)
                    self._release(size, kept=held != (len(self.crops), self.turned_pdf))
                if output is not None:
                    return output
        finally:
            # the output has its own; a failure's traceback holds this object
            self.crops, self.turned_pdf = {}, None
            self.reap()
            self._keep_unclaimed(finished=output is not None)

    def _ended(self) -> ConversionFailed:
        """The child closed its end without a last frame: say why, by how it died."""
        code: int | None = None
        if self.proc is not None:
            try:
                code = self.proc.wait(timeout=EXIT_WAIT_S)
                self.reaped, self.exit_code = True, code
            except subprocess.TimeoutExpired:
                pass  # closed its socket and did not exit: `reap` kills it
        self.kill_group()  # whatever it started (the render probes) goes with it
        self.reap()
        if self.refused:
            return self._too_large()
        if code is not None and code < 0:
            number = -code
            kills = cgroup_oom_kills()
            more = (
                None if kills is None or self.killed_before is None else kills - self.killed_before
            )
            log_event(
                logger,
                "conversion_child_died",
                logging.WARNING,
                signal=number,
                cgroup_oom_kills=more,
            )
            if number in _KILLED_FROM_OUTSIDE:
                return ConversionInterrupted(
                    "the child was killed from outside", oom_killed=bool(more)
                )
            if number == signal.SIGXCPU:
                return ConversionTimeout("the child used up its CPU time")
        else:
            log_event(logger, "conversion_child_died", logging.WARNING, exit_code=code)
            if code == protocol.EXIT_OOM:
                return ConversionOom("the child ran out of memory")
            if code in (1, protocol.EXIT_BROKEN):  # the child, not the PDF
                log_event(logger, "conversion_child_unavailable", logging.ERROR, exit_code=code)
                return ConversionUnavailable("the child could not run")
        return ConversionCrashed("the child ended without an answer")

    @staticmethod
    def _too_large() -> ConversionTooLarge:
        log_event(logger, "conversion_child_frame_refused", logging.ERROR)
        return ConversionTooLarge("the child sent more than a result may be")

    # ------------------------------------------------------------------ messages

    def _handle(self, parts: list[bytearray]) -> ConversionOutput | None:
        """One frame of the child. Returns the output for the last one; raises what ended
        the conversion. Raises `_Protocol` for anything malformed: only the reading of the
        frame is covered by that, not what the callbacks do with it."""
        if _containers(parts[0]) > MAX_JSON_CONTAINERS:
            raise self._too_large()
        try:
            header = json.loads(parts[0])
            blobs = [bytes(p) for p in parts[1:]]
            action = self._parse(header["op"], header, blobs, json_bytes=len(parts[0]))
        except (KeyError, TypeError, IndexError, AttributeError, ValueError) as exc:
            raise _Protocol(type(exc).__name__) from None
        return action()

    def _parse(
        self, op: str, header: dict[str, Any], blobs: list[bytes], *, json_bytes: int
    ) -> Callable[[], ConversionOutput | None]:
        """Check one frame and say what to do about it (a function to call): nothing here
        calls out. Raises `_Protocol`, or what reading a missing or misshapen field raises."""
        if op == "model":
            if not isinstance(header["id"], int):
                raise _Protocol("id")
            return lambda: self._spawn(header, blobs, json_bytes)
        if op == "progress":
            done, total, ident = header["done"], header["total"], header["id"]
            ok = all(isinstance(n, int) and not isinstance(n, bool) for n in (done, total, ident))
            if not ok or not 0 <= done <= total <= self.settings.max_pages_per_job:
                raise _Protocol("progress")
            return lambda: self._progressed(done, total, ident)
        if op == "stage":
            if json_bytes > MAX_EVENT_JSON_BYTES:
                raise _Protocol("stage")
            event, ident = _valid(ProgressEvent, header["event"]), header["id"]
            return lambda: self._staged(event, ident)
        if op == "cache_answer":
            key, ident = _question_key(header["key"]), header["id"]
            return lambda: self._answer(key, ident)
        if op == "cache_keep":
            key, ident = _question_key(header["key"]), header["id"]
            forget = header["forget"]
            if not isinstance(forget, bool):
                raise _Protocol("cache_keep")
            return lambda: self._keep(key, forget, ident)
        if op == "observe":
            call = _valid(ModelCall, header["call"])
            return lambda: self._observed(call)
        if op == "reported":
            kind, code, element = Kind(header["kind"]), header["code"], header["element"]
            if not isinstance(code, str) or not (element is None or isinstance(element, str)):
                raise _Protocol("reported")
            return lambda: self._reported(kind, code[:MAX_REPORTED_CHARS], element)
        if op == "tags":
            unsaid = _valid(TagFacts, header["facts"])
            return lambda: self._tagged(unsaid)
        if op == "crops":
            crops = self._new_crops(header["ids"], blobs)
            return lambda: self.crops.update(crops)
        if op == "turned_pdf":
            (turned,) = blobs
            if (
                self.turned_pdf is not None
                or not turned.startswith(b"%PDF-")
                or len(turned) > structure_move.moved_cap(len(self.pdf))
            ):
                raise _Protocol("turned_pdf")
            return lambda: setattr(self, "turned_pdf", turned)
        if op == "done":
            output = self._done(header)
            return lambda: output
        if op == "error":
            failure = self._error(header)
            return lambda: self._fail(failure)
        raise _Protocol("op")

    @staticmethod
    def _fail(failure: Exception) -> None:
        raise failure

    def _spawn(self, header: dict[str, Any], images: list[bytes], json_bytes: int) -> None:
        """Ask the model on a thread of its own. Until it has answered, no more is read of the
        child than fits beside the request (`_admit`): many can be open, each with as many
        pictures as a frame holds. What is kept of its JSON is what is asked, not what was read."""
        ident = header["id"]
        try:
            if json_bytes > MAX_REQUEST_JSON_BYTES:
                raise _Protocol("request")
            ask = self._question(header, images)
        except Exception as exc:
            self._reply(ident, error=protocol.error_to_wire(exc))
            return
        with self.flight_lock:
            if self.in_flight >= self.max_in_flight:
                raise _Protocol("flood")
            self.in_flight += 1
        size = json_bytes + sum(map(len, images))
        with self.held_changed:
            self.asking += size

        def run() -> None:
            try:
                with _TURNS.one(self.number, max(1, self.concurrency)):
                    if not self.closed.is_set():  # (the child ended while this one waited)
                        self._model(ident, ask)
            finally:
                with self.flight_lock:
                    self.in_flight -= 1
                with self.held_changed:
                    self.asking -= size
                    self.held_changed.notify_all()
                _OPEN.add(-1)

        _OPEN.add(1)
        try:
            threading.Thread(target=run, name="conversion-request", daemon=True).start()
        except BaseException:
            _OPEN.add(-1)
            raise

    def _progressed(self, done: int, total: int, ident: int) -> None:
        assert self.progress is not None
        self.progress(done, total)  # raises JobCancelled: the caller kills the child
        self._reply(ident)

    def _staged(self, event: ProgressEvent, ident: int) -> None:
        assert self.stage_progress is not None
        self.stage_progress(event)
        self._reply(ident)

    def _answer(self, key: str, ident: int) -> None:
        assert self.step_cache is not None
        with self.answers_lock:
            self.looked_up.add(key)
        try:
            row = self.step_cache.answer(key)
        except Exception:  # a cache never fails a run (`StepCache`)
            row = None
        self._reply(ident, value=row)

    def _keep(self, key: str, forget: bool, ident: int) -> None:
        """Keep the model's answer to this question, or (`forget`: nothing could be made of it)
        that there is none. A key no answer of this run has is nothing to keep."""
        assert self.step_cache is not None
        with self.answers_lock:
            row = self.answered.pop(key, None)
        with suppress(Exception):
            if forget:
                self.step_cache.keep(key, {})
            elif row is not None:
                self.step_cache.keep(key, row)
        self._reply(ident)

    def _hold_answer(self, ask: _Ask, value: Any) -> None:
        """An answer the model gave, held until the child says to keep it; once the child is
        gone, kept at once."""
        if self.step_cache is None:
            return
        try:
            from readablestem.models.question import question_key

            if (row := _kept_row(value)) is None:
                return
            with _KEYING:
                key = question_key(self.settings, ask.request, ask.schema)
            with self.answers_lock:
                if not self.over:
                    self.answered[key] = row
                    return
                if key not in self.looked_up:
                    return
            self._keep_late(key, row)
        except Exception as exc:  # not kept: a cache never fails a run (`StepCache`)
            log_event(logger, "answer_not_kept", logging.WARNING, error_type=type(exc).__name__)

    def _keep_unclaimed(self, *, finished: bool) -> None:
        """The child is gone. Unless it finished, the answers it had asked the cache for and did
        not come to keep are kept for the next try."""
        with self.answers_lock:
            self.over = True
            left = {key: row for key, row in self.answered.items() if key in self.looked_up}
            self.answered = {}
        if not finished:
            for key, row in left.items():
                with suppress(Exception):
                    self._keep_late(key, row)

    def _keep_late(self, key: str, row: dict[str, Any]) -> None:
        keep_late = getattr(self.step_cache, "keep_late", None)
        if callable(keep_late):  # the worker's cache, whose job another process may go on with
            keep_late(key, row)

    @staticmethod
    def _reported(kind: Kind, code: str, element_id: str | None) -> None:
        """A pair the child met that the closed list does not make a decision of: logged here,
        under the job this thread's context names (the child has no log of its own)."""
        triage.report_pair(
            kind, code, None if element_id is None else element_id[:MAX_REPORTED_CHARS]
        )

    def _observed(self, call: ModelCall) -> None:
        if self.call_observer is not None:
            with suppress(Exception):
                self.call_observer(call)

    def _tagged(self, facts: TagFacts) -> None:
        if self.tag_observer is not None:
            with suppress(Exception):
                self.tag_observer(facts)

    def _request(self, header: dict[str, Any], images: list[bytes]):
        from readablestem.models.base import VisionRequest

        if len(images) > MAX_IMAGES_PER_REQUEST or header["step"] not in _STEPS:
            raise _Protocol("request")
        if header["model"] not in self.models:  # a name this deployment is not set up with
            raise _Protocol("request")
        if header["image_detail"] not in _DETAILS:
            raise _Protocol("request")
        tokens = header["max_output_tokens"]
        if (
            not isinstance(tokens, int)
            or isinstance(tokens, bool)
            or not 0 < tokens <= MAX_OUTPUT_TOKENS
        ):
            raise _Protocol("request")
        for name in ("model", "prompt_version", "instructions"):
            if not isinstance(header[name], str):
                raise _Protocol("request")
        for name in ("context_text", "effort"):
            if header[name] is not None and not isinstance(header[name], str):
                raise _Protocol("request")
        for name in ("context_limit", "timeout_s"):
            if header[name] is not None and not _number(header[name]):
                raise _Protocol("request")
        for name in ("free_text", "strict_picture_size", "cache_pictures", "number_pictures"):
            if not isinstance(header[name], bool):
                raise _Protocol("request")
        lead_in, free_text = header["lead_in"], header["free_text"]
        if lead_in is not None and not isinstance(lead_in, str):
            raise _Protocol("request")
        if not free_text and (lead_in is not None or header["strict_picture_size"]):
            raise _Protocol("request")
        names = {f.name for f in dataclasses.fields(VisionRequest)} - {*protocol.NOT_IN_HEADER}
        return VisionRequest(images=images, **{name: header[name] for name in names})

    def _question(self, header: dict[str, Any], images: list[bytes]) -> _Ask:
        """The checked request, as a call of the real client with the job's budget."""
        request, is_fallback = self._request(header, images), bool(header["is_fallback"])
        if request.free_text:
            run_text = getattr(self.client, "run_text", None)
            if run_text is None:
                raise _Protocol("request")
            return _Ask(request, None, lambda: run_text(request, is_fallback=is_fallback))
        schema = resolve_schema(header["schema"])
        send = lambda: self.client.run(request, schema, is_fallback=is_fallback)  # noqa: E731
        return _Ask(request, schema, send)

    def _model(self, ident: int, ask: _Ask) -> None:
        """One model request, on its own thread."""
        try:
            value = ask.send()
        except Exception as exc:  # BudgetExceeded and ConfigError reach the child as such
            self._reply(ident, error=protocol.error_to_wire(exc))
            return
        self._hold_answer(ask, value)
        self._reply(ident, value=value)

    def _new_crops(self, ids: Any, blobs: list[bytes]) -> dict[str, bytes]:
        """The pictures of one "crops" frame, by element id: at least one, none sent before, so
        a child cannot send such frames for ever."""
        if not (
            isinstance(ids, list)
            and len(ids) == len(blobs) > 0
            and all(isinstance(i, str) and len(i) <= MAX_NAME_CHARS for i in ids)
        ):
            raise _Protocol("crops")
        crops = dict(zip(ids, blobs, strict=True))
        if len(crops) != len(ids) or not self.crops.keys().isdisjoint(crops):
            raise _Protocol("crops")
        if len(self.crops) + len(crops) > protocol.MAX_PARTS:
            raise self._too_large()
        return crops

    def _done(self, header: dict[str, Any]) -> ConversionOutput:
        if header["crops"] != len(self.crops):  # it says how many it sent
            raise _Protocol("crops")
        try:
            return ConversionOutput(
                result=validator(DocumentResult).validate_python(header["result"]),
                crops=self.crops,
                facts=(
                    validator(StepFacts).validate_python(facts)
                    if (facts := header.get("facts"))
                    else None
                ),
                turned_pdf=self.turned_pdf,
            )
        except ValueError:  # pydantic's ValidationError
            raise _Protocol("result") from None

    def _error(self, header: dict[str, Any]) -> Exception:
        """The exception for the error the child ended with."""
        from readablestem.models.pricing import UnknownModelError
        from readablestem.pipeline.pdf_pages import PdfRefused

        kind = header["kind"]
        message = str(header.get("message", ""))
        if kind == "layout":
            return PdfRefused(str(header["code"]), message)
        if kind == "budget":
            return BudgetExceeded(str(header["scope"]), message)
        if kind == "config":
            return ConfigError(message)
        if kind == "unknown_model":
            return UnknownModelError(message)
        if kind == "source":  # a LaTeX source that could not be converted: a plain code
            code = "".join(c for c in str(header.get("code", "")) if c.isalnum() or c == "_")[:40]
            failure = ConversionFailed("the source could not be converted")
            failure.code = code or "source_failed"
            failure.detail = _source_detail(header.get("detail"))
            return failure
        if kind == "oom":
            return ConversionOom("the child ran out of memory")
        if kind in ("startup", "link"):
            name = "".join(c for c in str(header.get("type", "")) if c.isalnum())[:60]
            if kind == "link":  # it could not read a frame of ours: this pair, not the PDF
                log_event(logger, "conversion_child_link_failed", logging.ERROR, error_type=name)
                return ConversionUnavailable("the child could not read what it was sent")
            log_event(logger, "conversion_child_unavailable", logging.ERROR, error_type=name)
            return ConversionUnavailable("the child could not start")
        return RuntimeError(f"the conversion failed in its child ({header.get('type')})")


def convert_isolated(
    pdf_bytes: bytes,
    *,
    settings: Settings,
    client: VisionClient,
    pages: list[int] | None = None,
    progress: ProgressFn | None = None,
    concurrency: int = 4,
    notice: str | None = None,
    source_note: str | None = None,
    options: ConversionOptions | None = None,
    stage_progress: StageProgressFn | None = None,
    step_cache: DbStepCache | None = None,
    call_observer: Callable[[ModelCall], None] | None = None,
    tag_observer: Callable[[TagFacts], None] | None = None,
    cancelled: Callable[[], bool] | None = None,
    limit_s: float | None = None,
    pictures_by_name: bool = False,
    fault: str | None = None,
    fault_at: str = "start",
) -> ConversionOutput:
    """`pipeline.run.convert_pdf` in a child process (module docstring).

    `cancelled` is polled every `POLL_S`: once true the child is killed and
    `BudgetExceeded("cancelled")` is raised. `limit_s` is the job's time limit: the child's
    CPU limit and a wall-clock backstop are derived from it. `pictures_by_name`: the caller makes
    the page people get itself, so this one names its pictures instead of holding them
    (`figure_images.by_name`). `fault` ("abort", "segv", "hang",
    "oom", "exit", "kill9") makes the child do that to itself at `fault_at` ("start",
    "progress", "model"): a test hook, never set by the worker.
    """
    if fault is not None and (fault not in protocol.FAULTS or fault_at not in protocol.FAULT_AT):
        raise ValueError("unknown fault")

    def once() -> ConversionOutput:
        return _Conversion(
            pdf_bytes,
            settings=settings,
            client=client,
            pages=pages,
            progress=progress,
            concurrency=concurrency,
            notice=notice,
            source_note=source_note,
            options=options,
            stage_progress=stage_progress,
            step_cache=step_cache,
            call_observer=call_observer,
            tag_observer=tag_observer,
            cancelled=cancelled,
            limit_s=limit_s,
            pictures_by_name=pictures_by_name,
            fault=fault,
            fault_at=fault_at,
        ).run()

    try:
        return once()
    except ConversionInterrupted as first:
        # Not this process's doing (the kernel's OOM killer with other work on the host using
        # the memory, or the host itself): once more. The answers it got are in the step cache
        # and what was spent stays counted.
        log_event(logger, "conversion_child_retry", logging.WARNING)
        if step_cache is not None:
            step_cache.next_run()
        try:
            return once()
        except ConversionInterrupted as second:
            if first.oom_killed and second.oom_killed:
                # The OOM killer took it both times: the file is what needs the memory.
                raise ConversionOom("the child was killed for its memory twice") from None
            raise
