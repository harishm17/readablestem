"""Reading HTML and Markdown into the units the invented-content rules judge."""

from __future__ import annotations

from readablestem.eval.invented import read
from readablestem.eval.invented.text import MATH

MML_X = "<math display='inline'><mi>x</mi><mo>=</mo><mn>5</mn></math>"


def html(body: str, head: str = "") -> str:
    return (
        "<!doctype html><html lang='en'><head><title>T</title>"
        f"{head}</head><body>{body}</body></html>"
    )


# ------------------------------------------------------------------ prose


def test_prose_blocks_cut_maths_out_and_skip_scripts_styles_and_head():
    out = read.read_html(
        html(
            f"<p>The line starts at {MML_X}, as well.</p>"
            "<p>Second <em>block</em> here.</p><script>var a = 'not text';</script>"
            "<style>p { color: red }</style>",
            head="<meta name='x' content='y'>",
        )
    )
    assert [b.text for b in out.blocks] == [
        f"The line starts at {MATH}, as well.",
        "Second block here.",
    ]
    assert [e.source for e in out.equations] == ["mathml"]
    assert out.blocks[0].kind == "prose" and not out.blocks[0].authored
