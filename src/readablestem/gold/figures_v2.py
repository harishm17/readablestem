"""Figure gold v2: the seed and the licence gate the arXiv scan uses (docs/eval-figures-long.md).

`scripts/figures_v2_arxiv.py` keys its arXiv candidates by `stable_key(SEED, ...)` and keeps
a paper only when `licence_ok` passes. The rest of the v2 build (the OpenStax gates, the
stratified draw, the gold-file checks and the pool and build scripts) was a finished
measurement and was removed on 2026-12-14; it is in git at 079619a8.
"""

from __future__ import annotations

import hashlib
import re

SEED = "figures-v2-2026-11-02"

# Plain CC BY of any version, https or http; BY-SA, BY-NC, BY-ND, CC0 do not match.
CC_BY_URL = re.compile(r"^https?://creativecommons\.org/licenses/by/(3\.0|4\.0)/?$")


def stable_key(seed: str, *parts: str) -> str:
    return hashlib.sha256("|".join((seed, *parts)).encode()).hexdigest()


def licence_ok(source: str, licence_url: str | None) -> bool:
    """The licence gate. A missing licence is a refusal."""
    if not licence_url:
        return False
    url = licence_url.strip()
    if source in ("openstax", "arxiv"):
        return bool(CC_BY_URL.match(url))
    return False
