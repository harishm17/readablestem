"""Argument helpers the command modules share: the error line and exit code, and the
`type=` checkers for numbers and dates."""

from __future__ import annotations

import argparse
import datetime as dt
import math
import sys


def error(message: str, code: int = 2) -> int:
    """Print `error: ...` on stderr and return the exit code (2: bad input or setup)."""
    print(f"error: {message}", file=sys.stderr)
    return code


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a whole number, got {value!r}") from None
    if number < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, got {number}")
    return number


def positive_float(value: str) -> float:
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number, got {value!r}") from None
    if not number > 0 or math.isinf(number):
        raise argparse.ArgumentTypeError(f"must be a positive amount, got {value}")
    return number


def iso_date(value: str) -> str:
    try:
        return dt.date.fromisoformat(value).isoformat()
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got {value!r}") from None
