"""What made a record: the commit, whether the tree had changes, and the tools a result depends
on. A number nobody can trace to these cannot be compared with a later one."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any


def source_state(repo: Path | None = None) -> tuple[str, bool]:
    """(commit SHA, tree has changes); ("unknown", False) outside a git checkout. Taken before a
    run starts and passed to its report (`provenance(source=...)`), so the stamp names the code
    that made the numbers, not whatever the checkout holds when the report is written (the eval
    guard counts a report from the commit it names)."""
    if repo is None:
        from readablestem.eval import corpus

        repo = corpus.REPO
    try:
        sha = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        ).stdout.strip()
        status = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown", False
    return sha, bool(status)


def source_at_write(start: tuple[str, bool], *, repo: Path | None = None) -> tuple[str, bool]:
    """The state to stamp a report with when it is written: `start` (`source_state` before the
    run) if the source still is what it was, else the start commit marked as having changes. The
    run reads code and prompt text from disk while it goes (imports inside functions, cached
    prompts), so a tree that changed meanwhile (a switched branch, an edit) made the numbers with
    code that no commit names."""
    return start if source_state(repo) == start else (start[0], True)


def provenance(
    repo: Path | None = None, *, source: tuple[str, bool] | None = None
) -> dict[str, Any]:
    """What made a report or record: the commit and whether the tree had changes, the pipeline
    and render versions, and the versions of the programs a result depends on (pandoc,
    LaTeXML, PyMuPDF, the fonts a page is drawn with). A number nobody can trace to these
    cannot be compared with a later one. Every measured record carries it as
    `provenance`."""
    import pymupdf

    from readablestem.eval import corpus
    from readablestem.ops import profile
    from readablestem.pipeline.assemble import RENDER_VERSION
    from readablestem.pipeline.run import PIPELINE_VERSION

    sha, dirty = source or source_state(repo or corpus.REPO)
    return {
        "commit": sha,
        "clean": not dirty,
        "pipeline_version": PIPELINE_VERSION,
        "render_version": RENDER_VERSION,
        "tools": {
            "pandoc": profile.tool_version("pandoc", "--version"),
            "latexml": profile.tool_version("latexml", "--VERSION"),
            "pymupdf": pymupdf.__version__,
            "fonts": profile.font_versions(),
        },
    }
