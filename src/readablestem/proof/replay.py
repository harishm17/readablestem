"""Recorded model answers, looked up by the key of the question (`models.question`)."""

from __future__ import annotations

import threading
from collections import defaultdict
from typing import Any

from readablestem.models.question import difference, key_of


class AnswerSet:
    """The rows of an answers file (`eval.answers`), ready to answer from.

    A key asked again is answered in recorded order, then from the first row again."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._lock = threading.Lock()
        self._model: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._cursor: dict[tuple[str, str], int] = defaultdict(int)
        # What each recorded request asked (`models.question.asked`), by step: a miss is
        # named from them. Rows recorded before the lists were kept have none.
        self._asked: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in rows:
            self.add(row)

    def add(self, row: dict[str, Any]) -> None:
        """Make one more row answerable (a live run that records as it goes)."""
        with self._lock:
            self._model[row["k"]].append(row)
            if isinstance(row.get("q"), dict):
                self._asked[row["step"]].append(row["q"])

    def why_missing(self, asked: dict[str, Any]) -> str:
        """Why the question `asked` has no answer here (`models.question.difference`)."""
        with self._lock:
            recorded = list(self._asked.get(asked["step"], ()))
        return difference(asked, recorded)

    def take(self, key: str) -> dict[str, Any] | None:
        """The next recorded answer under `key`, or None."""
        with self._lock:
            rows = self._model.get(key)
            if not rows:
                return None
            index = self._cursor[("model", key)]
            self._cursor[("model", key)] = index + 1
            return rows[index % len(rows)]

    def finished_under_lower_cap(self, asked: dict[str, Any]) -> dict[str, Any] | None:
        """The next recorded answer to `asked` made under a smaller output cap that finished
        ("ok"), or None. A finished answer stopped before its cap, so it
        stands for the answer under a higher cap, though a live call could differ (the cap also
        sets the thinking allowance); a cut-off one is not reused (the higher cap is there for
        it). The largest smaller cap is tried first."""
        cap = asked.get("max_output_tokens")
        if not isinstance(cap, int):
            return None
        rest = {name: value for name, value in asked.items() if name != "max_output_tokens"}
        with self._lock:
            recorded = list(self._asked.get(str(asked.get("step")), ()))
        lower = {
            key_of(q): q["max_output_tokens"]
            for q in recorded
            if isinstance(q.get("max_output_tokens"), int)
            and q["max_output_tokens"] < cap
            and {name: value for name, value in q.items() if name != "max_output_tokens"} == rest
        }
        for key in sorted(lower, key=lambda k: -lower[k]):
            with self._lock:
                rows = [
                    row
                    for row in self._model.get(key, ())
                    if (row.get("call") or {}).get("outcome") == "ok"
                ]
                if rows:
                    index = self._cursor[("lower-cap", key)]
                    self._cursor[("lower-cap", key)] = index + 1
                    return rows[index % len(rows)]
        return None
