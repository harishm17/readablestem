"""A conversion from the recording: its step facts account for the job, and a question the
recording does not hold fails by name.

That every corpus file converts from the recording is the eval gate's burden replay
(`eval burden --against data/eval/burden-corpus.json --same` in CI): a file that no longer
converts ends with an error there and differs from the record. So one file made for the corpus
(its answers are in the repository) is converted here, through the real app. A refresh
(`scripts/corpus_refresh.py`) converts every corpus file, the way `corpus.UPLOADS` says, since
the recording it writes is what that replay reads.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import harness
import pytest

from readablestem.eval import corpus
from readablestem.models import prompts, question
from readablestem.ops import step_report
from readablestem.proof.bundle import dump_line
from readablestem.web import step_facts
from readablestem.web.db import session_scope

pytestmark = pytest.mark.workflow

# A file made for the corpus: two pages, its answers in the repository.
ENTRY = "s15_charts_figures"

# The prompts no answer in the repository was made with (pictures of single equations, exams,
# scans on request, which way up a scan lies, the second look), as they were when they were
# last tried on documents.
UNRECORDED = {
    "equation-66136423",
    "equation_line-4e07e581",
    "equation_notation-a19c76fc",
    "figure_exam_part-bfadbd3d",
    "image_page-e6e1985e",
    "page_turn-88c618f7",
    "second_look-5cebd8b8",
}


@pytest.fixture(scope="module")
def converted(
    tmp_path_factory: pytest.TempPathFactory,
) -> Iterator[tuple[harness.ReplaySite, str]]:
    """The file converted on a site of its own: the site and the job's id."""
    site = harness.ReplaySite(tmp_path_factory.mktemp(ENTRY))
    try:
        yield site, site.convert(ENTRY)
    finally:
        site.close()


def test_the_file_converts_from_the_recording(converted: tuple[harness.ReplaySite, str]) -> None:
    site, job_id = converted
    assert site.job(job_id).status == "done"


def test_no_prompt_changed_without_answers_to_it() -> None:
    """A changed prompt has no recorded answers, so the replay fails, but only where a recording
    asks with it. For the others: try the new text on documents that use it, then put its version
    into `UNRECORDED`."""
    versions = [row["call"]["prompt_version"] for row in corpus.read_answers()]
    recorded = {part for version in versions for part in version.split("+")}
    names = [path.stem for path in Path(prompts.__file__).parent.glob("*.md")]
    assert {prompts.load_prompt(name).version for name in names} - recorded == UNRECORDED


def test_the_step_facts_account_for_the_job(converted: tuple[harness.ReplaySite, str]) -> None:
    site, job_id = converted
    job = site.job(job_id)
    with session_scope(site.ctx.factory) as session:
        made = step_report.report(step_facts.measured(session, job_ids=[job_id]))
    assert made.jobs == 1
    assert made.usd == pytest.approx(job.cost_usd, abs=0.005)  # to the cent
    assert made.counted_calls == job.model_calls
    assert made.wall_s is not None
    assert made.stage_s == pytest.approx(made.wall_s, rel=0.05)


@pytest.mark.skipif(not harness.LOG, reason="run by a refresh; CI's burden replay checks them")
@pytest.mark.parametrize(
    ("entry_id", "ticked"),
    [
        pytest.param(entry_id, ticked, id="+".join([entry_id, *ticked]))
        for entry_id in corpus.load_manifest()
        for ticked in corpus.uploads(entry_id)
    ],
)
def test_every_corpus_file_converts_from_the_recording(
    tmp_path: Path, entry_id: str, ticked: dict[str, bool]
) -> None:
    # A site of its own per upload: one account keeps at most 40 documents.
    site = harness.ReplaySite(tmp_path)
    try:
        site.convert(
            entry_id, exam=ticked.get("exam", False)
        )  # fails on an answer the recording lacks
    finally:
        site.close()


@pytest.mark.skipif(harness.MODE != "offline", reason="a refresh records what the tests ask")
def test_a_question_that_changed_since_the_recording_fails_by_name(tmp_path: Path) -> None:
    # The same file, from a recording made with less thinking than the app now asks for.
    site = harness.ReplaySite(tmp_path)
    recording = site.ctx.settings.model_answers_file
    assert recording is not None
    rows = [json.loads(line) for line in recording.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        row["q"]["effort"] = "low"
        row["k"] = question.key_of(row["q"])
    recording.write_text("".join(dump_line(row) + "\n" for row in rows), encoding="utf-8")
    try:
        with pytest.raises(pytest.fail.Exception, match=r"effort .* recorded, .* asked"):
            site.convert(ENTRY)
    finally:
        site.close()
