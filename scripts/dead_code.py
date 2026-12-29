"""Functions, classes, methods and properties in src/ that nothing calls.

    uv run python scripts/dead_code.py

Runs vulture over the package, with src/ and scripts/ counted as callers, and prints what
is left. The frozen scripts (`extend-exclude` of ruff in pyproject.toml) are not callers: they run
at a tag and not here (scripts/README.md). Tests are not callers either: a name that only a test
calls is code that exists for its test, so it is reported too, marked "only tests call it" (delete
it and test through what production calls, or move it into tests/). Exit code 0: nothing is
unused. 1: something is, and each is named with its file and line. CI runs it in the static job
(`make lint` too).

What it leaves out, and why:

- Variables and attributes. Fields of a dataclass or a pydantic model are read by the code
  that writes JSON and by templates, which vulture cannot follow, so nearly every report of
  that kind is false.
- A name a template or another packaged text file uses (`{{ view.title_note }}`): the files
  of the package that are not Python are searched for the name as a word.
- A function with a decorator that registers it (a route, a validator, a fixture, a
  command): something else holds it.
- The names in `CALLED_BY_A_BASE`: methods a base class or the interpreter calls by name.

A name that is kept for a caller outside src/ and scripts/ goes in `KEPT` with the reason. A new
entry should be rare: a function with no caller is deleted.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

from vulture import Vulture

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "readablestem"
KINDS = ("function", "class", "method", "property")
# Text files of the package that name Python attributes (templates, mostly).
TEXT = (".html", ".txt", ".xml", ".js", ".j2", ".md")
REGISTERED = [
    "@*.get",
    "@*.post",
    "@*.put",
    "@*.patch",
    "@*.delete",
    "@*.head",
    "@*.api_route",
    "@*.middleware",
    "@*.exception_handler",
    "@*.listens_for",
    "@*.fixture",
    "@*.setter",
    "@field_validator",
    "@model_validator",
    "@field_serializer",
    "@computed_field",
    "@*.register",
]
# Called by name by a base class or by Python itself, never by this code.
CALLED_BY_A_BASE = {
    "handle_starttag": "html.parser.HTMLParser",
    "handle_startendtag": "html.parser.HTMLParser",
    "handle_endtag": "html.parser.HTMLParser",
    "handle_data": "html.parser.HTMLParser",
    "handle_entityref": "html.parser.HTMLParser",
    "handle_charref": "html.parser.HTMLParser",
    "readinto": "io.RawIOBase",
    "dump_bytecode": "jinja2.BytecodeCache",
    "fill_path": "mupdf.FzDevice2, run by MuPDF through use_virtual_fill_path",
    "stroke_path": "mupdf.FzDevice2, run by MuPDF through use_virtual_stroke_path",
    "fill_shade": "mupdf.FzDevice2, run by MuPDF through use_virtual_fill_shade",
    "begin_mask": "mupdf.FzDevice2, run by MuPDF through use_virtual_begin_mask",
    "end_mask": "mupdf.FzDevice2, run by MuPDF through use_virtual_end_mask",
    "op_Tj": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_Tj",
    "op_squote": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_squote",
    "op_dquote": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_dquote",
    "op_TJ": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_TJ",
    "op_Tr": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_Tr",
    "op_q": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_q",
    "op_Q": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_Q",
    "op_cm": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_cm",
    "op_sh": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_sh",
    "op_BI": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_BI",
    "op_Do_image": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_Do_image",
    "op_Do_form": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_Do_form",
    "op_BDC": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_BDC",
    "op_BMC": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_BMC",
    "op_EMC": "mupdf.PdfProcessor2, run by MuPDF through use_virtual_op_EMC",
    "__getattr__": "a module's lazy attribute (PEP 562)",
    "__call__": "a Protocol's call signature",
}
# name -> why it stays with no caller in src/ or scripts/.
KEPT: dict[str, str] = {
    "result_of": "called by the corpus hash runner of the batch's main session "
    "(rs-wt/tools/hashrun.py), outside the repository, to replay every upload",
    "in_progress": "the upload gate's count, read by tests/test_web_jobs.py to show the gate "
    "releases; delete it with that test line when web/ is free to change",
    "served_app": "the app `readablestem serve` runs: uvicorn gets it as a string (cli/serve.py)",
    # The conversion no longer runs the layout analysis, the image-page pass or the page order step.
    # These go with them, once the recorded pages have been replayed without them.
    "kept_reads": "the image-page pass (pipeline/image_page.py)",
    "read_by_fallback": "the image-page pass (pipeline/image_page.py)",
    "block_readers": "the image-page pass (pipeline/image_page.py)",
    "recover_omissions": "the image-page pass (pipeline/image_page.py)",
    "PageOrderHook": "the page order step (pipeline/page_order.py)",
}


def _words_in_text_files() -> set[str]:
    words: set[str] = set()
    for path in PACKAGE.rglob("*"):
        if path.suffix in TEXT and path.is_file():
            words.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", path.read_text(errors="replace")))
    return words


def _unused(folders: list[str]) -> list:
    finder = Vulture(ignore_decorators=REGISTERED)
    settings = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    frozen = [str(REPO / path) for path in settings["tool"]["ruff"]["extend-exclude"]]
    finder.scavenge([str(REPO / folder) for folder in folders], exclude=frozen)
    return finder.get_unused_code(min_confidence=60)


def unused() -> list[str]:
    """One line per unused name: `path:line: kind 'name'`, with " (only tests call it)" for a
    name that src/ and scripts/ do not call but a test does."""
    in_text = _words_in_text_files()
    found = [
        item
        for item in _unused(["src", "scripts"])
        if item.typ in KINDS
        and PACKAGE in Path(item.filename).parents
        and not (item.name in CALLED_BY_A_BASE or item.name in KEPT or item.name in in_text)
    ]
    if not found:
        return []  # reading the tests takes most of the time, and only labels what was found
    # Names a test calls: unused with tests counted as callers too means nobody calls them.
    nobody = {(item.filename, item.first_lineno) for item in _unused(["src", "scripts", "tests"])}
    lines = []
    for item in found:
        note = "" if (item.filename, item.first_lineno) in nobody else " (only tests call it)"
        path = Path(item.filename).relative_to(REPO)
        lines.append(f"{path}:{item.first_lineno}: {item.typ} '{item.name}'{note}")
    return sorted(lines)


def main() -> int:
    found = unused()
    for line in found:
        print(line)
    if found:
        print(
            f"{len(found)} unused. Delete each, or give it a caller. "
            "See the top of scripts/dead_code.py for what counts as used.",
            file=sys.stderr,
        )
        return 1
    print("no unused function, class, method or property in src/")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
