"""Fetching the answer key of a proof set from OpenStax (a fake archive, no network)."""

from __future__ import annotations

import pytest

from readablestem.gold import openstax
from readablestem.gold.openstax import fetch_gold
from readablestem.proof import registry, sources
from readablestem.proof.errors import ProofError
from test_openstax import FakeFetcher

DATE = "2026-10-06"
PAGES = ["1-1-first-section", "2-1-third-section"]


def pset_for(manifest_sha: str, *, gold_dir: str | None = None, **fetch_extra) -> registry.ProofSet:
    return registry.parse_set(
        {
            "schema_version": 1,
            "id": "fake",
            "title": "Fake archive",
            "held_out": False,
            "gold": {
                "dir": gold_dir,
                "manifest_sha256": manifest_sha,
                "fetch": {
                    "date": DATE,
                    "sections": [{"book": "physics", "page": p} for p in PAGES],
                    **fetch_extra,
                },
            },
            "bundle": "proof/bundles/fake",
        }
    )


@pytest.fixture
def pinned_manifest(tmp_path) -> str:
    """The hash `gold fetch` gives these two sections: what a proof set pins."""
    out = tmp_path / "reference"
    fetch_gold("physics", 2, out, FakeFetcher(), page_slugs=PAGES, retrieved_at=DATE)
    return registry.sha256_file(out / "manifest.json")


def test_a_fetch_that_gives_other_bytes_does_not_match_the_pin(tmp_path, pinned_manifest):
    pset = pset_for("0" * 64)
    out = sources.fetch_gold_set(
        pset, tmp_path / "gold-fetched-x", tmp_path / "cache", fetcher=FakeFetcher()
    )
    assert registry.check_gold(out, pset)[0].status == "mismatch"


def test_a_book_that_is_not_cc_by_cannot_be_fetched(tmp_path):
    pset = pset_for("0" * 64)
    with pytest.raises(ProofError, match="could not fetch physics from OpenStax"):
        sources.fetch_gold_set(
            pset,
            tmp_path / "gold-fetched-x",
            tmp_path / "c",
            fetcher=FakeFetcher(book_license=openstax_nc_sa()),
        )


def openstax_nc_sa() -> str:
    return "https://creativecommons.org/licenses/by-nc-sa/4.0/"


# ----------------------------------------------------------------- archive pinning


def test_a_pinned_set_is_refused_by_a_checkout_that_cannot_read_a_pinned_release(
    tmp_path, monkeypatch
):
    monkeypatch.delattr(openstax, "BookPin", raising=False)
    pset = pset_for("0" * 64, pins={"physics": {"archive_version": "2026", "version": "abc"}})
    with pytest.raises(ProofError, match="cannot read a pinned release"):
        sources.fetch_gold_set(
            pset, tmp_path / "gold-fetched-x", tmp_path / "c", fetcher=FakeFetcher()
        )
