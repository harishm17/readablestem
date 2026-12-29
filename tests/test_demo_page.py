"""`readablestem demo build`: the page it takes from OpenStax and what the print leaves out."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from readablestem.cli import demo_page
from readablestem.cli.demo_page import (
    ImageCache,
    OpenStaxError,
    PageSource,
    RenderError,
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
        demo_page.png_bytes(big.getvalue())
    assert demo_page.png_bytes(tiny_png())  # an ordinary picture is still turned into a PNG


# ---------------------------------------------------------------------- the look-up


class Archive:
    """OpenStax's CMS list, release file and archive for one book of one page."""

    def __init__(self, *, cms_license: str = "by", state: str = "live") -> None:
        licenses = "http://creativecommons.org/licenses"
        base = "https://openstax.org/apps/archive/1/contents/b@v"
        book = {
            "meta": {"slug": "physics"},
            "cnx_id": "b",
            "book_state": state,
            "license_url": f"{licenses}/{cms_license}/4.0/",
            "authors": [{"value": {"name": "Ada Author", "senior_author": True}}],
        }
        page = {"id": "p@", "slug": "9-1-rolling-balls", "title": "<span>9.1</span> Rolling"}
        self.answers = {
            demo_page.CMS_BOOKS_URL: {"items": [book]},
            demo_page.RELEASE_URL: {
                "archiveUrl": "/apps/archive/1",
                "books": {"b": {"defaultVersion": "v"}},
            },
            f"{base}.json": {
                "title": "Physics",
                "license": {"name": "CC BY", "url": f"{licenses}/by/4.0/"},
                "tree": {"contents": [{"contents": [page]}]},
            },
            f"{base}:p.json": {"content": PAGE_XHTML},
        }

    def get_json(self, url: str):
        return self.answers[url]


def test_the_demo_page_is_found_with_what_its_attribution_needs():
    page = demo_page.find_page("physics", "9-1-rolling-balls", Archive())
    assert (page.page_title, page.authors) == ("9.1 Rolling", ["Ada Author"])
    assert page.license_short == "CC BY 4.0"
    assert page.xhtml == PAGE_XHTML


@pytest.mark.parametrize("refused", [{"cms_license": "by-nc-sa"}, {"state": "retired"}])
def test_a_book_that_may_not_be_republished_is_refused(refused):
    with pytest.raises(OpenStaxError):
        demo_page.find_page("physics", "9-1-rolling-balls", Archive(**refused))
