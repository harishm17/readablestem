"""The student file of a document that has just been converted, made before anybody waits for it.

The conversion writes a file too, but it knows no job: not its version line, its file name (the
title of last resort), the pages a part has in the longer file, or the decisions carried from an
earlier version. The worker adds those when it stores the result, so the file has to be made once
more from what is stored. Made on the first view, that was seconds of the web process's time (every
picture encoded again) while a person waited. `Worker._page_ahead` has it made here instead, before
the document is called done, and `Worker._write_result` stores it as current only if it was made
from exactly what is stored (`PageInputs`, compared as a whole). Otherwise the file is marked out of
date as before, and `routes.jobs.current_file` makes it on the first view.

Why not the conversion child's own file: that process has read the hostile PDF, and what it sends
is checked as data. Its HTML is not: it is read by the pipeline's checks, only names its pictures
(`figure_images.by_name`), and is stored, marked out of date, when no page could be made. The page
a person opens is made from the checked result. So `make_isolated` starts another confined child,
which gets the checked result and the crops and never the PDF. It runs `make`, the render the web
process runs (`review.rerender_html`), so the file is byte for byte the one the first view would
have made.

`python -m readablestem.web.finished_page MEMORY_BYTES CPU_SECONDS` is that child: a pickle from
the parent on stdin (the parent is trusted), and on stdout one line of JSON, then the HTML. The
parent never unpickles what comes back. The child writes no file and no log: a failure is its exit
status.
"""

from __future__ import annotations

import json
import os
import pickle
import sys
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel

from readablestem.core import sandbox
from readablestem.core.types import ConversionOptions, DocumentResult
from readablestem.models.pricing import png_size
from readablestem.pipeline.assemble import Stamp

# 100 pages, 85 of them kept as pictures, take about 40 s of processor time, nearly all of it
# encoding (2026-12-26). Past this the document is stored without its page, which is then made on
# the first view.
LIMIT_S = 240.0
# What the child may answer beside the pictures, which are at most the crops as they are.
MAX_TEXT_BYTES = 64 * 1024 * 1024
# The most of that which may be JSON. 100 dense pages are about 5 MB; hostile JSON takes up to 50
# times its size once read (measured).
MAX_HEAD_BYTES = 16 * 1024 * 1024
# A document with at most this many elements and pixels of pictures is not made ahead: the first
# view makes it in under about 0.8 s (0.12 s a million pixels, 3 ms an element, measured), and
# starting the child alone takes over a second, which the person would wait for "done" instead.
QUICK_ELEMENTS = 100
QUICK_PIXELS = 4_000_000
EXIT_FAILED = 1


@dataclass(frozen=True)
class PageInputs:
    """Everything the file is made from. Two that are equal make the same file."""

    result: dict[str, Any]  # `Job.result_json`
    crops: dict[str, bytes]
    title_override: str | None
    contact: str | None
    filename: str
    stamp: Stamp
    checked_on: date | None


class _Answer(BaseModel):
    result: DocumentResult
    pictures: dict[str, str]


@dataclass(frozen=True)
class FinishedPage:
    inputs: PageInputs
    html: str
    # The result as the render leaves it (its checks are those of this file), to be stored.
    result: dict[str, Any]
    pictures: dict[str, str]  # `Job.pictures`


class PageFailed(Exception):
    """The child did not make the page. Says how it ended, nothing of the document."""


def quick(result: DocumentResult, crops: dict[str, bytes]) -> bool:
    """Is the page made faster on the first view than a child is started to make it ahead?"""
    sizes = [png_size(png) for png in crops.values()]
    return (
        len(result.elements) <= QUICK_ELEMENTS
        and None not in sizes
        and sum(size[0] * size[1] for size in sizes if size) <= QUICK_PIXELS
    )


def make(
    inputs: PageInputs,
    options: ConversionOptions | None,
    *,
    memory_mb: int = 0,
    waiting: Callable[[], None] | None = None,
) -> FinishedPage:
    """The page, made in this process (the child, and a worker whose conversions run in its own
    process: `memory_mb` and `waiting` are `make_isolated`'s)."""
    from readablestem.pipeline import figure_images
    from readablestem.pipeline import options as run_options
    from readablestem.web.review import rerender_html

    result = DocumentResult.model_validate(inputs.result)
    in_force = nullcontext() if options is None else run_options.using(options)
    with in_force, figure_images.recorded() as pictures:
        html = rerender_html(
            result,
            inputs.crops,
            checked_on=inputs.checked_on,
            title_override=inputs.title_override,
            contact=inputs.contact,
            filename=inputs.filename,
            stamp=inputs.stamp,
        )
    return FinishedPage(inputs, html, _stored(result), pictures)


def _stored(result: DocumentResult) -> dict[str, Any]:
    return result.model_dump(mode="json", exclude={"html"})


def make_isolated(
    inputs: PageInputs,
    options: ConversionOptions | None,
    *,
    memory_mb: int,
    waiting: Callable[[], None] | None = None,
) -> FinishedPage:
    """`make` in a confined child of at most `memory_mb`. `waiting` is called while it runs
    (`sandbox.run_confined`). Raises `PageFailed`, what `subprocess.run` raises, or what
    `waiting` raised."""
    from readablestem.web.isolated_convert import child_environment

    crops = sum(map(len, inputs.crops.values()))
    memory = memory_mb * 1024 * 1024 + 2 * crops
    done = sandbox.run_confined(
        [
            sys.executable,
            "-m",
            "readablestem.web.finished_page",
            str(memory),
            str(int(LIMIT_S)),
        ],
        child_environment(),
        # Written as it is made: the crops can be 400 MB, and this process holds them already.
        lambda stdin: pickle.dump((inputs, options), stdin, protocol=pickle.HIGHEST_PROTOCOL),
        LIMIT_S,
        waiting=waiting,
        max_output=MAX_TEXT_BYTES + 2 * crops,
    )
    if done.returncode != 0:
        raise PageFailed(f"exit status {done.returncode}")
    head, _, html = done.stdout.partition(b"\n")
    if len(head) > MAX_HEAD_BYTES:
        raise PageFailed("answer too large")
    answer = _Answer.model_validate_json(head)
    return FinishedPage(inputs, html.decode("utf-8"), _stored(answer.result), answer.pictures)


def main() -> int:
    from readablestem.web.conversion_child import harden

    sandbox.make_undumpable()
    # The answer has standard output to itself: what a library prints goes nowhere.
    out = os.dup(1)
    quiet = os.open(os.devnull, os.O_WRONLY)
    os.dup2(quiet, 1)
    harden(int(sys.argv[1]), int(sys.argv[2]))
    try:
        inputs, options = pickle.load(sys.stdin.buffer)
        page = make(inputs, options)
        head = json.dumps({"result": page.result, "pictures": page.pictures})
        with os.fdopen(out, "wb") as stream:
            stream.write(head.encode("utf-8") + b"\n")
            stream.write(page.html.encode("utf-8"))
    except Exception:
        return EXIT_FAILED
    return 0


if __name__ == "__main__":
    # The parent pickles `readablestem.web.finished_page.PageInputs`, not `__main__`'s.
    from readablestem.web import finished_page

    sys.exit(finished_page.main())
