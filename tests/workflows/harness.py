"""The workflow tests' site: the real app, the real conversion, recorded model answers.

A `ReplaySite` is the web app with production's behaviour settings (`ops.profile`), a fresh
SQLite file and the corpus's recorded answers in front of the model client. Nothing is sent
to a model: a request the recording does not hold is refused, and `ReplaySite.convert` fails
the test with the step and what changed since the recording.

The recording is two files (`eval/corpus.py`): the committed one, and `corpus.KEPT_OUT` for
answers read from files whose license keeps them out of the repository. Where the second is
not on the machine, a test that converts one of those files is skipped.

`scripts/corpus_refresh.py` runs these same tests to rebuild the recording, and tells the
site how through the environment:

- `CORPUS_ANSWERS_MODE`: `offline` (the default), `rekey` (read a file recorded under the
  older keys and write each answer found under the new one) or `live` (ask the model for
  what is missing, up to `CORPUS_ANSWERS_MAX_USD` in all).
- `CORPUS_ANSWERS_WORK`: the plain JSON-lines file to read and append to.
- `CORPUS_ANSWERS_LOG`: a folder; each conversion adds a line saying what it read and what
  it lacked.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import pickle
import re
import signal
import subprocess
import sys
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, get_args

import lxml.html
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select

from fixtures.web.support import fetch, job_id_from, login, make_settings, token, upload
from readablestem.config import Settings
from readablestem.core.types import DocumentResult
from readablestem.eval import corpus, measure
from readablestem.observability.logging import FIELDS_ATTR
from readablestem.ops import profile
from readablestem.pipeline import table_model
from readablestem.proof.bundle import dump_line
from readablestem.web.app import create_app
from readablestem.web.auth import set_allowed
from readablestem.web.db import Job, session_scope
from readablestem.web.worker import Worker, default_client_factory

__all__ = [
    "OWED",
    "OWED_WITH_EQUATION_FILE_FACTS",
    "UPLOADS",
    "Ran",
    "ReplaySite",
    "document",
    "fetch",
    "finding",
    "words",
]

OWNER = "owner@example.org"
MODE = os.environ.get("CORPUS_ANSWERS_MODE", "offline")
WORK = os.environ.get("CORPUS_ANSWERS_WORK")
LOG = os.environ.get("CORPUS_ANSWERS_LOG")
# The largest corpus file is 39 pages and under 8 MB, and a replay spends nothing; the
# limits on size and spending are not what is tested here.
ROOM = {
    "max_pages_per_job": 60,
    "max_source_pages": 60,
    "max_upload_mb": 25,
    "max_large_upload_mb": 25,
    "per_user_daily_page_quota": 5000,
    "daily_spend_cap_usd": 1000.0,
}

# How a person uploads a corpus file (`corpus.UPLOADS`).
UPLOADS = corpus.UPLOADS


def owed_answers() -> dict[str, int]:
    """Files whose conversion asks for answers that are not recorded yet, with how many: the
    next refresh owes them (docs/eval.md, "Recording and replay"). A file whose answers are
    kept out of the repository is never sent to a model, so what it owes stays owed: a test
    of such a file reads only what holds with no model answer. Read from the replay
    record (`data/eval/burden-corpus.json`, made by `eval burden`), which CI holds equal to a
    replay of the corpus (`eval burden --same`), so the list is not kept by hand. A file
    uploaded in two ways (`w_exam_5111+exam`) asks the same questions in both: the larger
    count stands."""
    record = json.loads((corpus.REPO / "data/eval/burden-corpus.json").read_text(encoding="utf-8"))
    owed: dict[str, int] = {}
    for name, count in record["metrics"]["uploads"]["answers_missing"].items():
        entry = name.split("+")[0]
        owed[entry] = max(owed.get(entry, 0), count)
    return dict(sorted(owed.items()))


OWED = owed_answers()

# With `EQUATION_FILE_FACTS` on (arm B of SW55) the equation request carries the file's
# characters, so a recorded equation answer no longer matches (rule 10): the files below owe
# the count shown instead of `OWED`'s. Measured 2026-11-22 as `EQUATION_FILE_FACTS=true readablestem
# eval burden` against the same run with the switch off, on the files this machine can replay;
# a file whose answers are kept out of it is not measured here and keeps its `OWED` count, so
# measure it where the private corpus is before the switch goes on. Used only when the replay site
# has the switch on (`ReplaySite.owed`); the default list above is not touched by it.
OWED_WITH_EQUATION_FILE_FACTS = OWED | {
    "r15_openstax_chem_ch3": 94,
    "s10_slides_boxes": 4,
    "s13_textbook_margin": 4,
    "s18_exam_twocol": 4,
}


# The audit's register of findings numbers its rows F-001 to F-558. A finding met while
# the plan is built takes the next number, and the plan's STATUS.md lists it.
LAST_FINDING = 559


def finding(ident: str) -> pytest.MarkDecorator:
    """Marks an assertion that an open finding of the register makes false today. Strict:
    when the fix lands the test passes, the run fails, and the mark is removed with the fix."""
    if not (re.fullmatch(r"F-\d{3}", ident) and 1 <= int(ident[2:]) <= LAST_FINDING):
        raise ValueError(f"{ident!r} is not a finding (F-001 to F-{LAST_FINDING})")
    return pytest.mark.xfail(strict=True, reason=ident)


def words(node: lxml.html.HtmlElement) -> str:
    """The text a person reads in `node`, with runs of white space as one space."""
    return " ".join(node.text_content().split())


def _no_network(url: str, size: int) -> bytes:
    raise corpus.CorpusError(f"not in {corpus.CACHE}: {url}")


def document(entry_id: str) -> bytes:
    """The corpus file `entry_id`. A public file comes from the cache: where it has not been
    fetched the test is skipped, except in CI, where the fetch step must have run."""
    entry = corpus.load_manifest()[entry_id]
    try:
        return corpus.document(entry, get=_no_network)
    except corpus.CorpusError as exc:
        if os.environ.get("CI"):
            raise
        pytest.skip(f"{exc}; fetch with: python -m readablestem.eval.corpus check --fetch")


def answers_file(folder: Path) -> Path:
    """The plain file the app reads answers from: the one a refresh works on, else the two
    recorded files written out as one."""
    if WORK:
        return Path(WORK)
    path = folder / "answers.jsonl"
    rows = corpus.read_answers() + corpus.read_answers(corpus.KEPT_OUT)
    path.write_text("".join(dump_line(row) + "\n" for row in rows), encoding="utf-8")
    return path


def log_conversion(
    entry: str,
    *,
    commit: bool,
    missed: Mapping[str, int],
    clients: Sequence[Any] = (),
    keys: Iterable[str] = (),
    ticked: Sequence[str] = (),
) -> None:
    """With `CORPUS_ANSWERS_LOG`, adds the line `scripts/corpus_refresh.py` sorts the answers
    by: the answers a conversion read (`keys`, and those `clients` read) and whether they may
    be committed. A file made for a test (`builders`) is the repository's own, so its answers
    are committed; one the refresh cannot place stays out of the repository."""
    if not LOG:
        return
    line = {
        "entry": entry,
        "ticked": list(ticked),
        "commit": commit,
        "hits": sum(c.hits for c in clients),
        "moved": sum(c.rekeyed for c in clients),
        "missed": dict(missed),
        # Of the misses, those a live client answered and wrote down.
        "answered": sum(c.answered_live for c in clients),
        "replayed_usd": sum(c.replayed_cost_usd for c in clients),
        "paid_usd": sum(c.live_cost_usd for c in clients),
        "keys": sorted(set(keys).union(*(c.used for c in clients))),
    }
    with (Path(LOG) / f"{os.getpid()}.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(line) + "\n")


def replayable(entry_id: str) -> None:
    """Skips the test where this machine cannot replay the conversion of `entry_id`."""
    entry = corpus.load_manifest()[entry_id]
    if not (WORK or entry.may_commit or corpus.KEPT_OUT.is_file()):
        pytest.skip(
            f"{entry_id} is {entry.license}: the answers recorded from it are kept out "
            f"of the repository, and {corpus.KEPT_OUT} is not on this machine"
        )
    if not table_model.model_path().is_file():
        # Without it tables are read another way and the questions differ.
        lacking = "the answers were recorded with the table-structure model: make table-model"
        if os.environ.get("CI"):
            raise RuntimeError(lacking)
        pytest.skip(lacking)


@dataclass(frozen=True)
class Ran:
    """What `ReplaySite.work` saw of the process that ran the queue."""

    ended: str  # "finished", "stopped" (at the time limit) or "died"
    missed: dict[str, int]  # per job: the model answers the recording did not hold
    used: dict[str, list[str]]  # per job: the keys of the recorded answers it read
    own_mb: float  # the most memory the process held
    started_mb: float  # the most held by a program it started (a sandboxed one)
    log: str  # every line it wrote


class _Lines(logging.Handler):
    """Keeps each log line of the app as (event, fields)."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[tuple[str, dict[str, Any]]] = []

    def emit(self, record: logging.LogRecord) -> None:
        fields = dict(getattr(record, FIELDS_ATTR, None) or {})
        if record.exc_info:
            fields["exception"] = self.format(record)
        self.lines.append((record.getMessage(), fields))


