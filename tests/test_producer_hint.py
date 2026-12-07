"""`page_type.producer_hint`: which PDFs are called TeX-made (the layout reads TeX conventions only
from those: `layout._TEX_MADE`), and which are not.

XeLaTeX (`xdvipdfmx`, what Overleaf offers) and Tectonic wrote no "tex" in their producer and were
missed; a substring match took "PDFContext" (Quartz, a Mac-saved Word file) and "iText" for TeX."""

from __future__ import annotations

import pymupdf
import pytest

from readablestem.pipeline import page_type


def hint(producer: str = "", creator: str = "") -> str:
    doc = pymupdf.open()
    doc.new_page()
    doc.set_metadata({"producer": producer, "creator": creator})
    return page_type.producer_hint(doc)


@pytest.mark.parametrize(
    ("producer", "creator"),
    [
        ("pdfTeX-1.40.25", "LaTeX with hyperref"),
        ("xdvipdfmx (20240305)", "XeTeX output 2026.11.03:1200"),  # XeLaTeX on Overleaf
        ("GPL Ghostscript 9.55.0", "dvips(k) 2023.1 Copyright 2023 Radical Eye Software"),
        ("pikepdf 8.15.1", "arXiv GenPDF (tex2pdf:)"),
    ],
)
def test_a_pdf_that_says_tex_made_it_is_tex(producer, creator):
    assert hint(producer, creator) == "tex"
