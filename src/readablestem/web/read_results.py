"""The result of a document as its row was last read, kept for the next request that shows it.

One answer makes three requests: the answer, the next question and the picture beside it.
Each needs the whole result, and reading it takes longer than what is then done with it. So the web
process keeps the last one it read of each document:

- Kept under what the row said (`_made_from`) and used only while the row, read in the same
  request behind its access check, says exactly that. Nothing has to be told of a write, so several
  web processes are each right on their own. Otherwise the row's result is read.
- Shown, never stored: a write starts from the result in the locked row (`routes.review`). The kept
  one is shared by the requests that show it, and none of them may change it.
- After an answer it is what reading the row would give (`Stored`), kept once that is committed.
- At most `KEEP_BYTES` in all, each for `KEEP_S` after it was last asked for. It goes at once when
  its document is deleted in this process (`forget_job`).
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable
from typing import Any

from readablestem.core.types import DocumentResult, Element, Fix
from readablestem.pipeline.speech import refresh_readings
from readablestem.web import output
from readablestem.web.db import Job, db_safe
from readablestem.web.page_images import RenderCache

KEEP_BYTES = 64 * 1024 * 1024  # one document of 150 pages, or eight of 20
KEEP_S = 5 * 60  # as the draft (`web.drafts`)
# In memory, measured: an element or a fix on documents of 20 to 156 pages, and a cell of a table.
ITEM_BYTES, CELL_BYTES = 7_500, 2_000
LISTS = (("elements", Element), ("fixes", Fix))


class Stored(dict[str, Any]):
    """A result as the row takes it, and as it is when it is read from the row again (`read`)."""

    def __init__(self, before: dict[str, Any], result: DocumentResult) -> None:
        """`result` was read from `before` and then changed. An element or a fix that says what it
        said there is not read again: only what was changed is."""
        data = result.model_dump(mode="json", exclude={"html"})
        super().__init__(
            (key, value if key in dict(LISTS) else db_safe(value)) for key, value in data.items()
        )
        self.read = DocumentResult.model_validate({**self, "elements": [], "fixes": []})
        for key, model in LISTS:
            items, old = self[key], before.get(key) or []
            read: list[Any] = list(getattr(result, key))
            for n, item in enumerate(items):
                if n >= len(old) or item != old[n]:
                    items[n] = db_safe(item)
                    read[n] = model.model_validate(items[n])
            setattr(self.read, key, read)


class _Kept:
    def __init__(self, result: DocumentResult) -> None:
        self.result = result
        grids = [f.table.grid for f in result.fixes if f.table is not None]
        grids += [grid for f in result.fixes if f.figure is not None for grid in f.figure.tables]
        items = 1 + len(result.elements) + len(result.fixes)
        self._bytes = ITEM_BYTES * items + CELL_BYTES * sum(len(grid.cells) for grid in grids)

    def __len__(self) -> int:
        return self._bytes


CACHE = RenderCache[_Kept](KEEP_BYTES, largest=KEEP_BYTES, keep_s=KEEP_S, from_use=True)


def _made_from(job: Job) -> Hashable:
    """What the row says that changes with the result. The file made again can change the result
    (`output.store_file`): only its two columns say so, neither count does."""
    return *output.moves(job), job.html_version, job.html_stale


def _keep(job: Job, made_from: Hashable, result: DocumentResult) -> None:
    CACHE.drop_job(job.id)
    # Page sizes found later are added to the row without a new version (`routes.split`).
    if result.page_sizes or result.origin != "pdf":
        CACHE.put(job.id, made_from, "result", _Kept(result))


def keep_written(job: Job) -> None:
    """After a commit: keep what it stored in `job`, when that was the result of an answer."""
    if isinstance(job.result_json, Stored):
        _keep(job, _made_from(job), job.result_json.read)


def to_look_up(job: Job) -> DocumentResult:
    """The job's result, not to be changed, for a write that first looks something up in it: the
    kept one where it still holds. One read for this is not kept, as the write replaces it, and a
    reading of a formula may be as older rules wrote it. `job` is read as for `to_show`."""
    kept = CACHE.get(job.id, _made_from(job), "result")
    if kept is not None:
        return kept.result
    return DocumentResult.model_validate(job.result_json or {})


def to_show(job: Job) -> DocumentResult:
    """The job's result, not to be changed. The caller has just read `job` behind its access
    check."""
    made_from = _made_from(job)
    kept = CACHE.get(job.id, made_from, "result")
    if kept is not None:
        result = kept.result
    else:
        result = DocumentResult.model_validate(job.result_json or {})
        _keep(job, made_from, result)
    refresh_readings(result)  # "Read aloud roughly as" says what the rules in force say
    return result


def forget_job(job_ids: Iterable[str]) -> None:
    """Drop the results of these jobs (they were deleted or expired)."""
    CACHE.forget_job(job_ids)
