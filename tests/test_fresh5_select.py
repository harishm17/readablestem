"""Selection of the fifth fresh real-world split: seeded determinism and the licence gate
(`scripts/fresh5_select.py`, `readablestem.gold.course_corpus`). Offline: no network, no model, no
TeX engine."""

from __future__ import annotations

import pytest

from readablestem.gold import course_corpus as cc

# ------------------------------------------------------------------------------- licence


@pytest.mark.parametrize(
    "spdx",
    [
        None,
        "CC-BY-NC-SA-4.0",
    ],
)
def test_licence_gate_refuses_everything_else(spdx):
    assert cc.licence_gate(spdx) is None
    with pytest.raises(cc.Skip) as info:
        cc.require_licence(spdx)
    assert info.value.code == "licence_refused"


# ------------------------------------------------------------------- course documents


def test_a_missing_sandbox_stops_the_run_instead_of_skipping(tmp_path, monkeypatch):
    monkeypatch.setattr(cc, "engines", lambda: [("pdflatex", "v")])

    def refuse(*args, **kwargs):
        raise cc.safe_tex.SandboxUnavailable("bubblewrap (bwrap) is required")

    monkeypatch.setattr(cc.safe_tex, "compile_tex", refuse)
    with pytest.raises(cc.CourseError):
        cc.compile_document(tmp_path, "a.tex", tmp_path / "out")
