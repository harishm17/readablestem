"""T3-8: the IMS Common Cartridge 1.3 export (pipeline/export_cartridge.py), and the maths
font stack of the Canvas export (pipeline/export_canvas.py).

`check_cartridge` is this repository's check of the CC 1.3 structure rules that apply to
web content (the official schemas are not available offline). Its own tests below break one
rule at a time to show each is noticed; then every document the Canvas export is tested on
must make a cartridge with no problems.
"""

from __future__ import annotations

import io
import zipfile

from _cartridge_check import check_cartridge
from readablestem.pipeline import export_cartridge as cc
from readablestem.pipeline.assemble import with_medium
from readablestem.pipeline.export_canvas import export_canvas
from test_export_canvas import FOLDER, made, source_html, source_ids  # noqa: F401


def small_export(html: str | None = None):
    html = html or (
        '<!doctype html><html lang="en"><head><title>T</title><style>p{color:#111}</style></head>'
        "<body><main><h1>Speed</h1><p>The speed is "
        "<math><mi>v</mi><mo>=</mo><mfrac><mi>d</mi><mi>t</mi></mfrac></math>.</p>"
        '<img src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADU'
        'lEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==" alt="A dot"></main></body></html>'
    )
    return export_canvas(html, title="Speed & <time>", folder="doc-3f9a2b")


def parts(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {n: archive.read(n) for n in archive.namelist()}


# --------------------------------------------------------------------------- the package


def test_the_cartridge_is_a_zip_with_the_manifest_the_page_and_its_pictures():
    data = cc.build_cartridge(small_export())
    assert list(parts(data)) == [
        "imsmanifest.xml",
        "web_resources/doc-3f9a2b/index.html",
        "web_resources/doc-3f9a2b/images/image-01.png",
    ]
    assert check_cartridge(data) == []


# --------------------------------------------------------------------------- every document


def test_every_document_the_canvas_export_is_tested_on_makes_a_valid_cartridge(made):  # noqa: F811
    _html, export = made
    problems = check_cartridge(cc.build_cartridge(export))
    assert problems == []
    page = parts(cc.build_cartridge(export))[f"web_resources/{FOLDER}/index.html"].decode()
    assert page == with_medium(export.index_html, "Common Cartridge")


# --------------------------------------------------------------------------- the check