REPLAY_SECRET = "replay-sends-nothing"
# The environment names of the model keys, which the queue runner never gets: it replays.
MODEL_KEYS = ("ANTHROPIC_API_KEY", "OPENAI_API_KEY")


def _secret_fields() -> list[str]:
    """The names of the `Settings` fields that hold a `SecretStr`, found by their type."""
    return [
        name
        for name, field in Settings.model_fields.items()
        if field.annotation is SecretStr or SecretStr in get_args(field.annotation)
    ]


class ReplaySite:
    """One app and database, signed in as the owner, converting from the recording."""

    def __init__(self, folder: Path, **overrides: Any) -> None:
        cap = float(os.environ.get("CORPUS_ANSWERS_MAX_USD") or 0)
        base = make_settings(
            folder,
            **ROOM,
            model_answers_file=answers_file(folder),
            model_answers_offline=MODE != "live",
            model_answers_rekey=MODE == "rekey",
            model_answers_live_usd=cap if MODE == "live" else None,
            # Replay sends nothing, so any key will do; a live refresh brings the real one.
            anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or "sk-ant-replay-sends-nothing",
        )
        applied = measure.with_arm_from_environment(profile.load().apply(base))
        self.settings = Settings(**(applied.model_dump() | overrides)) if overrides else applied
        self._clients: list[Any] = []
        self._folder = folder
        self._log = _Lines()
        self.app = create_app(self.settings, client_factory=self._client)
        logging.getLogger().addHandler(self._log)
        self.ctx = self.app.state.ctx
        self.browser = TestClient(self.app, follow_redirects=False)
        self.browser.__enter__()
        with session_scope(self.ctx.factory) as session:
            set_allowed(session, OWNER, allowed=True)
        login(self.browser, OWNER)

    def close(self) -> None:
        logging.getLogger().removeHandler(self._log)
        self.browser.__exit__(None, None, None)

    @property
    def logged(self) -> list[tuple[str, dict[str, Any]]]:
        """Every log line this process has written since the site began, as (event, fields).
        The list grows: a test reads the lines after a place it noted."""
        return self._log.lines

    def account(self, email: str) -> TestClient:
        """Another person, let in and signed in on a browser of their own."""
        with session_scope(self.ctx.factory) as session:
            set_allowed(session, email, allowed=True)
        browser = TestClient(self.app, follow_redirects=False)
        login(browser, email)
        return browser

    def work(self, *, limit_s: float, env: dict[str, str] | None = None) -> Ran:
        """Runs the queued jobs to the end in a process of its own (`queue_runner.py`),
        stopped with everything it started after `limit_s` seconds. It only replays: it never
        asks a model, even in a live refresh (a hostile file states the parts it leaves
        unanswered), and the key is not written to its settings file."""
        # Every secret the site holds (a key of a provider, the tracing key, the session and sign-in
        # secrets, found by their type, so one added later is covered too) is replaced in the copy
        # the process reads; the model keys are also taken out of its environment.
        replay = {
            name: SecretStr(REPLAY_SECRET)
            for name in _secret_fields()
            if getattr(self.settings, name) is not None
        } | {
            "model_answers_offline": True,
            "model_answers_live_usd": None,
            "anthropic_api_key": SecretStr("sk-ant-replay-sends-nothing"),
        }
        settings = self._folder / "settings.pickle"
        settings.write_bytes(pickle.dumps(Settings(**(self.settings.model_dump() | replay))))
        out = self._folder / "ran.json"
        out.unlink(missing_ok=True)
        log = self._folder / "ran.log"
        with log.open("wb") as lines:
            child = subprocess.Popen(
                [sys.executable, str(Path(__file__).with_name("queue_runner.py")), settings, out],
                stdout=lines,
                stderr=subprocess.STDOUT,
                env={k: v for k, v in os.environ.items() if k not in MODEL_KEYS} | (env or {}),
                start_new_session=True,
            )
            try:
                ended = "finished" if child.wait(timeout=limit_s) == 0 else "died"
            except subprocess.TimeoutExpired:
                ended = "stopped"
            # Its whole group: a sandboxed program must not outlive the test.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            child.wait()
        said = json.loads(out.read_text(encoding="utf-8")) if out.is_file() else {}
        return Ran(
            ended=ended,
            missed=said.get("missed", {}),
            used=said.get("used", {}),
            own_mb=said.get("own_kb", 0) / 1024,
            started_mb=said.get("started_kb", 0) / 1024,
            log=log.read_text(encoding="utf-8", errors="replace"),
        )

    def _client(self, settings: Settings, budget: Any) -> Any:
        client = default_client_factory(settings, budget)
        self._clients.append(client)
        if getattr(client, "second_check", None) is not None:
            self._clients.append(client.second_check)
        return client

    def owed(self, entry_id: str) -> int:
        """The answers `entry_id` still owes the recording under this site's settings."""
        owed = OWED_WITH_EQUATION_FILE_FACTS if self.settings.equation_file_facts else OWED
        return owed.get(entry_id, 0)

    def convert(self, entry_id: str, *, image_pages: bool = False, exam: bool = False) -> str:
        """Upload the corpus file as the owner and convert it. Returns the job's id. Fails
        the test when the upload is refused, or when the conversion needed an answer the
        recording does not hold, unless the file is listed in `OWED` with that many. A file
        this machine cannot replay is skipped only after its upload was taken, so every
        corpus file present is shown to pass the upload's checks. A live refresh never
        converts a file whose answers are kept out of the repository: it is not sent to a
        model."""
        entry = corpus.load_manifest()[entry_id]
        if MODE == "live" and not entry.may_commit:
            pytest.skip(f"{entry_id} is {entry.license}: never sent to a model")
        before = len(self._clients)
        sent = upload(
            self.browser,
            document(entry_id),
            filename=f"{entry_id}.pdf",
            image_pages=image_pages,
            exam=exam,
        )
        if sent.status_code != 303:
            said = " ".join(sent.text.split())
            pytest.fail(f"{entry_id}: the upload was refused ({sent.status_code}): {said[-600:]}")
        replayable(entry_id)
        held = sent.headers["location"]
        if held.startswith("/uploads/"):
            # Mostly scans, and the box not ticked: the file waits for the choice (WS7.8). A
            # person who ticked nothing leaves the choice as offered: the scans stay pictures.
            answer = {"csrf_token": token(self.browser, held), "whole": "1", "images": "pictures"}
            sent = self.browser.post(held, data=answer)
            assert sent.status_code == 303, sent.text[-300:]
        job_id = job_id_from(sent)
        clients, missed = self._run_queued(job_id, before)
        ticked = [box for box, on in (("scan", image_pages), ("exam", exam)) if on]
        log_conversion(
            entry_id, commit=entry.may_commit, clients=clients, missed=missed, ticked=ticked
        )
        owed = self.owed(entry_id)
        if MODE != "live" and sum(missed.values()) != owed:
            lines = "".join(f"\n  {count} x {why}" for why, count in missed.most_common())
            pytest.fail(
                f"{entry_id}: {sum(missed.values())} model answers are not in the recording "
                f"and {owed} are listed as owed (harness.OWED). Nothing was sent.{lines}\n"
                "Record them, or take the file off the list, with scripts/corpus_refresh.py.",
                pytrace=False,
            )
        return job_id

    def _run_queued(self, job_id: str, before: int) -> tuple[list[Any], Counter[str]]:
        """Runs the queued job and returns the model clients it used (those made after
        `before`) with the answers the recording did not hold."""
        worker = Worker(
            self.settings,
            self.ctx.factory,
            converter=self.ctx.converter,
            client_factory=self._client,
        )
        assert worker.run_once() == job_id
        clients = self._clients[before:]
        missed: Counter[str] = Counter()
        for client in clients:
            missed.update(client.missed_because)
        return clients, missed

    def convert_file(
        self, filename: str, data: bytes, *, image_pages: bool = False, exam: bool = False
    ) -> str:
        """Upload a file made for the test (`builders`, or bytes written in the test) as the
        owner and convert it. Returns the job's id. Fails the test when the upload is
        refused. Model answers the recording does not hold are refused and the step carries
        on without them, as it does in production when a model fails: a test that needs an
        answer says so."""
        before = len(self._clients)
        sent = upload(self.browser, data, filename=filename, image_pages=image_pages, exam=exam)
        if sent.status_code != 303:
            said = " ".join(sent.text.split())
            pytest.fail(f"{filename}: the upload was refused ({sent.status_code}): {said[-600:]}")
        job_id = job_id_from(sent)
        clients, missed = self._run_queued(job_id, before)
        log_conversion(filename, commit=True, clients=clients, missed=missed)
        return job_id

    def convert_parts(self, filename: str, data: bytes, parts: list[str]) -> list[str]:
        """Upload a file over the page limit, which the site keeps, choose these parts of it
        as a person does, and convert each. Returns the jobs' ids in the order of `parts`."""
        sent = upload(self.browser, data, filename=filename)
        location = sent.headers.get("location", "")
        if sent.status_code != 303 or not location.startswith("/uploads/"):
            pytest.fail(f"{filename}: not kept for parts ({sent.status_code}): {sent.text[-300:]}")
        chosen = self.browser.post(
            location,
            data={"csrf_token": token(self.browser, location), "parts": "\n".join(parts)},
        )
        assert chosen.status_code == 303, chosen.text[-300:]
        with session_scope(self.ctx.factory) as session:
            rows = session.scalars(select(Job).where(Job.part_group == location.rsplit("/", 1)[-1]))
            by_label = {job.part_label: job.id for job in rows}
        for _ in parts:
            before = len(self._clients)
            worker = Worker(
                self.settings,
                self.ctx.factory,
                converter=self.ctx.converter,
                client_factory=self._client,
            )
            assert worker.run_once() in by_label.values()
            clients = self._clients[before:]
            missed: Counter[str] = Counter()
            for client in clients:
                missed.update(client.missed_because)
            log_conversion(filename, commit=True, clients=clients, missed=missed)
        return [by_label[label] for label in parts]

    def page(self, path: str) -> lxml.html.HtmlElement:
        """The page at `path` as the owner gets it, parsed. A download that is still a draft
        is confirmed the way a person confirms it."""
        response = fetch(self.browser, path)
        assert response.status_code == 200, f"{path}: {response.status_code}"
        return lxml.html.fromstring(response.text)

    def student_file(self, job_id: str) -> lxml.html.HtmlElement:
        """The HTML file the instructor downloads and posts for students, parsed."""
        return self.page(f"/jobs/{job_id}/download")

    def job(self, job_id: str) -> Job:
        with session_scope(self.ctx.factory) as session:
            job = session.get(Job, job_id)
            assert job is not None
            session.expunge(job)
            return job

    def result(self, job_id: str) -> DocumentResult:
        with session_scope(self.ctx.factory) as session:
            job = session.get(Job, job_id)
            assert job is not None
            return DocumentResult.model_validate(job.result_json)
