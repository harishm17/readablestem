"""A zip of documents as a batch (`readablestem.web.batch_intake`): what is a document in it, what
is one project, what is left out, and every refusal. The archive rules themselves are in
tests/test_archive_intake.py; the web routes in tests/test_web_batch.py."""

from __future__ import annotations

import io
import zipfile

from fixtures.web.support import make_pdf
from readablestem.source import intake
from readablestem.web import archive_intake as arc
from readablestem.web import batch_intake
from source_support import make_zip, png_bytes

ARTICLE = "\\documentclass{article}\n\\begin{document}\nHello $x$.\n\\end{document}\n"
PDF = make_pdf(1)


def _noise(n: int) -> bytes:
    """Bytes that do not compress (a bomb is refused by its ratio before the budget matters)."""
    import os

    return os.urandom(n)


def names(result) -> list[str]:
    assert isinstance(result, list), result
    return [f.filename for f in result]


def test_a_zip_of_pdfs_is_a_batch_of_documents():
    data = make_zip({"a.pdf": PDF, "Unit 1/b.pdf": PDF, "Unit 1/Week 2/c.pdf": PDF})
    result = batch_intake.split("notes.zip", data)
    assert names(result) == ["a.pdf", "b.pdf", "c.pdf"]
    assert all(f.data == PDF for f in result)  # type: ignore[union-attr]


def test_folders_with_a_main_file_are_projects_and_zipped_again_from_their_own_files():
    data = make_zip(
        {
            "lecture1/main.tex": ARTICLE,
            "lecture1/figs/a.png": png_bytes(),
            "lecture2/paper.tex": ARTICLE,
            "slides.pdf": PDF,
        }
    )
    result = batch_intake.split("term.zip", data)
    assert names(result) == ["slides.pdf", "lecture1.zip", "lecture2.zip"]
    project = result[1].data  # type: ignore[index]
    with zipfile.ZipFile(io.BytesIO(project)) as inner:
        assert sorted(inner.namelist()) == [
            "figs/a.png",
            "main.tex",
        ]  # paths relative to the folder
    assert intake.inspect("lecture1.zip", project).main == "main.tex"  # the source path takes it


def test_a_zip_with_no_document_is_refused():
    assert batch_intake.split("x.zip", make_zip({"notes.txt": "x"})) == "zip_empty"
    assert batch_intake.split("x.zip", make_zip({"loose.tex": "\\section{x}"})) == "zip_empty"


def test_anything_that_is_not_a_zip_is_not_a_batch():
    assert batch_intake.split("a.zip", b"%PDF-1.7") is None
    assert batch_intake.split("a.zip", b"") is None


def test_a_bomb_and_an_oversize_zip_are_refused_before_anything_is_read():
    bomb = make_zip({"a.pdf": PDF, "pad.txt": b"\0" * (60 * 1024 * 1024)})
    assert batch_intake.split("x.zip", bomb) == "zip_limits"
    assert batch_intake.split("x.zip", b"PK\x03\x04" + b"0" * (21 * 1024 * 1024)) == "zip_limits"


def test_ten_zips_of_bombs_in_one_request_cannot_hold_more_than_the_budget():
    import tracemalloc

    member = _noise(2 * 1024 * 1024)
    zips = [make_zip({"a.pdf": member, "b.pdf": member[: 1024 * 1024]}) for _ in range(10)]
    budget = batch_intake.RequestBudget(6 * 1024 * 1024)
    tracemalloc.start()
    held = 0
    for n, data in enumerate(zips):
        members = batch_intake.split(f"z{n}.zip", data, budget=budget)
        assert isinstance(members, list)
        for member_ in members:
            try:
                held = max(held, len(member_.data))
            except arc.ArchiveRefused:
                break
            member_.release()
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()
    assert budget.used <= budget.total + 2 * 1024 * 1024 + 1  # the read that crosses it is cut
    assert peak < 3 * 6 * 1024 * 1024  # never the 10 zips' 30 MB at once
    assert held <= 2 * 1024 * 1024
