"""Raised and lowered runs travelling inside a piece of text.

Layout builds a paragraph from pieces of text and cleans, joins and repairs them on the way
(blanks collapsed, hyphenation repaired, inline equations cut out). The offsets of a run in
the final `Element.text` cannot be kept through that, so a run travels as private-use
characters around its text and is cut out once, when the element is made:

    "H" + SUB_OPEN + "2" + SUB_CLOSE + "O"  ->  text "H2O", ScriptRun(1, 2, "sub")

A PDF that really holds one of the four characters is read with it dropped by `wrap`, so a
mark is always one the pipeline put there.
"""

from __future__ import annotations

import re

# Superscript forms; a raised run with a character not here is written "^(...)".
_SUPERSCRIPTS = {
    **dict(
        zip(
            "0123456789",
            "\u2070\u00b9\u00b2\u00b3\u2074\u2075\u2076\u2077\u2078\u2079",
            strict=True,
        )
    ),
    "+": "\u207a",
    "-": "\u207b",
    "\u2212": "\u207b",  # minus sign
    "\u2013": "\u207b",  # en dash: some fonts print a raised minus as one
    "=": "\u207c",
    "(": "\u207d",
    ")": "\u207e",
    "n": "\u207f",
    "i": "\u2071",
}


# A run of superscript characters: what a table cell or a caption has for a raised run.
RAISED_RUN = re.compile("[" + "".join(sorted(set(_SUPERSCRIPTS.values()))) + "]+")


def raised_characters(run: str) -> str:
    """A raised run as text that has no place for a script (a table cell, a caption): in
    superscript characters (10 and the raised 8), or "^(...)" when one has no superscript
    form."""
    if all(ch in _SUPERSCRIPTS for ch in run):
        return "".join(_SUPERSCRIPTS[ch] for ch in run)
    return f"^({run})" if len(run) > 1 else f"^{run}"
