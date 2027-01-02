"""The list's facts of a finished document that an earlier release made, made again before anybody
opens a list.

What the list says of a finished document is kept beside its result (`documents.list_facts`,
`states.finished_facts`) and is only read while it was made by this code. After a release the first
list view made the facts of all its documents again, from their whole results: 1.8 s of the web
process at 38 documents, for that person and for everybody else. `Worker.renew_older_facts` does it
ahead, one document at a time, with `renewed`.

Checking a result against its model is one stretch of native code that lets no other thread run:
about 5 ms for a small document, 150 to 200 ms for one of 100 pages (measured 2026-12-28). So a
small one is read here, where starting a child would take over a second, and a larger one in a
confined child, as `finished_page` does.

`python -m readablestem.web.older_facts MEMORY_BYTES CPU_SECONDS` is that child: the file name as
one line of JSON and then the stored result on stdin, the facts as JSON on stdout. The parent stores
the answer only if the list would say the same with it (`states.say_the_same`). The child writes no
file and no log: a failure is its exit status.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from typing import Any

from readablestem.core import sandbox

# A result of at most this many characters is read in this process: about 6 pages.
SMALL = 256 * 1024
# 100 pages take under a second.
LIMIT_S = 60.0
MAX_ANSWER_BYTES = 1024 * 1024
EXIT_FAILED = 1


class FactsFailed(Exception):
    """The child did not make the facts. Says how it ended, nothing of the document."""


def renewed(
    result: str, filename: str, *, memory_mb: int, waiting: Callable[[], None]
) -> dict[str, Any]:
    """What this code would store beside `result` (the stored JSON), by the names of the columns.
    `waiting` is called while a child runs (`sandbox.run_confined`); raises what it raised,
    `FactsFailed`, or what `subprocess.run` raises."""
    if len(result) <= SMALL:
        return _made(result, filename)
    from readablestem.web.isolated_convert import child_environment

    done = sandbox.run_confined(
        [
            sys.executable,
            "-m",
            "readablestem.web.older_facts",
            str(memory_mb * 1024 * 1024),
            str(int(LIMIT_S)),
        ],
        child_environment(),
        f"{json.dumps(filename)}\n{result}".encode(),
        LIMIT_S,
        waiting=waiting,
        max_output=MAX_ANSWER_BYTES,
    )
    if done.returncode != 0:
        raise FactsFailed(f"exit status {done.returncode}")
    return json.loads(done.stdout)


def _made(result: str, filename: str) -> dict[str, Any]:
    """The three columns, as storing the result sets them (`db._keep_list_facts`)."""
    from readablestem.web import documents, states

    value = json.loads(result)
    still_open, title = documents.list_facts(value, filename)
    return {
        "open_decisions": still_open,
        "result_title": title,
        "state_facts": None if still_open else states.finished_facts(value),
    }


def main() -> int:
    from readablestem.web.conversion_child import harden

    sandbox.make_undumpable()
    # The answer has standard output to itself: what a library prints goes nowhere.
    out = os.dup(1)
    quiet = os.open(os.devnull, os.O_WRONLY)
    os.dup2(quiet, 1)
    harden(int(sys.argv[1]), int(sys.argv[2]))
    try:
        filename = json.loads(sys.stdin.buffer.readline())
        made = _made(sys.stdin.buffer.read().decode(), filename)
        with os.fdopen(out, "wb") as stream:
            stream.write(json.dumps(made).encode())
    except Exception:
        return EXIT_FAILED
    return 0


if __name__ == "__main__":
    sys.exit(main())
