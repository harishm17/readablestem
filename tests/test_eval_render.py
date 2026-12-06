"""eval.render: MathML cleaning, the printable page, image cache, demo wrapper (offline),
plus Chromium rendering (browser marker)."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import pymupdf
import pytest

from readablestem.eval import render
from readablestem.eval.render import (
    ImageCache,
    PageSource,
    RenderError,
    clean_mathml,
    printable_html,
)

FIXTURES = Path(__file__).parent / "fixtures" / "eval"
PAGE_XHTML = (FIXTURES / "page.xhtml").read_text(encoding="utf-8")
ARCHIVE = "https://openstax.org/apps/archive/20990101.000000"
CONTENT_URL = f"{ARCHIVE}/contents/book@v1:page.json"


def tiny_png(width: int = 8, height: int = 4) -> bytes:
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, width, height), 0)
    pix.clear_with(200)
    return pix.tobytes("png")


def page_source(**overrides) -> PageSource:
    fields = dict(
        book_slug="physics",
        book_title="Physics",
        page_slug="9-1-rolling-balls",
        page_title="9.1 Rolling Balls",
        page_url="https://openstax.org/books/physics/pages/9-1-rolling-balls",
        content_url=CONTENT_URL,
        license_name="Creative Commons Attribution License",
        license_url="http://creativecommons.org/licenses/by/4.0/",
        xhtml=PAGE_XHTML,
        authors=["Ada Author", "Bo Writer"],
    )
    fields.update(overrides)
    return PageSource(**fields)


def fake_images(tmp_path: Path) -> ImageCache:
    served: list[str] = []

    def get(url: str) -> bytes:
        served.append(url)
        return tiny_png()

    cache = ImageCache(tmp_path / "images", get=get)
    cache.served = served  # type: ignore[attr-defined]
    return cache


# ----------------------------------------------------------------------- MathML


def test_clean_mathml_keeps_presentation_and_drops_annotations_and_scripts():
    dirty = (
        '<math xmlns="http://www.w3.org/1998/Math/MathML" display="block" onclick="x()">'
        "<semantics><mrow><mi href='javascript:x'>v</mi><script>bad()</script><mo>=</mo>"
        "<mn>1</mn></mrow><annotation-xml><ci>v</ci></annotation-xml></semantics></math>"
    )
    cleaned = clean_mathml(dirty)
    root = ET.fromstring(cleaned)
    tags = [el.tag.rsplit("}", 1)[-1] for el in root.iter()]
    assert tags == ["math", "mrow", "mi", "mo", "mn"]
    assert root.get("display") == "block"
    assert "onclick" not in cleaned and "href" not in cleaned and "script" not in cleaned


def test_clean_mathml_refuses_entity_expansion():
    bomb = '<!DOCTYPE m [<!ENTITY a "aaaa">]><math><mi>&a;</mi></math>'
    with pytest.raises(RenderError):
        clean_mathml(bomb)


# --------------------------------------------------------------- printable page


@pytest.fixture
def printed(tmp_path) -> tuple[str, ImageCache]:
    images = fake_images(tmp_path)
    return printable_html(page_source(), images.data_uri), images


def test_printable_page_leaves_the_answer_key_out(printed):
    page_html, _ = printed
    assert "A red ball on a ramp." not in page_html  # alt text is the figure answer
    assert 'alt=""' in page_html
    assert "SECRET-ANNOTATION" not in page_html  # Content MathML annotation
    assert "<semantics" not in page_html


# ------------------------------------------------------------------- image cache


def test_image_cache_refuses_other_hosts(tmp_path):
    images = fake_images(tmp_path)
    with pytest.raises(RenderError, match=r"openstax\.org"):
        images.raw("https://example.org/x.png")
    assert images.served == []  # type: ignore[attr-defined]


def test_a_picture_over_the_pixel_budget_is_refused_before_it_is_decoded():
    import io

    from PIL import Image

    from readablestem.core.images import MAX_IMAGE_PIXELS

    side = int(MAX_IMAGE_PIXELS**0.5) + 1
    big = io.BytesIO()
    Image.new("1", (side, side)).save(big, "PNG")  # a few KB of file, 40 million pixels
    with pytest.raises(RenderError, match="pixel budget"):
        render.png_bytes(big.getvalue())
    assert render.png_bytes(tiny_png())  # an ordinary picture is still turned into a PNG


# -------------------------------------------------------------------------- demo


# ======================================================================= browser


@pytest.fixture(scope="module")
def chromium():
    with render.ChromiumRenderer() as renderer:
        yield renderer
