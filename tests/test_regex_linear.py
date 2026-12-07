"""Patterns that read text a person or a model wrote stay linear on adversarial input (CodeQL
py/polynomial-redos): a long run that never completes a match must not take quadratic time."""

from __future__ import annotations

import re
import time

import pytest

from readablestem.pipeline import validate

N = 50_000


def _fast(fn) -> None:
    start = time.perf_counter()
    fn()
    assert time.perf_counter() - start < 0.5


@pytest.mark.parametrize(
    "text",
    ["a-" * N, "<a" * N],
)
def test_alt_text_checks_are_linear(text: str) -> None:
    _fast(lambda: validate._has_file_name(text))
    _fast(lambda: validate._URL_OR_MARKUP.search(text))


# The pattern `_has_file_name` replaced; it must give the same answer on any text.
_OLD_FILE_EXTENSION = re.compile(
    r"\b[\w\-]+\.(png|jpe?g|gif|svg|bmp|tiff?|webp|heic|pdf|eps|emf|wmf|ai|psd)\b", re.I
)


# The pattern `_is_file_stem` replaced.
_OLD_FILE_STEM = re.compile(
    r"^(img|dsc|dscn|dcim|pxl|image|fig|figure|scan|screenshot|pic|photo)[\W_]*\d[\w\-]*$"
    r"|^\w+_\w+$",
    re.I,
)


@pytest.mark.parametrize("text", ["a_" * N + "!", "dsc0" + "0" * N + "!", "IMG" + "_" * N])
def test_file_stem_check_is_linear(text: str) -> None:
    _fast(lambda: validate._is_file_stem(text))
