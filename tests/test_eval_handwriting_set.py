"""The handwriting set builder (eval/handwriting_set.py): reading ink, picking labels, composing
pages, gold records. Offline, with a few synthetic InkML files; no MathWriting data is needed."""

from __future__ import annotations

from pathlib import Path

import pytest

from readablestem.eval import handwriting_set as hw

needs_font = pytest.mark.skipif(not hw.FONT_PATH.is_file(), reason="DejaVu Serif not installed")


def inkml(label: str, *, method: str = "human", sample_id: str = "0123456789abcdef") -> str:
    traces = "\n".join(
        f'<trace id="{i}">{x} 10 0.0,{x + 30} 60 10.0,{x + 60} 10 20.0</trace>'
        for i, x in enumerate((10, 90, 170, 250))
    )
    return f"""<ink xmlns="http://www.w3.org/2003/InkML">
  <annotation type="label">{label}</annotation>
  <annotation type="splitTagOriginal">test</annotation>
  <annotation type="inkCreationMethod">{method}</annotation>
  <annotation type="sampleId">{sample_id}</annotation>
  <annotation type="normalizedLabel">{label}</annotation>
  <trace id="x">1 2 3</trace>
  {traces}
</ink>"""


def write(tmp_path: Path, label: str, **kw: str) -> Path:
    path = tmp_path / f"{kw.get('sample_id', 'a')}.inkml"
    path.write_text(inkml(label, **kw), encoding="utf-8")
    return path


def test_read_ink_refuses_machine_ink(tmp_path: Path) -> None:
    with pytest.raises(hw.InkError):
        hw.read_ink(write(tmp_path, "x", method="boundingBoxes"))


def _pool(tmp_path: Path, n: int = 60) -> hw.Pool:
    items = []
    for i in range(n):
        sample = f"{i:016x}"
        label = f"x_{{{i % 9}}}+y^{{{i % 7}}}=z"
        cand = hw.candidate(hw.read_ink(write(tmp_path, label, sample_id=sample)))
        assert cand is not None
        items.append(cand)
    return hw.Pool(items)
