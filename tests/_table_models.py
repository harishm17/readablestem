"""Test helper: forget the loaded table structure model, so a test that points
`table_model.MODEL_DIR_ENV` at another folder reads that folder."""

from __future__ import annotations

from readablestem.pipeline import tables


def reset_models() -> None:
    with tables._LOAD_LOCK:
        tables._STATE["structurer"] = None
        tables._STATE["warned"].discard("model_missing")
