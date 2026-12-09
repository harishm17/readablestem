"""Letter-style check between the PDF text layer and the transcription.

Error analysis of the first real eval (2026-10-08): with correct rendering, 5 of the 7
real model misses were bold vectors read as plain scalars by the cheap model, all
auto-accepted at confidence >= 0.88. The text layer already knows the letter is bold, so
a deterministic comparison catches it before any model judge would.

Review triage (2026-10-08, "meaning-level only"): of four style flags on two real
documents only one mattered (a bold omega read as a plain omega). A bold subscript or
digit, and a double-struck R the text layer cannot show (MSBM), are cosmetic: an
optional note, no lower confidence, no decision.

Review of the triage (2026-10-08): a bold vector in the exponent or limit of a plain
base (e^{i k.r}, lim_{x -> 0} with bold k, r, x) is a vector of its own, not the label of
a bold symbol, and a double-struck or script letter the text layer does encode (the
reals, a Lagrangian, from Chromium, Word, unicode-math) read as a plain letter is a
different symbol: both meaning-level. A
cosmetic difference on a cheap-model answer still escalates to the main model, as a
second reading of something the heuristic might have under-rated.
"""

from __future__ import annotations

from readablestem.config import MAIN_MODEL
from readablestem.core.types import Status
from readablestem.models.fake import FakeVisionClient
from readablestem.pipeline.equation_step import (
    transcribe,
)
from test_steps_support import equation_element, make_settings, use_fallback_router

BOLD_D = "\U0001d41d"  # MATHEMATICAL BOLD SMALL D


# ---------------------------------------------------------------- meaning vs cosmetic

BOLD_OMEGA = "\U0001d6da"  # MATHEMATICAL BOLD SMALL OMEGA


def _style_client(latex: str, confidence: float = 0.97):
    return FakeVisionClient(
        defaults={"equation": {"is_equation": True, "latex": latex, "confidence": confidence}}
    )


def test_cosmetic_difference_is_accepted_with_a_note(monkeypatch):
    use_fallback_router(monkeypatch)
    element = equation_element(display="inline", text=f"{BOLD_D}\U0001d7ce")
    fix = transcribe(
        element, b"png", client=_style_client(r"\mathbf{d}_0"), settings=make_settings()
    )
    assert [c.model for c in fix.calls] == [MAIN_MODEL]
    assert fix.status is Status.ACCEPTED and fix.review == "optional"
    assert fix.confidence == 0.97  # not lowered
    assert [c.code for c in fix.failed_checks] == ["style_cosmetic"]


def test_meaning_level_difference_is_a_note(monkeypatch):
    # A style the PDF's text layer shows differently is a heuristic about a font: it is shown as a
    # note and asks nobody (core.triage.REASONS, 2026-12-05).
    use_fallback_router(monkeypatch)
    element = equation_element(display="block", text=BOLD_OMEGA)
    fix = transcribe(element, b"png", client=_style_client(r"\omega"), settings=make_settings())
    assert fix.status is Status.ACCEPTED and fix.review == "optional"
    assert [c.code for c in fix.failed_checks] == ["style_mismatch"]
